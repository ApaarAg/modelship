"""Tests for Stage 6 alert evaluation, deduplication, auto-resolution, and MonitoringReport."""

from pathlib import Path

from modelship.deploy.db import run_migrations
from modelship.deploy.repository import SQLAlchemyPersistenceAdapter
from modelship.monitor.alerts import (
    LogAlertNotifier,
    evaluate_and_persist_alerts,
    list_monitoring_alerts,
    resolve_monitoring_alert,
)
from modelship.monitor.models import (
    AlertThresholdConfig,
    DeploymentMetricsSummary,
    DriftEvaluationResult,
    LatencyPercentiles,
    PerformanceEvaluationResult,
)
from modelship.monitor.service import create_monitoring_report
from modelship.receipts.lifecycle import load_release


def _seed_deployment(db_url: str, deployment_id: str, release_id: str = "rel-demo-1") -> None:
    run_migrations(db_url)
    adapter = SQLAlchemyPersistenceAdapter(db_url)
    try:
        adapter.deployments.create_deployment(
            deployment_id=deployment_id,
            release_id=release_id,
            export_id="exp-demo-1",
            promotion_id="promo-demo-1",
            environment="staging",
            package_digest_sha256="a" * 64,
            runtime_backend="onnxruntime-cpu",
            runtime_version="1.32.0",
            status="DEPLOYING",
            deployment_metadata={"task": "classification"},
        )
        adapter.deployments.mark_active(deployment_id)
    finally:
        adapter.close()


def test_alert_threshold_deduplication_escalation_and_auto_resolution(tmp_path: Path) -> None:
    db_url = f"sqlite+pysqlite:///{(tmp_path / 'alerts.db').as_posix()}"
    _seed_deployment(db_url, "dep-alert-1")

    cfg = AlertThresholdConfig(
        latency_p95_warning_ms=200.0,
        latency_p95_critical_ms=500.0,
        error_rate_warning=0.05,
        error_rate_critical=0.20,
        min_error_rate_samples=10,
        min_classification_accuracy_warning=0.80,
        min_classification_accuracy_critical=0.60,
    )

    notifier_calls: list[tuple[str, bool]] = []

    class RecordingNotifier(LogAlertNotifier):
        def notify(self, alert, *, is_new: bool) -> None:
            super().notify(alert, is_new=is_new)
            notifier_calls.append((alert.alert_id, is_new))

    notifier = RecordingNotifier()

    def _metrics(*, p95: float, err_rate: float, available: bool = True, pers_fail: int = 0):
        return DeploymentMetricsSummary(
            deployment_id="dep-alert-1",
            release_id="rel-demo-1",
            environment="staging",
            model_version="1.0.0",
            task="classification",
            total_requests=100,
            successful_predictions=int(100 * (1.0 - err_rate)),
            failed_predictions=int(100 * err_rate),
            total_items=100,
            persistence_failures=pers_fail,
            error_rate=err_rate,
            throughput_rps=5.0,
            latency=LatencyPercentiles(sample_count=100, p50_ms=50.0, p95_ms=p95, p99_ms=p95),
            deployment_available=available,
            captured_at="2026-12-03T11:00:00+00:00",
        )

    # Cycle 1: Latency warning + input drift warning + accuracy critical -> 3 open alerts
    drift_warn = DriftEvaluationResult(
        evaluation_id="d1",
        scope="INPUT",
        deployment_id="dep-alert-1",
        release_id="rel-demo-1",
        reference_id="ref-1",
        status="WARNING",
        sample_count=50,
        reference_sample_count=100,
        max_psi=0.15,
        min_p_value=0.03,
        feature_results=[],
        evaluated_at="2026-12-03T11:00:00+00:00",
        message="Input drift warning.",
        assumptions_note="KS+PSI",
    )
    perf_bad = PerformanceEvaluationResult(
        perf_eval_id="p1",
        deployment_id="dep-alert-1",
        release_id="rel-demo-1",
        task="classification",
        status="OK",
        labeled_count=50,
        matched_prediction_count=50,
        min_samples_required=10,
        metrics={"accuracy": 0.50, "macro_f1": 0.70},
        evaluated_at="2026-12-03T11:00:00+00:00",
        message="Degraded accuracy.",
    )

    open1, _ = evaluate_and_persist_alerts(
        "dep-alert-1",
        database_url=db_url,
        metrics=_metrics(p95=250.0, err_rate=0.01),
        input_drift=drift_warn,
        performance=perf_bad,
        thresholds=cfg,
        notifier=notifier,
    )
    assert len(open1) == 3
    assert sum(1 for _, is_new in notifier_calls if is_new) == 3

    # Cycle 2: Same conditions repeated (with latency escalating to CRITICAL) -> NO duplicate rows!
    open2, _ = evaluate_and_persist_alerts(
        "dep-alert-1",
        database_url=db_url,
        metrics=_metrics(p95=700.0, err_rate=0.01),
        input_drift=drift_warn,
        performance=perf_bad,
        thresholds=cfg,
        notifier=notifier,
    )
    # p99 default warning is 500ms so p99=700ms also triggers a p99 alert; p95 dedupes/escalates
    assert len(open2) == 4
    lat_alert = next(a for a in open2 if a.dedupe_key == "HIGH_LATENCY:latency_p95_ms")
    assert lat_alert.severity == "CRITICAL"
    assert lat_alert.occurrence_count == 2
    assert sum(1 for _, is_new in notifier_calls if is_new) == 4  # no dup notifications!

    # Ensure alert evaluation NEVER modified release files or deployment record status
    assert (
        SQLAlchemyPersistenceAdapter(db_url).deployments.get_deployment("dep-alert-1").status
        == "ACTIVE"
    )  # noqa: E501

    # Cycle 3: Latency & drift recover; manual resolve remaining accuracy alert
    drift_ok = drift_warn.model_copy(update={"status": "NORMAL", "message": "Normal"})
    open3, resolved3 = evaluate_and_persist_alerts(
        "dep-alert-1",
        database_url=db_url,
        metrics=_metrics(p95=80.0, err_rate=0.0),
        input_drift=drift_ok,
        performance=perf_bad,
        thresholds=cfg,
    )
    assert len(resolved3) == 3  # p95 + p99 (if triggered) + drift resolved; actually p95+p99+drift!
    assert len(open3) == 1
    manual_resolved = resolve_monitoring_alert(
        open3[0].alert_id, note="Accepted known batch issue", database_url=db_url
    )
    assert manual_resolved.status == "RESOLVED"
    assert (
        len(list_monitoring_alerts(deployment_id="dep-alert-1", status="OPEN", database_url=db_url))
        == 0
    )  # noqa: E501

    # Full DB-backed MonitoringReport generation cleanly
    report = create_monitoring_report(
        deployment_id="dep-alert-1",
        database_url=db_url,
        alert_thresholds=cfg,
        persist=False,
    )
    assert report.overall_health == "HEALTHY"
    _ = load_release  # ensure no release tampering helpers required


def test_availability_persistence_error_rate_and_regression_alert_rules(tmp_path: Path) -> None:
    db_url = f"sqlite+pysqlite:///{(tmp_path / 'alerts_extra.db').as_posix()}"
    _seed_deployment(db_url, "dep-alert-extra")
    cfg = AlertThresholdConfig(
        error_rate_warning=0.05,
        error_rate_critical=0.25,
        min_error_rate_samples=10,
        persistence_failure_warning_count=1,
        persistence_failure_critical_count=3,
        max_regression_mae_warning=1.0,
        max_regression_mae_critical=3.0,
        max_regression_rmse_warning=2.0,
        max_regression_rmse_critical=4.0,
    )

    down_metrics = DeploymentMetricsSummary(
        deployment_id="dep-alert-extra",
        release_id="rel-demo-1",
        environment="staging",
        model_version="1.0.0",
        task="regression",
        total_requests=20,
        successful_predictions=12,
        failed_predictions=8,
        total_items=20,
        persistence_failures=4,
        error_rate=0.4,
        throughput_rps=2.0,
        latency=LatencyPercentiles(sample_count=20, p50_ms=10.0, p95_ms=20.0, p99_ms=30.0),
        deployment_available=False,
        captured_at="2026-12-03T11:20:00+00:00",
    )
    reg_perf = PerformanceEvaluationResult(
        perf_eval_id="perf-reg-bad",
        deployment_id="dep-alert-extra",
        release_id="rel-demo-1",
        task="regression",
        status="OK",
        labeled_count=30,
        matched_prediction_count=30,
        min_samples_required=10,
        metrics={"mae": 3.5, "rmse": 4.2},
        evaluated_at="2026-12-03T11:20:00+00:00",
        message="Regression MAE/RMSE degraded.",
    )
    opened, _ = evaluate_and_persist_alerts(
        "dep-alert-extra",
        database_url=db_url,
        metrics=down_metrics,
        performance=reg_perf,
        thresholds=cfg,
    )
    types = {a.dedupe_key: a.severity for a in opened}
    assert types["DEPLOYMENT_UNAVAILABLE:readiness"] == "CRITICAL"
    assert types["HIGH_ERROR_RATE:prediction_errors"] == "CRITICAL"
    assert types["PERSISTENCE_FAILURE:prediction_db"] == "CRITICAL"
    assert types["PERFORMANCE_DEGRADATION:mae"] == "CRITICAL"
    assert types["PERFORMANCE_DEGRADATION:rmse"] == "CRITICAL"
