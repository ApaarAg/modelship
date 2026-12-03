"""Tests for Stage 2 thread-safe metrics instrumentation and Prometheus /metrics endpoint."""

import concurrent.futures
import re
import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from modelship.monitor.metrics import DeploymentIdentity, MetricsRegistry
from modelship.serve.app import create_app
from modelship.serve.config import ServingSettings
from tests.test_deployment_package import _setup_promoted_export


def test_metrics_module_imports_without_torch_or_scipy() -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; "
                "from modelship.monitor.metrics import MetricsRegistry; "
                "assert 'torch' not in sys.modules; "
                "assert 'mlflow' not in sys.modules; "
                "assert 'scipy' not in sys.modules"
            ),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout


def test_metrics_registry_thread_safety_and_multi_deployment_isolation() -> None:
    reg = MetricsRegistry(window_size=128)
    dep_a = DeploymentIdentity(
        deployment_id="dep-staging-a",
        release_id="rel-1",
        environment="staging",
        model_version="1.0.0",
        task="classification",
    )
    dep_b = DeploymentIdentity(
        deployment_id="dep-prod-b",
        release_id="rel-2",
        environment="production",
        model_version="2.0.0",
        task="regression",
    )
    reg.register_deployment(dep_a, available=True)
    reg.register_deployment(dep_b, available=False)

    def _worker_a(idx: int) -> None:
        reg.record_prediction(
            dep_a,
            success=(idx % 5 != 0),
            latency_ms=float((idx % 20) + 1),
            batch_size=2,
            persistence_failed=(idx == 3),
        )

    def _worker_b(idx: int) -> None:
        reg.record_prediction(
            dep_b,
            success=True,
            latency_ms=50.0 + idx,
            batch_size=1,
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futs = [pool.submit(_worker_a, i) for i in range(100)]
        futs.extend(pool.submit(_worker_b, i) for i in range(40))
        for f in futs:
            f.result()

    sum_a = reg.get_summary(deployment_id="dep-staging-a")
    sum_b = reg.get_summary(deployment_id="dep-prod-b")
    assert sum_a.total_requests == 100
    assert sum_a.successful_predictions == 80
    assert sum_a.failed_predictions == 20
    assert sum_a.total_items == 200
    assert sum_a.persistence_failures == 1
    assert sum_a.deployment_available is True
    assert sum_a.latency.p50_ms is not None and sum_a.latency.p95_ms is not None
    assert sum_a.latency.p95_ms >= sum_a.latency.p50_ms

    assert sum_b.total_requests == 40
    assert sum_b.failed_predictions == 0
    assert sum_b.total_items == 40
    assert sum_b.deployment_available is False

    prom_text = reg.render_prometheus()
    assert 'deployment_id="dep-staging-a"' in prom_text
    assert 'deployment_id="dep-prod-b"' in prom_text
    assert "modelship_predictions_total{" in prom_text
    assert "modelship_prediction_latency_seconds_bucket{" in prom_text
    assert "request_id" not in prom_text
    assert "prediction_id" not in prom_text


def test_fastapi_prometheus_metrics_bounded_labels_and_auth(tmp_path: Path) -> None:
    ctx = _setup_promoted_export(tmp_path, environment="staging")
    from modelship.deploy.package import create_deployment_package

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
        deployment_id="dep-prom-test",
        monitoring_auth_token="secret-mon-token-xyz",
    )
    api = create_app(settings)
    sample_img = [[[[0.15] * 32 for _ in range(32)]]]

    with TestClient(api) as client:
        # Unauthorized monitoring access rejected safely
        unauth = client.get("/metrics")
        assert unauth.status_code == 401
        assert "secret-mon-token-xyz" not in unauth.text
        assert client.get("/v1/monitoring/status").status_code == 401

        # Valid predictions & HTTP error traffic (including arbitrary 404 path fuzz)
        ok_resp = client.post("/v1/predict", json={"inputs": {"image": sample_img}})
        assert ok_resp.status_code == 200
        client.post("/v1/predict", json={"inputs": {"image": [[1.0]]}})  # 422
        client.get("/some/random/unbounded/path/12345")  # 404 collapsed to /_unmatched

        auth_headers = {"Authorization": "Bearer secret-mon-token-xyz"}
        prom = client.get("/metrics", headers=auth_headers)
        assert prom.status_code == 200
        assert "text/plain" in prom.headers["content-type"]
        text = prom.text
        assert 'deployment_id="dep-prom-test"' in text
        assert "modelship_predictions_total{" in text
        assert 'status="success"' in text
        assert 'status="error"' in text
        assert "modelship_deployment_available{" in text
        assert "modelship_prediction_latency_p50_ms{" in text
        assert "modelship_prediction_latency_p95_ms{" in text
        assert "modelship_prediction_latency_p99_ms{" in text
        assert 'path_template="/_unmatched"' in text
        assert "12345" not in text  # High-cardinality path segments never appear in metrics!
        assert "req_" not in text  # Request IDs never appear in metrics!

        status_resp = client.get(
            "/v1/monitoring/status",
            headers={"X-ModelShip-Monitoring-Token": "secret-mon-token-xyz"},
        )
        assert status_resp.status_code == 200
        st = status_resp.json()
        assert st["metrics"]["total_requests"] == 2
        assert st["metrics"]["successful_predictions"] == 1
        assert st["metrics"]["failed_predictions"] == 1
        assert st["input_summary"]["metadata"]["raw_inputs_stored"] is False
        assert "image_ch0_mean" in st["input_summary"]["features"]
        assert st["prediction_summary"]["valid_count"] == 1


def test_metrics_disabled_configuration(tmp_path: Path) -> None:
    api = create_app(ServingSettings(package_dir=tmp_path / "missing", enable_metrics=False))
    with TestClient(api) as client:
        assert client.get("/health/live").status_code == 200
        assert client.get("/metrics").status_code == 404
        assert client.get("/v1/monitoring/status").status_code == 404


def test_bounded_window_concurrent_scrape_and_db_outage_metrics(tmp_path: Path) -> None:
    from modelship.deploy.db import run_migrations
    from modelship.deploy.package import create_deployment_package
    from modelship.deploy.repository import SQLAlchemyPersistenceAdapter
    from modelship.exceptions import PersistenceError

    db_url = f"sqlite+pysqlite:///{(tmp_path / 'outage_metrics.db').as_posix()}"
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

    class _OutageDB(SQLAlchemyPersistenceAdapter):
        def ping(self) -> bool:
            return False

        def record_prediction(self, **kwargs):  # type: ignore[override]
            raise PersistenceError("Simulated DB outage")

    api = create_app(
        ServingSettings(
            package_dir=pkg_dir,
            environment="staging",
            keys_dir=ctx["keys_dir"],
            trust_policy_path=tmp_path / "trust" / "policy.json",
            require_signature=True,
            deployment_id="dep-bounded",
            metrics_window_size=64,
            persistence_mode="serve_unrecorded",
        ),
        persistence=_OutageDB(db_url),
    )
    sample_img = [[[[0.1] * 32 for _ in range(32)]]]
    with TestClient(api) as client:
        # Exceed metrics_window_size=64 cleanly while scraping /metrics concurrently
        def _send_one(_i: int) -> None:
            r = client.post("/v1/predict", json={"inputs": {"image": sample_img}})
            assert r.status_code == 200
            assert r.json()["recorded"] is False

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            futs = [pool.submit(_send_one, i) for i in range(80)]
            for f in futs:
                f.result()

        st = client.get("/v1/monitoring/status").json()
        assert st["metrics"]["total_requests"] == 80
        assert st["metrics"]["persistence_failures"] == 80
        # Ring buffer stays strictly bounded at metrics_window_size=64
        assert st["metrics"]["latency"]["sample_count"] == 64

        prom_text = client.get("/metrics").text
        assert re.search(
            r"modelship_prediction_persistence_failures_total"
            r'\{[^}]*mode="serve_unrecorded"[^}]*\} 80\b',
            prom_text,
        )
