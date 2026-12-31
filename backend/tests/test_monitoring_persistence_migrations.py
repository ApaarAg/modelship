"""Tests for Stage 3 monitoring ORM tables, Alembic 0002 migration, and repository."""

import subprocess
import sys
from datetime import UTC
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import inspect

from modelship.deploy.db import create_db_engine, run_migrations
from modelship.deploy.package import create_deployment_package
from modelship.deploy.repository import SQLAlchemyPersistenceAdapter
from modelship.exceptions import MonitoringError
from modelship.monitor.models import (
    DeploymentMetricsSummary,
    DriftEvaluationResult,
    GroundTruthLabelInput,
    LatencyPercentiles,
    MonitoringSnapshotRecord,
    PerformanceEvaluationResult,
)
from modelship.monitor.repository import MonitoringRepository, ensure_monitoring_tables
from modelship.serve.app import create_app
from modelship.serve.config import ServingSettings
from tests.test_deployment_package import _setup_promoted_export


def test_monitor_repository_imports_without_torch() -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; "
                "from modelship.monitor.repository import MonitoringRepository; "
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


def test_alembic_0002_upgrade_downgrade_and_monitoring_repository(tmp_path: Path) -> None:
    db_url = f"sqlite+pysqlite:///{(tmp_path / 'mon_stage3.db').as_posix()}"

    # Upgrade to head creates M7 + all 6 M8 tables cleanly
    run_migrations(db_url)
    ensure_monitoring_tables(db_url)
    engine = create_db_engine(db_url)
    tables = set(inspect(engine).get_table_names())
    assert {
        "deployments",
        "predictions",
        "prediction_outcomes",
        "monitoring_snapshots",
        "drift_evaluations",
        "ground_truth_labels",
        "performance_evaluations",
        "monitoring_alerts",
    }.issubset(tables)
    engine.dispose()

    # Downgrade 0002 -> 0001 drops only M8 tables while preserving M7 tables
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.downgrade(cfg, "0001_deployments_and_predictions")
    engine_mid = create_db_engine(db_url)
    tables_mid = set(inspect(engine_mid).get_table_names())
    assert {"deployments", "predictions"}.issubset(tables_mid)
    assert "monitoring_alerts" not in tables_mid
    assert "ground_truth_labels" not in tables_mid
    engine_mid.dispose()

    # Re-upgrade back to head cleanly
    run_migrations(db_url)

    # Start real FastAPI service recording prediction + prediction_outcomes in DB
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
        deployment_id="dep-mon-db-1",
    )
    sample_img = [[[[0.2] * 32 for _ in range(32)]]]
    with TestClient(create_app(settings)) as client:
        r = client.post("/v1/predict", json={"inputs": {"image": sample_img}})
        assert r.status_code == 200
        pred_id = r.json()["prediction_id"]
        assert pred_id is not None

    mon_repo = MonitoringRepository(db_url)
    try:
        # 1. Ground truth labels + duplicate protection
        lbls = mon_repo.add_ground_truth_labels(
            [GroundTruthLabelInput(prediction_id=pred_id, true_label="c1", label_source="audit")]
        )
        assert len(lbls) == 1
        assert lbls[0].true_label == "c1"

        with pytest.raises(MonitoringError, match="already recorded"):
            mon_repo.add_ground_truth_labels(
                [GroundTruthLabelInput(prediction_id=pred_id, true_label="c2")]
            )

        pairs = mon_repo.fetch_labeled_prediction_pairs("dep-mon-db-1")
        assert len(pairs) == 1
        lbl_rec, outcome_item, pred_rec = pairs[0]
        assert lbl_rec.prediction_id == pred_id
        assert pred_rec.status == "SUCCESS"
        assert outcome_item is not None
        assert outcome_item.predicted_value in {"c0", "c1", "c2", "c3"}

        # 2. Snapshots roundtrip
        snap = MonitoringSnapshotRecord(
            snapshot_id="snap-1",
            deployment_id="dep-mon-db-1",
            release_id=ctx["rel"].release_id,
            environment="staging",
            captured_at="2026-12-03T11:00:00+00:00",
            metrics=DeploymentMetricsSummary(
                deployment_id="dep-mon-db-1",
                release_id=ctx["rel"].release_id,
                environment="staging",
                model_version="1.0.0",
                task="classification",
                total_requests=1,
                successful_predictions=1,
                failed_predictions=0,
                total_items=1,
                persistence_failures=0,
                error_rate=0.0,
                throughput_rps=1.0,
                latency=LatencyPercentiles(sample_count=1, p50_ms=2.0, p95_ms=2.0, p99_ms=2.0),
                deployment_available=True,
                captured_at="2026-12-03T11:00:00+00:00",
            ),
        )
        mon_repo.record_snapshot(snap)
        assert len(mon_repo.list_snapshots("dep-mon-db-1")) == 1

        # 3. Idempotent drift evaluations
        drift_res = DriftEvaluationResult(
            evaluation_id="drift-1",
            scope="INPUT",
            deployment_id="dep-mon-db-1",
            release_id=ctx["rel"].release_id,
            reference_id="ref-1",
            status="NORMAL",
            sample_count=50,
            reference_sample_count=100,
            max_psi=0.02,
            min_p_value=0.45,
            feature_results=[],
            evaluated_at="2026-12-03T11:00:00+00:00",
            message="No significant drift.",
            assumptions_note="KS+PSI baseline",
        )
        first = mon_repo.record_drift_evaluation(drift_res, idempotency_key="cycle-001")
        second = mon_repo.record_drift_evaluation(
            drift_res.model_copy(update={"evaluation_id": "drift-duplicate-attempt"}),
            idempotency_key="cycle-001",
        )
        assert first.evaluation_id == second.evaluation_id == "drift-1"
        assert len(mon_repo.list_drift_evaluations("dep-mon-db-1")) == 1

        # 4. Performance evaluation roundtrip
        perf_res = PerformanceEvaluationResult(
            perf_eval_id="perf-1",
            deployment_id="dep-mon-db-1",
            release_id=ctx["rel"].release_id,
            task="classification",
            status="OK",
            labeled_count=1,
            matched_prediction_count=1,
            min_samples_required=1,
            metrics={"accuracy": 1.0, "total_samples": 1},
            evaluated_at="2026-12-03T11:00:00+00:00",
            message="OK",
        )
        mon_repo.record_performance_evaluation(perf_res)
        assert len(mon_repo.list_performance_evaluations("dep-mon-db-1")) == 1

        # 5. Deduplicated alerts & resolution
        a1, created1 = mon_repo.upsert_alert(
            dedupe_key="HIGH_LATENCY:default",
            deployment_id="dep-mon-db-1",
            environment="staging",
            release_id=ctx["rel"].release_id,
            rule_type="HIGH_LATENCY",
            severity="WARNING",
            title="High p95 latency",
            explanation="p95=300ms exceeded warning threshold 250ms.",
            recommendation="Check CPU saturation or batch size.",
            metric_name="latency_p95_ms",
            metric_value=300.0,
            threshold_value=250.0,
        )
        a2, created2 = mon_repo.upsert_alert(
            dedupe_key="HIGH_LATENCY:default",
            deployment_id="dep-mon-db-1",
            environment="staging",
            release_id=ctx["rel"].release_id,
            rule_type="HIGH_LATENCY",
            severity="CRITICAL",
            title="High p95 latency",
            explanation="p95=1200ms exceeded critical threshold 1000ms.",
            recommendation="Inspect runtime latency immediately.",
            metric_name="latency_p95_ms",
            metric_value=1200.0,
            threshold_value=1000.0,
        )
        assert created1 is True
        assert created2 is False
        assert a1.alert_id == a2.alert_id
        assert a2.occurrence_count == 2
        assert a2.severity == "CRITICAL"

        resolved = mon_repo.resolve_open_alert_by_key(
            deployment_id="dep-mon-db-1",
            dedupe_key="HIGH_LATENCY:default",
            note="Recovered cleanly.",
        )
        assert resolved is not None and resolved.status == "RESOLVED"
        assert len(mon_repo.list_alerts(deployment_id="dep-mon-db-1", status="OPEN")) == 0

        # 6. SQL injection strings handled cleanly by parameterized queries
        assert mon_repo.get_deployment("dep-mon-db-1' OR '1'='1") is None
        assert mon_repo.list_alerts(deployment_id="' OR 1=1 --") == []
    finally:
        mon_repo.close()
        SQLAlchemyPersistenceAdapter(db_url).close()


def test_monitoring_repository_fails_cleanly_on_unmigrated_or_unavailable_db(
    tmp_path: Path,
) -> None:  # noqa: E501
    from modelship.exceptions import PersistenceError

    empty_db = f"sqlite+pysqlite:///{(tmp_path / 'empty_unmigrated.db').as_posix()}"
    with pytest.raises(PersistenceError, match="mship deploy migrate"):
        ensure_monitoring_tables(empty_db)

    bad_repo = MonitoringRepository(empty_db)
    try:
        assert bad_repo.ping() is True
        with pytest.raises(PersistenceError):
            bad_repo.list_alerts()
    finally:
        bad_repo.close()


def test_monitoring_repository_wave1_regressions(tmp_path: Path) -> None:
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import BigInteger

    from modelship.deploy.db import run_migrations
    from modelship.deploy.repository import SQLAlchemyPersistenceAdapter
    from modelship.monitor.db import MonitoringSnapshotORM
    from modelship.monitor.models import (
        DeploymentMetricsSummary,
        GroundTruthLabelInput,
        LatencyPercentiles,
        MonitoringSnapshotRecord,
        PredictionOutcomeItem,
    )

    assert isinstance(MonitoringSnapshotORM.__table__.c.total_requests.type, BigInteger)
    assert isinstance(MonitoringSnapshotORM.__table__.c.successful_predictions.type, BigInteger)
    assert isinstance(MonitoringSnapshotORM.__table__.c.failed_predictions.type, BigInteger)
    assert isinstance(MonitoringSnapshotORM.__table__.c.persistence_failures.type, BigInteger)

    db_url = f"sqlite+pysqlite:///{(tmp_path / 'mon_wave1.db').as_posix()}"
    run_migrations(db_url)
    dep_repo = SQLAlchemyPersistenceAdapter(db_url)
    mon_repo = MonitoringRepository(db_url)
    try:
        dep_repo.deployments.create_deployment(
            deployment_id="dep-wave1",
            release_id="rel-1",
            export_id="exp-1",
            promotion_id="prom-1",
            environment="staging",
            package_digest_sha256="a" * 64,
            runtime_backend="onnxruntime",
            runtime_version="1.20.0",
            status="ACTIVE",
            deployment_metadata={"task": "classification", "class_labels": ["a", "b"]},
        )
        # Updating an existing deployment preserves/merges metadata cleanly
        updated = dep_repo.deployments.create_deployment(
            deployment_id="dep-wave1",
            release_id="rel-1",
            export_id="exp-1",
            promotion_id="prom-1",
            environment="staging",
            package_digest_sha256="a" * 64,
            runtime_backend="onnxruntime",
            runtime_version="1.20.0",
            status="ACTIVE",
            deployment_metadata={"env": "staging"},
        )
        assert updated.deployment_metadata["task"] == "classification"
        assert updated.deployment_metadata["env"] == "staging"

        # BigInteger counters (> 2**31) persist via MonitoringRepository
        big_count = 2**31 + 999
        mon_repo.record_snapshot(
            MonitoringSnapshotRecord(
                snapshot_id="snap-big-1",
                deployment_id="dep-wave1",
                release_id="rel-1",
                environment="staging",
                metrics=DeploymentMetricsSummary(
                    deployment_id="dep-wave1",
                    release_id="rel-1",
                    environment="staging",
                    model_version="v1.0.1",
                    task="classification",
                    total_requests=big_count,
                    successful_predictions=big_count - 5,
                    failed_predictions=5,
                    total_items=big_count,
                    persistence_failures=big_count - 10,
                    throughput_rps=12.5,
                    error_rate=0.001,
                    latency=LatencyPercentiles(
                        sample_count=10,
                        p50_ms=1.0,
                        p95_ms=2.0,
                        p99_ms=3.0,
                    ),
                    deployment_available=True,
                    captured_at=datetime.now(UTC).isoformat(),
                ),
                captured_at=datetime.now(UTC).isoformat(),
            )
        )
        snaps = mon_repo.list_snapshots(deployment_id="dep-wave1")
        assert snaps[0].metrics.total_requests == big_count
        assert snaps[0].metrics.persistence_failures == big_count - 10

        # Alert severity de-escalation updates active severity & records peak_severity
        t0 = "2026-12-03T10:00:00+00:00"
        t1 = "2026-12-03T10:05:00+00:00"
        _, created = mon_repo.upsert_alert(
            dedupe_key="HIGH_LATENCY:p95",
            deployment_id="dep-wave1",
            environment="staging",
            release_id="rel-1",
            rule_type="HIGH_LATENCY",
            severity="CRITICAL",
            title="Critical latency",
            explanation="p95 very high",
            recommendation="Scale replicas",
            metric_name="p95_latency_ms",
            metric_value=500.0,
            threshold_value=200.0,
            observed_at=t0,
        )
        assert created is True
        de_esc, created_second = mon_repo.upsert_alert(
            dedupe_key="HIGH_LATENCY:p95",
            deployment_id="dep-wave1",
            environment="staging",
            release_id="rel-1",
            rule_type="HIGH_LATENCY",
            severity="WARNING",
            title="Warning latency",
            explanation="p95 elevated",
            recommendation="Watch p95",
            metric_name="p95_latency_ms",
            metric_value=150.0,
            threshold_value=100.0,
            observed_at=t1,
        )
        assert created_second is False
        assert de_esc.severity == "WARNING"
        assert de_esc.threshold_value == pytest.approx(100.0)
        assert de_esc.context["peak_severity"] == "CRITICAL"

        # Older observed_at cannot clear a newer breach, whereas newer observed_at resolves it
        assert (
            mon_repo.resolve_open_alert_by_key(
                deployment_id="dep-wave1",
                dedupe_key="HIGH_LATENCY:p95",
                note="stale clear",
                observed_at="2026-12-03T10:02:00+00:00",
            )
            is None
        )
        resolved = mon_repo.resolve_open_alert_by_key(
            deployment_id="dep-wave1",
            dedupe_key="HIGH_LATENCY:p95",
            note="recovered",
            observed_at="2026-12-03T10:06:00+00:00",
        )
        assert resolved is not None
        assert resolved.status == "RESOLVED"

        # Offset ISO timestamps in fetch_labeled_prediction_pairs normalize cleanly to UTC
        base_dt = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
        dep_repo.record_prediction(
            prediction_id="pred-utc-1",
            deployment_id="dep-wave1",
            release_id="rel-1",
            model_version="v1.0.1",
            request_id="req-utc-1",
            requested_at=base_dt,
            completed_at=base_dt,
            latency_ms=5.0,
            status="SUCCESS",
            batch_size=1,
            predicted_outcomes=[
                PredictionOutcomeItem(
                    sample_index=0,
                    task="classification",
                    predicted_value="a",
                    confidence=0.9,
                )
            ],
        )
        mon_repo.add_ground_truth_labels(
            [
                GroundTruthLabelInput(
                    prediction_id="pred-utc-1",
                    sample_index=0,
                    true_label="a",
                )
            ],
            skip_duplicates=True,
        )
        now_utc = datetime.now(UTC)
        ist_tz = timezone(timedelta(hours=5, minutes=30))
        pairs = mon_repo.fetch_labeled_prediction_pairs(
            "dep-wave1",
            since=(now_utc - timedelta(minutes=2)).astimezone(ist_tz),
            until=(now_utc + timedelta(minutes=2)).astimezone(ist_tz),
        )
        assert len(pairs) == 1

        # Savepoint per item keeps non-duplicate labels when duplicate exists in same batch
        dep_repo.record_prediction(
            prediction_id="pred-utc-2",
            deployment_id="dep-wave1",
            release_id="rel-1",
            model_version="v1.0.1",
            request_id="req-utc-2",
            requested_at=base_dt,
            completed_at=base_dt,
            latency_ms=5.0,
            status="SUCCESS",
            batch_size=1,
            predicted_outcomes=[
                PredictionOutcomeItem(
                    sample_index=0,
                    task="classification",
                    predicted_value="b",
                    confidence=0.8,
                )
            ],
        )
        inserted = mon_repo.add_ground_truth_labels(
            [
                GroundTruthLabelInput(prediction_id="pred-utc-1", sample_index=0, true_label="a"),
                GroundTruthLabelInput(prediction_id="pred-utc-2", sample_index=0, true_label="b"),
            ],
            skip_duplicates=True,
        )
        assert [rec.prediction_id for rec in inserted] == ["pred-utc-2"]
    finally:
        mon_repo.close()
        dep_repo.close()
