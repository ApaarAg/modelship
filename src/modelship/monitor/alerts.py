"""Configurable alert rule engine, deduplication, auto-resolution, and notifier protocol."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from modelship.exceptions import MonitoringError
from modelship.logging import get_logger
from modelship.monitor.models import (
    AlertRecord,
    AlertRuleType,
    AlertSeverity,
    AlertStatus,
    AlertThresholdConfig,
    DeploymentMetricsSummary,
    DriftEvaluationResult,
    PerformanceEvaluationResult,
)
from modelship.monitor.repository import (
    MonitoringRepository,
    ensure_monitoring_tables,
    resolve_monitoring_database_url,
)

logger = get_logger("modelship.monitor.alerts")


class AlertNotifier(Protocol):
    """Extensible notification sink interface (no automatic rollback actions)."""

    def notify(self, alert: AlertRecord, *, is_new: bool) -> None:
        """Emit a safe, redacted notification for a triggered/escalated alert."""


class NoOpAlertNotifier:
    """Default silent notifier."""

    def notify(self, alert: AlertRecord, *, is_new: bool) -> None:
        _ = (alert, is_new)


class LogAlertNotifier:
    """Structured logger notifier avoiding sensitive inputs or credentials."""

    def notify(self, alert: AlertRecord, *, is_new: bool) -> None:
        logger.warning(
            "monitoring_alert_active",
            extra={
                "alert_id": alert.alert_id,
                "deployment_id": alert.deployment_id,
                "rule_type": alert.rule_type,
                "severity": alert.severity,
                "metric_name": alert.metric_name,
                "metric_value": alert.metric_value,
                "is_new": is_new,
                "occurrence_count": alert.occurrence_count,
            },
        )


@dataclass(frozen=True, slots=True)
class _RuleEvaluation:
    dedupe_key: str
    rule_type: AlertRuleType
    triggered: bool
    resolve_when_clear: bool
    severity: AlertSeverity | None
    title: str
    explanation: str
    recommendation: str
    metric_name: str
    metric_value: float | None
    threshold_value: float | None
    context: dict[str, Any]
    observed_at: str | None = None


def _assess_upper_bound(
    *,
    dedupe_key: str,
    rule_type: AlertRuleType,
    metric_name: str,
    value: float | None,
    warning_threshold: float | None,
    critical_threshold: float | None,
    unit: str,
    title_prefix: str,
    recommendation: str,
    observed_at: str | None = None,
) -> _RuleEvaluation | None:
    if value is None or (warning_threshold is None and critical_threshold is None):
        return None
    base_ctx: dict[str, Any] = {
        "unit": unit,
        "warning_threshold": warning_threshold,
        "critical_threshold": critical_threshold,
    }
    if critical_threshold is not None and value >= critical_threshold:
        return _RuleEvaluation(
            dedupe_key=dedupe_key,
            rule_type=rule_type,
            triggered=True,
            resolve_when_clear=True,
            severity="CRITICAL",
            title=f"{title_prefix} (CRITICAL)",
            explanation=(
                f"{metric_name}={value:.4g}{unit} breached critical threshold "
                f"{critical_threshold:.4g}{unit}."
            ),
            recommendation=recommendation,
            metric_name=metric_name,
            metric_value=value,
            threshold_value=critical_threshold,
            context={**base_ctx, "level": "critical"},
            observed_at=observed_at,
        )
    if warning_threshold is not None and value >= warning_threshold:
        return _RuleEvaluation(
            dedupe_key=dedupe_key,
            rule_type=rule_type,
            triggered=True,
            resolve_when_clear=True,
            severity="WARNING",
            title=f"{title_prefix} (WARNING)",
            explanation=(
                f"{metric_name}={value:.4g}{unit} breached warning threshold "
                f"{warning_threshold:.4g}{unit}."
            ),
            recommendation=recommendation,
            metric_name=metric_name,
            metric_value=value,
            threshold_value=warning_threshold,
            context={**base_ctx, "level": "warning"},
            observed_at=observed_at,
        )
    return _RuleEvaluation(
        dedupe_key=dedupe_key,
        rule_type=rule_type,
        triggered=False,
        resolve_when_clear=True,
        severity=None,
        title=f"{title_prefix} recovered",
        explanation=f"{metric_name}={value:.4g}{unit} returned within healthy limits.",
        recommendation="No action required.",
        metric_name=metric_name,
        metric_value=value,
        threshold_value=warning_threshold,
        context=base_ctx,
        observed_at=observed_at,
    )


def _assess_lower_bound(
    *,
    dedupe_key: str,
    rule_type: AlertRuleType,
    metric_name: str,
    value: float | None,
    warning_floor: float | None,
    critical_floor: float | None,
    title_prefix: str,
    recommendation: str,
    observed_at: str | None = None,
) -> _RuleEvaluation | None:
    if value is None or (warning_floor is None and critical_floor is None):
        return None
    base_ctx: dict[str, Any] = {
        "warning_threshold": warning_floor,
        "critical_threshold": critical_floor,
    }
    if critical_floor is not None and value <= critical_floor:
        return _RuleEvaluation(
            dedupe_key=dedupe_key,
            rule_type=rule_type,
            triggered=True,
            resolve_when_clear=True,
            severity="CRITICAL",
            title=f"{title_prefix} (CRITICAL)",
            explanation=(
                f"{metric_name}={value:.4f} dropped at/below critical floor {critical_floor:.4f}."
            ),
            recommendation=recommendation,
            metric_name=metric_name,
            metric_value=value,
            threshold_value=critical_floor,
            context={**base_ctx, "level": "critical"},
            observed_at=observed_at,
        )
    if warning_floor is not None and value <= warning_floor:
        return _RuleEvaluation(
            dedupe_key=dedupe_key,
            rule_type=rule_type,
            triggered=True,
            resolve_when_clear=True,
            severity="WARNING",
            title=f"{title_prefix} (WARNING)",
            explanation=(
                f"{metric_name}={value:.4f} dropped at/below warning floor {warning_floor:.4f}."
            ),
            recommendation=recommendation,
            metric_name=metric_name,
            metric_value=value,
            threshold_value=warning_floor,
            context={**base_ctx, "level": "warning"},
            observed_at=observed_at,
        )
    return _RuleEvaluation(
        dedupe_key=dedupe_key,
        rule_type=rule_type,
        triggered=False,
        resolve_when_clear=True,
        severity=None,
        title=f"{title_prefix} recovered",
        explanation=f"{metric_name}={value:.4f} recovered above floor.",
        recommendation="No action required.",
        metric_name=metric_name,
        metric_value=value,
        threshold_value=warning_floor,
        context=base_ctx,
        observed_at=observed_at,
    )


def _assess_drift_rule(
    drift: DriftEvaluationResult,
    *,
    rule_type: AlertRuleType,
    dedupe_key: str,
    title_prefix: str,
) -> _RuleEvaluation:
    flagged = [
        f.feature_name
        for f in drift.feature_results
        if f.status in ("WARNING", "CRITICAL", "INVALID")
    ]  # noqa: E501
    ctx: dict[str, Any] = {
        "evaluation_id": drift.evaluation_id,
        "status": drift.status,
        "flagged_features": flagged[:20],
        "max_psi": drift.max_psi,
        "min_p_value": drift.min_p_value,
    }
    if drift.status in ("CRITICAL", "INVALID"):
        return _RuleEvaluation(
            dedupe_key=dedupe_key,
            rule_type=rule_type,
            triggered=True,
            resolve_when_clear=True,
            severity="CRITICAL",
            title=f"{title_prefix} ({drift.status})",
            explanation=drift.message,
            recommendation=(
                "Inspect input preprocessing, upstream data schema, or authorize candidate review/"
                "rollback via 'mship release rollback authorize' after operator validation."
            ),
            metric_name="max_psi",
            metric_value=drift.max_psi,
            threshold_value=None,
            context=ctx,
            observed_at=drift.evaluated_at,
        )
    if drift.status == "WARNING":
        return _RuleEvaluation(
            dedupe_key=dedupe_key,
            rule_type=rule_type,
            triggered=True,
            resolve_when_clear=True,
            severity="WARNING",
            title=f"{title_prefix} (WARNING)",
            explanation=drift.message,
            recommendation="Monitor incoming distribution trend and verify reference baseline alignment.",  # noqa: E501
            metric_name="max_psi",
            metric_value=drift.max_psi,
            threshold_value=None,
            context=ctx,
            observed_at=drift.evaluated_at,
        )
    if drift.status == "INSUFFICIENT_DATA":
        # Insufficient samples must NOT erroneously auto-resolve prior real drift alerts
        return _RuleEvaluation(
            dedupe_key=dedupe_key,
            rule_type=rule_type,
            triggered=False,
            resolve_when_clear=False,
            severity=None,
            title=f"{title_prefix} insufficient data",
            explanation=drift.message,
            recommendation="Collect additional samples before clearing drift status.",
            metric_name="max_psi",
            metric_value=drift.max_psi,
            threshold_value=None,
            context=ctx,
            observed_at=drift.evaluated_at,
        )
    return _RuleEvaluation(
        dedupe_key=dedupe_key,
        rule_type=rule_type,
        triggered=False,
        resolve_when_clear=True,
        severity=None,
        title=f"{title_prefix} normal",
        explanation=drift.message,
        recommendation="No action required.",
        metric_name="max_psi",
        metric_value=drift.max_psi,
        threshold_value=None,
        context=ctx,
        observed_at=drift.evaluated_at,
    )


def _build_rule_evaluations(
    *,
    metrics: DeploymentMetricsSummary | None,
    input_drift: DriftEvaluationResult | None,
    prediction_drift: DriftEvaluationResult | None,
    performance: PerformanceEvaluationResult | None,
    thresholds: AlertThresholdConfig,
) -> list[_RuleEvaluation]:
    rules: list[_RuleEvaluation] = []
    if metrics is not None:
        # 1. Availability
        if not metrics.deployment_available:
            rules.append(
                _RuleEvaluation(
                    dedupe_key="DEPLOYMENT_UNAVAILABLE:readiness",
                    rule_type="DEPLOYMENT_UNAVAILABLE",
                    triggered=True,
                    resolve_when_clear=True,
                    severity="CRITICAL",
                    title="Deployment unavailable (CRITICAL)",
                    explanation=(
                        f"Deployment '{metrics.deployment_id}' reported deployment_available=False."
                    ),
                    recommendation=(
                        "Inspect serving container /health/ready, package signature verification, "
                        "and database readiness."
                    ),
                    metric_name="deployment_available",
                    metric_value=0.0,
                    threshold_value=1.0,
                    context={"environment": metrics.environment},
                    observed_at=metrics.captured_at,
                )
            )
        else:
            rules.append(
                _RuleEvaluation(
                    dedupe_key="DEPLOYMENT_UNAVAILABLE:readiness",
                    rule_type="DEPLOYMENT_UNAVAILABLE",
                    triggered=False,
                    resolve_when_clear=True,
                    severity=None,
                    title="Deployment available",
                    explanation=f"Deployment '{metrics.deployment_id}' is ready.",
                    recommendation="No action required.",
                    metric_name="deployment_available",
                    metric_value=1.0,
                    threshold_value=1.0,
                    context={},
                    observed_at=metrics.captured_at,
                )
            )

        # 2. Latency p95 & p99
        for metric_name, val, w_th, c_th, label in (
            (
                "latency_p95_ms",
                metrics.latency.p95_ms,
                thresholds.latency_p95_warning_ms,
                thresholds.latency_p95_critical_ms,
                "High p95 inference latency",
            ),
            (
                "latency_p99_ms",
                metrics.latency.p99_ms,
                thresholds.latency_p99_warning_ms,
                thresholds.latency_p99_critical_ms,
                "High p99 inference latency",
            ),
        ):
            ev = _assess_upper_bound(
                dedupe_key=f"HIGH_LATENCY:{metric_name}",
                rule_type="HIGH_LATENCY",
                metric_name=metric_name,
                value=val,
                warning_threshold=w_th,
                critical_threshold=c_th,
                unit="ms",
                title_prefix=label,
                recommendation=(
                    "Check CPU thread contention, ONNX Runtime batch sizes, or host resource pressure."  # noqa: E501
                ),
                observed_at=metrics.captured_at,
            )
            if ev is not None:
                rules.append(ev)

        # 3. Error rate (guarded by min_error_rate_samples)
        if metrics.total_requests >= thresholds.min_error_rate_samples:
            ev_err = _assess_upper_bound(
                dedupe_key="HIGH_ERROR_RATE:prediction_errors",
                rule_type="HIGH_ERROR_RATE",
                metric_name="error_rate",
                value=metrics.error_rate,
                warning_threshold=thresholds.error_rate_warning,
                critical_threshold=thresholds.error_rate_critical,
                unit="",
                title_prefix="Elevated prediction error rate",
                recommendation=(
                    "Inspect recent error_category entries in predictions table and client payload schemas."  # noqa: E501
                ),
                observed_at=metrics.captured_at,
            )
            if ev_err is not None:
                rules.append(ev_err)

        # 4. Persistence failures (only when source can observe prediction write failures)
        if metrics.persistence_failures_observable:
            ev_pers = _assess_upper_bound(
                dedupe_key="PERSISTENCE_FAILURE:prediction_db",
                rule_type="PERSISTENCE_FAILURE",
                metric_name="persistence_failures",
                value=float(metrics.persistence_failures),
                warning_threshold=(
                    float(thresholds.persistence_failure_warning_count)
                    if thresholds.persistence_failure_warning_count is not None
                    else None
                ),
                critical_threshold=(
                    float(thresholds.persistence_failure_critical_count)
                    if thresholds.persistence_failure_critical_count is not None
                    else None
                ),
                unit=" failures",
                title_prefix="Prediction DB persistence failures",
                recommendation=(
                    "Check PostgreSQL connectivity/timeouts and consider switching to fail_closed if strict audit persistence is required."  # noqa: E501
                ),
                observed_at=metrics.captured_at,
            )
            if ev_pers is not None:
                rules.append(ev_pers)

    # 5. Input drift
    if input_drift is not None:
        rules.append(
            _assess_drift_rule(
                input_drift,
                rule_type="INPUT_DRIFT",
                dedupe_key="INPUT_DRIFT:default",
                title_prefix="Input data drift detected",
            )
        )

    # 6. Prediction drift
    if prediction_drift is not None:
        rules.append(
            _assess_drift_rule(
                prediction_drift,
                rule_type="PREDICTION_DRIFT",
                dedupe_key="PREDICTION_DRIFT:default",
                title_prefix="Prediction distribution drift detected",
            )
        )

    # 7. Delayed ground-truth performance degradation
    if performance is not None and performance.status == "OK":
        m = performance.metrics
        if "accuracy" in m and isinstance(m["accuracy"], (int, float)):
            ev_acc = _assess_lower_bound(
                dedupe_key="PERFORMANCE_DEGRADATION:accuracy",
                rule_type="PERFORMANCE_DEGRADATION",
                metric_name="accuracy",
                value=float(m["accuracy"]),
                warning_floor=thresholds.min_classification_accuracy_warning,
                critical_floor=thresholds.min_classification_accuracy_critical,
                title_prefix="Model classification accuracy degradation",
                recommendation=(
                    "Review recent labeled failures, check input drift, and evaluate rollback authorization if degradation persists."  # noqa: E501
                ),
                observed_at=performance.evaluated_at,
            )
            if ev_acc is not None:
                rules.append(ev_acc)
        if "macro_f1" in m and isinstance(m["macro_f1"], (int, float)):
            ev_f1 = _assess_lower_bound(
                dedupe_key="PERFORMANCE_DEGRADATION:macro_f1",
                rule_type="PERFORMANCE_DEGRADATION",
                metric_name="macro_f1",
                value=float(m["macro_f1"]),
                warning_floor=thresholds.min_classification_f1_warning,
                critical_floor=thresholds.min_classification_f1_critical,
                title_prefix="Model macro-F1 degradation",
                recommendation="Investigate per-class F1 drops and prepare retrained candidate.",
                observed_at=performance.evaluated_at,
            )
            if ev_f1 is not None:
                rules.append(ev_f1)
        if "mae" in m and isinstance(m["mae"], (int, float)):
            ev_mae = _assess_upper_bound(
                dedupe_key="PERFORMANCE_DEGRADATION:mae",
                rule_type="PERFORMANCE_DEGRADATION",
                metric_name="mae",
                value=float(m["mae"]),
                warning_threshold=thresholds.max_regression_mae_warning,
                critical_threshold=thresholds.max_regression_mae_critical,
                unit="",
                title_prefix="Model regression MAE degradation",
                recommendation="Investigate target shift and evaluate rollback candidate.",
                observed_at=performance.evaluated_at,
            )
            if ev_mae is not None:
                rules.append(ev_mae)
        if "rmse" in m and isinstance(m["rmse"], (int, float)):
            ev_rmse = _assess_upper_bound(
                dedupe_key="PERFORMANCE_DEGRADATION:rmse",
                rule_type="PERFORMANCE_DEGRADATION",
                metric_name="rmse",
                value=float(m["rmse"]),
                warning_threshold=thresholds.max_regression_rmse_warning,
                critical_threshold=thresholds.max_regression_rmse_critical,
                unit="",
                title_prefix="Model regression RMSE degradation",
                recommendation="Inspect outlier residuals and consider rollback authorization.",
                observed_at=performance.evaluated_at,
            )
            if ev_rmse is not None:
                rules.append(ev_rmse)

    return rules


def evaluate_alert_rules_stateless(
    *,
    deployment_id: str,
    release_id: str,
    environment: str,
    metrics: DeploymentMetricsSummary | None = None,
    input_drift: DriftEvaluationResult | None = None,
    prediction_drift: DriftEvaluationResult | None = None,
    performance: PerformanceEvaluationResult | None = None,
    thresholds: AlertThresholdConfig | None = None,
) -> list[AlertRecord]:
    """Evaluate alert thresholds in-memory without database persistence."""
    cfg = thresholds or AlertThresholdConfig()
    now_iso = datetime.now(tz=UTC).isoformat()
    rules = _build_rule_evaluations(
        metrics=metrics,
        input_drift=input_drift,
        prediction_drift=prediction_drift,
        performance=performance,
        thresholds=cfg,
    )
    alerts: list[AlertRecord] = []
    for r in rules:
        if not r.triggered or r.severity is None:
            continue
        alerts.append(
            AlertRecord(
                alert_id=f"alt_{uuid.uuid4().hex[:14]}",
                dedupe_key=r.dedupe_key,
                deployment_id=deployment_id,
                environment=environment,
                release_id=release_id,
                rule_type=r.rule_type,
                severity=r.severity,
                status="OPEN",
                title=r.title,
                explanation=r.explanation,
                recommendation=r.recommendation,
                metric_name=r.metric_name,
                metric_value=r.metric_value,
                threshold_value=r.threshold_value,
                context=r.context,
                triggered_at=now_iso,
                last_seen_at=now_iso,
                occurrence_count=1,
            )
        )
    return alerts


def _validate_alert_inputs_deployment(
    *,
    expected_deployment_id: str,
    expected_release_id: str,
    metrics: DeploymentMetricsSummary | None,
    input_drift: DriftEvaluationResult | None,
    prediction_drift: DriftEvaluationResult | None,
    performance: PerformanceEvaluationResult | None,
) -> None:
    for label, obj in (
        ("metrics", metrics),
        ("input_drift", input_drift),
        ("prediction_drift", prediction_drift),
        ("performance", performance),
    ):
        if obj is None:
            continue
        if obj.deployment_id != expected_deployment_id:
            raise MonitoringError(
                f"Monitoring {label} belongs to deployment '{obj.deployment_id}', "
                f"expected '{expected_deployment_id}'.",
                details={
                    "source": label,
                    "expected_deployment_id": expected_deployment_id,
                    "received_deployment_id": obj.deployment_id,
                },
            )
        if obj.release_id not in ("", "unknown") and obj.release_id != expected_release_id:
            raise MonitoringError(
                f"Monitoring {label} belongs to release '{obj.release_id}', "
                f"expected '{expected_release_id}'.",
                details={
                    "source": label,
                    "expected_release_id": expected_release_id,
                    "received_release_id": obj.release_id,
                },
            )


def _policy_mismatches_open_alert(open_alert: AlertRecord, rule: _RuleEvaluation) -> bool:
    ctx = open_alert.context or {}
    rule_ctx = rule.context or {}
    if "warning_threshold" not in ctx and "critical_threshold" not in ctx:
        return False
    return ctx.get("warning_threshold") != rule_ctx.get("warning_threshold") or ctx.get(
        "critical_threshold"
    ) != rule_ctx.get("critical_threshold")


def evaluate_and_persist_alerts(
    deployment_id: str,
    *,
    database_url: str | None = None,
    metrics: DeploymentMetricsSummary | None = None,
    input_drift: DriftEvaluationResult | None = None,
    prediction_drift: DriftEvaluationResult | None = None,
    performance: PerformanceEvaluationResult | None = None,
    thresholds: AlertThresholdConfig | None = None,
    notifier: AlertNotifier | None = None,
    auto_resolve: bool = True,
    respect_recorded_thresholds: bool = False,
) -> tuple[list[AlertRecord], list[AlertRecord]]:
    """Evaluate alerts, deduplicate open records in DB, and return ``(open_alerts, newly_resolved)``."""  # noqa: E501
    cfg = thresholds or AlertThresholdConfig()
    db_url = resolve_monitoring_database_url(database_url)
    ensure_monitoring_tables(db_url)

    mon_repo = MonitoringRepository(db_url)
    try:
        dep = mon_repo.get_deployment(deployment_id)
        if dep is None:
            raise MonitoringError(
                f"Deployment not found: '{deployment_id}'.",
                details={"deployment_id": deployment_id},
            )

        _validate_alert_inputs_deployment(
            expected_deployment_id=dep.deployment_id,
            expected_release_id=dep.release_id,
            metrics=metrics,
            input_drift=input_drift,
            prediction_drift=prediction_drift,
            performance=performance,
        )

        rules = _build_rule_evaluations(
            metrics=metrics,
            input_drift=input_drift,
            prediction_drift=prediction_drift,
            performance=performance,
            thresholds=cfg,
        )
        open_by_key = {
            a.dedupe_key: a
            for a in mon_repo.list_alerts(deployment_id=dep.deployment_id, status="OPEN", limit=500)
        }
        sink = notifier or NoOpAlertNotifier()
        newly_resolved: list[AlertRecord] = []
        pending_notifications: list[tuple[AlertRecord, bool]] = []

        for r in rules:
            if r.triggered and r.severity is not None:
                alert, is_new = mon_repo.upsert_alert(
                    dedupe_key=r.dedupe_key,
                    deployment_id=dep.deployment_id,
                    environment=dep.environment,
                    release_id=dep.release_id,
                    rule_type=r.rule_type,
                    severity=r.severity,
                    title=r.title,
                    explanation=r.explanation,
                    recommendation=r.recommendation,
                    metric_name=r.metric_name,
                    metric_value=r.metric_value,
                    threshold_value=r.threshold_value,
                    context=r.context,
                    observed_at=r.observed_at,
                )
                pending_notifications.append((alert, is_new))
            elif auto_resolve and r.resolve_when_clear:
                existing_open = open_by_key.get(r.dedupe_key)
                if (
                    respect_recorded_thresholds
                    and existing_open is not None
                    and _policy_mismatches_open_alert(existing_open, r)
                ):
                    continue
                resolved = mon_repo.resolve_open_alert_by_key(
                    deployment_id=dep.deployment_id,
                    dedupe_key=r.dedupe_key,
                    note=r.explanation,
                    observed_at=r.observed_at,
                )
                if resolved is not None:
                    newly_resolved.append(resolved)

        open_alerts = mon_repo.list_alerts(deployment_id=dep.deployment_id, status="OPEN")
    finally:
        mon_repo.close()

    notify_failures: list[str] = []
    for alert, is_new in pending_notifications:
        try:
            sink.notify(alert, is_new=is_new)
        except Exception as exc:
            logger.error(
                "alert_notification_delivery_failed",
                extra={"alert_id": alert.alert_id, "error_type": type(exc).__name__},
            )
            notify_failures.append(f"{alert.alert_id}:{type(exc).__name__}")

    if notify_failures:
        raise MonitoringError(
            "Alert rules were evaluated and persisted, but notification delivery failed.",
            details={"failed_notifications": notify_failures},
        )
    return open_alerts, newly_resolved


def list_monitoring_alerts(
    *,
    deployment_id: str | None = None,
    status: AlertStatus | None = None,
    limit: int = 100,
    database_url: str | None = None,
) -> list[AlertRecord]:
    """List persisted alert records filtered by deployment and/or status."""
    db_url = resolve_monitoring_database_url(database_url)
    ensure_monitoring_tables(db_url)
    repo = MonitoringRepository(db_url)
    try:
        return repo.list_alerts(deployment_id=deployment_id, status=status, limit=limit)
    finally:
        repo.close()


def resolve_monitoring_alert(
    alert_id: str,
    *,
    note: str = "Resolved by operator.",
    database_url: str | None = None,
) -> AlertRecord:
    """Manually mark an OPEN alert as RESOLVED with an audit note."""
    db_url = resolve_monitoring_database_url(database_url)
    ensure_monitoring_tables(db_url)
    repo = MonitoringRepository(db_url)
    try:
        return repo.resolve_alert(alert_id, note=note)
    finally:
        repo.close()
