"""Tests validating Prometheus/Grafana assets, Compose monitoring profile, and DB gauge sync."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from modelship.deploy.db import run_migrations
from modelship.deploy.package import create_deployment_package
from modelship.monitor.alerts import evaluate_and_persist_alerts
from modelship.monitor.models import (
    AlertThresholdConfig,
    DriftEvaluationResult,
    PerformanceEvaluationResult,
)
from modelship.monitor.repository import MonitoringRepository
from modelship.serve.app import create_app
from modelship.serve.config import ServingSettings
from tests.test_deployment_package import _setup_promoted_export

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_prometheus_and_grafana_assets_reference_real_metrics() -> None:
    prom_yml = yaml.safe_load(
        (REPO_ROOT / "monitoring" / "prometheus" / "prometheus.yml").read_text(encoding="utf-8")
    )
    assert prom_yml["scrape_configs"][0]["metrics_path"] == "/metrics"
    assert "api:8000" in prom_yml["scrape_configs"][0]["static_configs"][0]["targets"]

    ds_yml = yaml.safe_load(
        (
            REPO_ROOT / "monitoring" / "grafana" / "provisioning" / "datasources" / "datasource.yml"
        ).read_text(encoding="utf-8")
    )
    assert ds_yml["datasources"][0]["uid"] == "modelship-prometheus"

    dash_prov = yaml.safe_load(
        (
            REPO_ROOT / "monitoring" / "grafana" / "provisioning" / "dashboards" / "dashboards.yml"
        ).read_text(encoding="utf-8")
    )
    assert dash_prov["providers"][0]["options"]["path"] == "/var/lib/grafana/dashboards"

    dash = json.loads(
        (REPO_ROOT / "monitoring" / "grafana" / "dashboards" / "modelship_overview.json").read_text(
            encoding="utf-8"
        )
    )
    titles = {p["title"] for p in dash["panels"]}
    assert {
        "Deployment Health & Readiness",
        "Request Throughput (RPS)",
        "Prediction & HTTP Error Rates",
        "Active Open Alerts",
        "Inference Latency Percentiles (p50 / p95 / p99)",
        "Drift Status (Max PSI)",
        "Model Performance & Persistence Failures",
    }.issubset(titles)

    expr_text = "\n".join(
        t["expr"] for p in dash["panels"] for t in p.get("targets", []) if "expr" in t
    )
    for metric_name in (
        "modelship_deployment_available",
        "modelship_prediction_throughput_rps",
        "modelship_predictions_total",
        "modelship_prediction_error_rate",
        "modelship_http_errors_total",
        "modelship_active_alerts",
        "modelship_prediction_latency_p50_ms",
        "modelship_prediction_latency_p95_ms",
        "modelship_prediction_latency_p99_ms",
        "modelship_drift_score",
        "modelship_performance_metric",
        "modelship_prediction_persistence_failures_total",
    ):
        assert metric_name in expr_text

    # Readiness panel uses instant query & noValue fallback; HTTP error panel separates reqps axis
    readiness_panel = next(
        p for p in dash["panels"] if p["title"] == "Deployment Health & Readiness"
    )
    assert readiness_panel["targets"][0].get("instant") is True
    assert readiness_panel["fieldConfig"]["defaults"].get("noValue") == "UNAVAILABLE"
    err_panel = next(p for p in dash["panels"] if p["title"] == "Prediction & HTTP Error Rates")
    overrides = err_panel["fieldConfig"]["overrides"]
    assert any(
        ov.get("matcher", {}).get("options") == "B"
        and any(
            pr.get("id") == "unit" and pr.get("value") == "reqps" for pr in ov.get("properties", [])
        )
        for ov in overrides
    )


def test_docker_compose_monitoring_profile_validates_cleanly() -> None:
    compose_file = (
        REPO_ROOT / "docker-compose.yml"
        if (REPO_ROOT / "docker-compose.yml").is_file()
        else REPO_ROOT.parent / "docker-compose.yml"
    )
    compose_text = compose_file.read_text(encoding="utf-8")
    assert 'profiles: ["monitoring"]' in compose_text
    assert "prom/prometheus:" in compose_text
    assert "grafana/grafana:" in compose_text
    assert "127.0.0.1" in compose_text

    docker_bin = shutil.which("docker")
    if docker_bin is None:
        pytest.skip("docker CLI not installed on PATH")

    proc = subprocess.run(
        [
            docker_bin,
            "compose",
            "--profile",
            "monitoring",
            "-f",
            str(compose_file),
            "config",
            "--quiet",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout


def test_prometheus_endpoint_syncs_persisted_drift_perf_and_alerts(tmp_path: Path) -> None:
    db_url = f"sqlite+pysqlite:///{(tmp_path / 'prom_sync.db').as_posix()}"
    run_migrations(db_url)
    ctx = _setup_promoted_export(tmp_path, environment="staging")
    pkg_dir, _ = create_deployment_package(
        ctx["rel"].release_id,
        environment="staging",
        output_dir=tmp_path / "packages",
        releases_dir=ctx["releases_dir"],
        exports_dir=ctx["exports_dir"],
        keys_dir=ctx["keys_dir"],
        trust_policy=ctx["trust_policy"],
    )
    settings = ServingSettings(
        package_dir=pkg_dir,
        environment="staging",
        keys_dir=ctx["keys_dir"],
        trust_policy_path=tmp_path / "trust" / "policy.json",
        require_signature=True,
        database_url=db_url,
        deployment_id="dep-prom-sync",
    )
    api = create_app(settings)
    with TestClient(api) as client:
        # Persist drift, performance, and an active alert into DB cleanly
        mon_repo = MonitoringRepository(db_url)
        try:
            mon_repo.record_drift_evaluation(
                DriftEvaluationResult(
                    evaluation_id="dr-sync-1",
                    scope="INPUT",
                    deployment_id="dep-prom-sync",
                    release_id=ctx["rel"].release_id,
                    reference_id="ref-1",
                    status="WARNING",
                    sample_count=50,
                    reference_sample_count=50,
                    max_psi=0.18,
                    min_p_value=0.02,
                    feature_results=[],
                    evaluated_at="2026-12-03T11:20:00+00:00",
                    message="Warning",
                    assumptions_note="KS",
                )
            )
            mon_repo.record_performance_evaluation(
                PerformanceEvaluationResult(
                    perf_eval_id="pe-sync-1",
                    deployment_id="dep-prom-sync",
                    release_id=ctx["rel"].release_id,
                    task="image_classification",
                    status="OK",
                    labeled_count=50,
                    matched_prediction_count=50,
                    min_samples_required=10,
                    metrics={"accuracy": 0.91},
                    evaluated_at="2026-12-03T11:20:00+00:00",
                    message="OK",
                )
            )
        finally:
            mon_repo.close()

        evaluate_and_persist_alerts(
            "dep-prom-sync",
            database_url=db_url,
            thresholds=AlertThresholdConfig(),
            input_drift=DriftEvaluationResult(
                evaluation_id="dr-sync-1",
                scope="INPUT",
                deployment_id="dep-prom-sync",
                release_id=ctx["rel"].release_id,
                reference_id="ref-1",
                status="CRITICAL",
                sample_count=50,
                reference_sample_count=50,
                max_psi=0.33,
                min_p_value=0.001,
                feature_results=[],
                evaluated_at="2026-12-03T11:20:00+00:00",
                message="Critical shift",
                assumptions_note="KS",
            ),
        )

        # Scrape /metrics -> emits persisted drift, performance & active alert gauges
        prom_text = client.get("/metrics").text
        drift_lines = [
            line for line in prom_text.splitlines() if line.startswith("modelship_drift_score{")
        ]  # noqa: E501
        perf_lines = [
            line
            for line in prom_text.splitlines()
            if line.startswith("modelship_performance_metric{")
        ]  # noqa: E501
        alert_lines = [
            line for line in prom_text.splitlines() if line.startswith("modelship_active_alerts{")
        ]  # noqa: E501
        assert any(
            'deployment_id="dep-prom-sync"' in ln and 'scope="INPUT"' in ln and ln.endswith(" 0.18")
            for ln in drift_lines
        )  # noqa: E501
        assert any(
            'deployment_id="dep-prom-sync"' in ln
            and 'metric="accuracy"' in ln
            and ln.endswith(" 0.91")
            for ln in perf_lines
        )  # noqa: E501
        assert any(
            'deployment_id="dep-prom-sync"' in ln
            and 'severity="CRITICAL"' in ln
            and ln.endswith(" 1")
            for ln in alert_lines
        )  # noqa: E501
