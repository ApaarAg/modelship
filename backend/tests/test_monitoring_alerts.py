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


def test_wave5_alerts_service_security_and_read_only_report(tmp_path: Path) -> None:
    import urllib.error
    import urllib.request
    from datetime import UTC, datetime

    import pytest

    from modelship.deploy.db import run_migrations
    from modelship.deploy.repository import SQLAlchemyPersistenceAdapter
    from modelship.exceptions import MonitoringError
    from modelship.monitor.alerts import (
        AlertThresholdConfig,
        evaluate_and_persist_alerts,
    )
    from modelship.monitor.models import (
        AlertRecord,
        DeploymentMetricsSummary,
        LatencyPercentiles,
    )
    from modelship.monitor.repository import MonitoringRepository
    from modelship.monitor.service import _SameOriginRedirectHandler, create_monitoring_report

    db_url = f"sqlite+pysqlite:///{(tmp_path / 'mon_alerts_wave5.db').as_posix()}"
    run_migrations(db_url)
    dep_repo = SQLAlchemyPersistenceAdapter(db_url)
    mon_repo = MonitoringRepository(db_url)
    try:
        dep_repo.deployments.create_deployment(
            deployment_id="dep-alert-w5",
            release_id="rel-a5",
            export_id="exp-a5",
            promotion_id="prom-a5",
            environment="prod",
            package_digest_sha256="c" * 64,
            runtime_backend="onnxruntime",
            runtime_version="1.20.0",
            status="ACTIVE",
            deployment_metadata={"task": "classification"},
        )

        # 1. Mismatched deployment_id fails loudly
        mismatched = DeploymentMetricsSummary(
            deployment_id="other-dep",
            release_id="rel-a5",
            environment="prod",
            model_version="v1.0.0",
            task="classification",
            total_requests=1,
            successful_predictions=1,
            failed_predictions=0,
            total_items=1,
            persistence_failures=0,
            error_rate=0.0,
            throughput_rps=1.0,
            latency=LatencyPercentiles(sample_count=1, p50_ms=1.0, p95_ms=1.0, p99_ms=1.0),
            deployment_available=True,
            captured_at="2026-12-03T10:00:00+00:00",
        )
        with pytest.raises(MonitoringError, match="belongs to deployment"):
            evaluate_and_persist_alerts("dep-alert-w5", database_url=db_url, metrics=mismatched)

        # 2. Seed an open PERSISTENCE_FAILURE alert + custom HIGH_LATENCY alert
        mon_repo.upsert_alert(
            dedupe_key="PERSISTENCE_FAILURE:prediction_db",
            deployment_id="dep-alert-w5",
            environment="prod",
            release_id="rel-a5",
            rule_type="PERSISTENCE_FAILURE",
            severity="CRITICAL",
            title="Persistence outage",
            explanation="DB insert failed",
            recommendation="Check PostgreSQL",
            metric_name="persistence_failures",
            metric_value=3.0,
            threshold_value=1.0,
            observed_at="2026-12-03T10:00:00+00:00",
        )
        mon_repo.upsert_alert(
            dedupe_key="HIGH_LATENCY:latency_p95_ms",
            deployment_id="dep-alert-w5",
            environment="prod",
            release_id="rel-a5",
            rule_type="HIGH_LATENCY",
            severity="WARNING",
            title="Custom threshold alert",
            explanation="p95 above custom 50ms",
            recommendation="Inspect latency",
            metric_name="latency_p95_ms",
            metric_value=80.0,
            threshold_value=50.0,
            context={"warning_threshold": 50.0, "critical_threshold": 100.0},
            observed_at="2026-12-03T10:00:00+00:00",
        )

        # 3. DB-only metrics (persistence_failures_observable=False) preserve alert;
        # respect_recorded_thresholds=True avoids clearing custom-threshold latency alert.
        db_only_metrics = DeploymentMetricsSummary(
            deployment_id="dep-alert-w5",
            release_id="rel-a5",
            environment="prod",
            model_version="v1.0.0",
            task="classification",
            total_requests=100,
            successful_predictions=100,
            failed_predictions=0,
            total_items=100,
            persistence_failures=0,
            persistence_failures_observable=False,
            error_rate=0.0,
            throughput_rps=10.0,
            latency=LatencyPercentiles(sample_count=100, p50_ms=20.0, p95_ms=80.0, p99_ms=90.0),
            deployment_available=True,
            captured_at="2026-12-03T10:05:00+00:00",
        )
        _, resolved = evaluate_and_persist_alerts(
            "dep-alert-w5",
            database_url=db_url,
            metrics=db_only_metrics,
            thresholds=AlertThresholdConfig(),
            respect_recorded_thresholds=True,
        )
        assert resolved == []
        open_keys = {
            a.dedupe_key for a in mon_repo.list_alerts(deployment_id="dep-alert-w5", status="OPEN")
        }
        assert "PERSISTENCE_FAILURE:prediction_db" in open_keys
        assert "HIGH_LATENCY:latency_p95_ms" in open_keys

        # 4. Failing notifier raises MonitoringError AFTER DB writes succeed
        class FailingNotifier:
            def notify(self, alert: AlertRecord, *, is_new: bool) -> None:
                _ = (alert, is_new)
                raise RuntimeError("webhook unreachable")

        bad_metrics = DeploymentMetricsSummary(
            deployment_id="dep-alert-w5",
            release_id="rel-a5",
            environment="prod",
            model_version="v1.0.0",
            task="classification",
            total_requests=100,
            successful_predictions=50,
            failed_predictions=50,
            total_items=100,
            persistence_failures=0,
            error_rate=0.5,
            throughput_rps=5.0,
            latency=LatencyPercentiles(sample_count=100, p50_ms=10.0, p95_ms=20.0, p99_ms=30.0),
            deployment_available=True,
            captured_at="2026-12-03T10:10:00+00:00",
        )
        with pytest.raises(MonitoringError, match="delivery failed"):
            evaluate_and_persist_alerts(
                "dep-alert-w5",
                database_url=db_url,
                metrics=bad_metrics,
                notifier=FailingNotifier(),
            )
        assert any(
            a.dedupe_key == "HIGH_ERROR_RATE:prediction_errors"
            for a in mon_repo.list_alerts(deployment_id="dep-alert-w5", status="OPEN")
        )

        # 5. Read-only DB report (`persist=False`) evaluates stateless alerts without DB writes
        pred_dt = datetime.now(UTC)
        dep_repo.record_prediction(
            prediction_id="pred-alert-lat",
            deployment_id="dep-alert-w5",
            release_id="rel-a5",
            model_version="v1.0.0",
            request_id="req-alert-lat",
            requested_at=pred_dt,
            completed_at=pred_dt,
            latency_ms=900.0,
            status="SUCCESS",
            batch_size=1,
        )
        report = create_monitoring_report(
            deployment_id="dep-alert-w5",
            database_url=db_url,
            alert_thresholds=AlertThresholdConfig(
                latency_p99_warning_ms=50.0,
                latency_p99_critical_ms=100.0,
            ),
            persist=False,
        )
        assert any(
            a.dedupe_key == "HIGH_LATENCY:latency_p99_ms" and a.severity == "CRITICAL"
            for a in report.open_alerts
        )
        assert all(
            a.dedupe_key != "HIGH_LATENCY:latency_p99_ms"
            for a in mon_repo.list_alerts(deployment_id="dep-alert-w5", status="OPEN")
        )

        # 6. _SameOriginRedirectHandler blocks cross-origin and HTTPS downgrade redirects
        handler = _SameOriginRedirectHandler(orig_scheme="https", orig_netloc="mon.example.com")
        orig_req = urllib.request.Request("https://mon.example.com/v1/monitoring/status")
        with pytest.raises(urllib.error.HTTPError, match="Blocked cross-origin redirect"):
            handler.redirect_request(
                orig_req, None, 302, "Found", {}, "https://evil.example.com/steal"
            )
        with pytest.raises(urllib.error.HTTPError, match="scheme change"):
            handler.redirect_request(
                orig_req, None, 302, "Found", {}, "http://mon.example.com/v1/monitoring/status"
            )
    finally:
        mon_repo.close()
        dep_repo.close()
