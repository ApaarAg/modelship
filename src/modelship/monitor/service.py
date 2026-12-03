"""High-level monitoring orchestration, live endpoint polling, DB telemetry, and reports."""

import json
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

from modelship.exceptions import MonitoringError
from modelship.monitor.alerts import evaluate_alert_rules_stateless, evaluate_and_persist_alerts
from modelship.monitor.drift import evaluate_input_drift, evaluate_prediction_drift
from modelship.monitor.evaluation import evaluate_deployment_performance
from modelship.monitor.models import (
    AlertRecord,
    AlertThresholdConfig,
    DeploymentMetricsSummary,
    DriftEvaluationResult,
    DriftThresholdConfig,
    HealthState,
    InputBatchSummary,
    LatencyPercentiles,
    MonitoringReport,
    MonitoringSnapshotRecord,
    PerformanceEvaluationResult,
    PredictionBatchSummary,
    ReferenceProfile,
)
from modelship.monitor.repository import (
    MonitoringRepository,
    ensure_monitoring_tables,
    resolve_monitoring_database_url,
)


def _build_auth_headers(auth_token: str | None) -> dict[str, str]:
    headers: dict[str, str] = {"Accept": "application/json, text/plain"}
    if auth_token is not None and auth_token.strip():
        headers["Authorization"] = f"Bearer {auth_token.strip()}"
    return headers


class _SameOriginRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Block cross-origin redirects or HTTPS downgrades when sending monitoring auth tokens."""

    def __init__(self, *, orig_scheme: str, orig_netloc: str) -> None:
        self._orig_scheme = orig_scheme.lower()
        self._orig_netloc = orig_netloc.lower()

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        parsed = urllib.parse.urlparse(newurl)
        target_scheme = parsed.scheme.lower()
        target_netloc = parsed.netloc.lower()
        if (target_scheme, target_netloc) != (self._orig_scheme, self._orig_netloc):
            raise urllib.error.HTTPError(
                newurl,
                code,
                "Blocked cross-origin redirect or scheme change for authenticated monitoring request.",  # noqa: E501
                headers,
                fp,
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _urlopen_monitoring(
    url: str,
    *,
    auth_token: str | None,
    timeout_seconds: float,
):
    headers = _build_auth_headers(auth_token)
    req = urllib.request.Request(url, headers=headers, method="GET")
    if "Authorization" in headers:
        parsed = urllib.parse.urlparse(url)
        opener = urllib.request.build_opener(
            _SameOriginRedirectHandler(orig_scheme=parsed.scheme, orig_netloc=parsed.netloc)
        )
        return opener.open(req, timeout=timeout_seconds)
    return urllib.request.urlopen(req, timeout=timeout_seconds)


def fetch_live_prometheus_metrics(
    base_url: str,
    *,
    auth_token: str | None = None,
    timeout_seconds: float = 5.0,
) -> str:
    """Fetch raw Prometheus text exposition from a running ModelShip serving instance."""
    target = f"{base_url.rstrip('/')}/metrics"
    try:
        with _urlopen_monitoring(
            target, auth_token=auth_token, timeout_seconds=timeout_seconds
        ) as resp:
            return resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        raise MonitoringError(
            f"Serving metrics endpoint returned HTTP {exc.code}.",
            details={"status_code": exc.code},
        ) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise MonitoringError(f"Failed reaching serving metrics endpoint: {exc}") from exc


def fetch_live_monitoring_status(
    base_url: str,
    *,
    auth_token: str | None = None,
    timeout_seconds: float = 5.0,
) -> dict[str, Any]:
    """Fetch bounded JSON monitoring status & summaries from a running serving API."""
    target = f"{base_url.rstrip('/')}/v1/monitoring/status"
    try:
        with _urlopen_monitoring(
            target, auth_token=auth_token, timeout_seconds=timeout_seconds
        ) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        if not isinstance(payload, dict) or not isinstance(payload.get("metrics"), dict):
            raise MonitoringError(
                "Malformed JSON response from /v1/monitoring/status: missing 'metrics' object."
            )
        return payload
    except urllib.error.HTTPError as exc:
        raise MonitoringError(
            f"Serving monitoring status endpoint returned HTTP {exc.code}.",
            details={"status_code": exc.code},
        ) from exc
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        raise MonitoringError(f"Failed fetching serving monitoring status: {exc}") from exc


def fetch_live_readiness(
    base_url: str,
    *,
    timeout_seconds: float = 5.0,
) -> dict[str, Any]:
    """Probe ``/health/ready`` without raising on HTTP 503."""
    target = f"{base_url.rstrip('/')}/health/ready"
    req = urllib.request.Request(target, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
            parsed = json.loads(resp.read().decode("utf-8"))
            if isinstance(parsed, dict):
                return parsed
            return {"ready": False, "status": "not_ready", "detail": "Malformed readiness body"}
    except urllib.error.HTTPError as exc:
        try:
            parsed = json.loads(exc.read().decode("utf-8"))
            if isinstance(parsed, dict):
                return parsed
        except (ValueError, TypeError, OSError):
            pass
        return {"ready": False, "status": "not_ready", "detail": f"HTTP {exc.code}"}
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        return {"ready": False, "status": "unreachable", "detail": str(exc)}


def compute_db_metrics_summary(
    deployment_id: str,
    *,
    database_url: str | None = None,
    limit: int = 5000,
) -> DeploymentMetricsSummary:
    """Compute bounded ``DeploymentMetricsSummary`` from durable DB deployment & predictions."""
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
        preds = mon_repo.list_predictions(deployment_id, limit=limit)
    finally:
        mon_repo.close()

    total_req = len(preds)
    succ = sum(1 for p in preds if p.status == "SUCCESS")
    fail = total_req - succ
    total_items = sum(p.batch_size for p in preds)
    latencies = np.asarray([p.latency_ms for p in preds], dtype=np.float64)

    if latencies.size > 0:
        lat = LatencyPercentiles(
            sample_count=int(latencies.size),
            p50_ms=round(float(np.percentile(latencies, 50.0)), 4),
            p95_ms=round(float(np.percentile(latencies, 95.0)), 4),
            p99_ms=round(float(np.percentile(latencies, 99.0)), 4),
            mean_ms=round(float(np.mean(latencies)), 4),
            min_ms=round(float(np.min(latencies)), 4),
            max_ms=round(float(np.max(latencies)), 4),
        )
    else:
        lat = LatencyPercentiles(sample_count=0)

    rps = 0.0
    if total_req >= 2:
        t_min = min(datetime.fromisoformat(p.requested_at) for p in preds)
        t_max = max(datetime.fromisoformat(p.requested_at) for p in preds)
        span_sec = max((t_max - t_min).total_seconds(), 1.0)
        rps = round(total_req / span_sec, 4)

    task_name = str(dep.deployment_metadata.get("task", "unknown"))
    model_ver = (
        preds[0].model_version
        if preds
        else str(dep.deployment_metadata.get("release_version", "unknown"))
    )

    return DeploymentMetricsSummary(
        deployment_id=dep.deployment_id,
        release_id=dep.release_id,
        environment=dep.environment,
        model_version=model_ver,
        task=task_name,
        total_requests=total_req,
        successful_predictions=succ,
        failed_predictions=fail,
        total_items=total_items,
        persistence_failures=0,
        persistence_failures_observable=False,
        error_rate=round(fail / total_req, 6) if total_req > 0 else 0.0,
        throughput_rps=rps,
        latency=lat,
        deployment_available=(dep.status == "ACTIVE"),
        captured_at=datetime.now(tz=UTC).isoformat(),
    )


def load_reference_profile(path: Path | str) -> ReferenceProfile:
    """Load and validate a persisted ``ReferenceProfile`` JSON file."""
    p = Path(path)
    if not p.is_file():
        raise MonitoringError(
            f"Reference profile file not found: {p}",
            details={"path": str(p)},
        )
    try:
        return ReferenceProfile.model_validate_json(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise MonitoringError(f"Invalid ReferenceProfile JSON '{p}': {exc}") from exc


def save_reference_profile(profile: ReferenceProfile, path: Path | str) -> Path:
    """Atomically persist a ``ReferenceProfile`` JSON artifact."""
    from modelship.receipts.store import atomic_write_text

    dest = Path(path)
    atomic_write_text(
        dest,
        json.dumps(profile.model_dump(mode="python"), indent=2, sort_keys=True),
    )
    return dest


def _derive_overall_health(
    *,
    metrics: DeploymentMetricsSummary | None,
    input_drift: DriftEvaluationResult | None,
    prediction_drift: DriftEvaluationResult | None,
    open_alerts: list[AlertRecord],
) -> tuple[HealthState, list[str]]:
    recs: list[str] = []
    if any(a.severity == "CRITICAL" for a in open_alerts):
        health: HealthState = "CRITICAL"
    elif (
        (metrics is not None and not metrics.deployment_available)
        or (input_drift is not None and input_drift.status in ("CRITICAL", "INVALID"))
        or (prediction_drift is not None and prediction_drift.status in ("CRITICAL", "INVALID"))
    ):
        health = "CRITICAL"
    elif (
        open_alerts
        or (input_drift is not None and input_drift.status == "WARNING")
        or (prediction_drift is not None and prediction_drift.status == "WARNING")
    ):
        health = "WARNING"
    elif metrics is not None:
        health = "HEALTHY"
    else:
        health = "UNKNOWN"

    for alert in open_alerts:
        if alert.recommendation not in recs:
            recs.append(alert.recommendation)
    if not recs and health == "HEALTHY":
        recs.append("Deployment operating within configured monitoring thresholds.")
    return health, recs


def create_monitoring_report(
    *,
    deployment_id: str | None = None,
    service_url: str | None = None,
    monitoring_auth_token: str | None = None,
    database_url: str | None = None,
    reference_profile: ReferenceProfile | Path | str | None = None,
    drift_thresholds: DriftThresholdConfig | None = None,
    alert_thresholds: AlertThresholdConfig | None = None,
    evaluate_performance: bool = False,
    min_eval_samples: int = 10,
    persist: bool = True,
) -> MonitoringReport:
    """Assemble metrics, drift, optional delayed performance, and alerts into a report."""
    live_metrics: DeploymentMetricsSummary | None = None
    in_sum: InputBatchSummary | None = None
    pred_sum: PredictionBatchSummary | None = None

    if service_url is not None:
        payload = fetch_live_monitoring_status(service_url, auth_token=monitoring_auth_token)
        live_metrics = DeploymentMetricsSummary.model_validate(payload["metrics"])
        if deployment_id is not None and live_metrics.deployment_id != deployment_id:
            raise MonitoringError(
                f"Live endpoint serves deployment '{live_metrics.deployment_id}', "
                f"expected '{deployment_id}'.",
                details={
                    "live_deployment_id": live_metrics.deployment_id,
                    "requested_deployment_id": deployment_id,
                },
            )
        if payload.get("input_summary") is not None:
            in_sum = InputBatchSummary.model_validate(payload["input_summary"])
        if payload.get("prediction_summary") is not None:
            pred_sum = PredictionBatchSummary.model_validate(payload["prediction_summary"])

    resolved_dep_id = deployment_id or (live_metrics.deployment_id if live_metrics else None)
    if not resolved_dep_id:
        raise MonitoringError("Provide deployment_id or service_url to create a monitoring report.")

    db_url: str | None = None
    has_db = False
    if database_url is not None or service_url is None or evaluate_performance:
        db_url = resolve_monitoring_database_url(database_url)
        ensure_monitoring_tables(db_url)
        has_db = True

    historical_summary_at: str | None = None
    if live_metrics is None and has_db:
        live_metrics = compute_db_metrics_summary(resolved_dep_id, database_url=db_url)
        # Recover most recent persisted summaries if any snapshot exists
        mon_repo = MonitoringRepository(db_url)  # type: ignore[arg-type]
        try:
            snaps = mon_repo.list_snapshots(resolved_dep_id, limit=1)
            if snaps:
                in_sum = snaps[0].input_summary
                pred_sum = snaps[0].prediction_summary
                if in_sum is not None or pred_sum is not None:
                    historical_summary_at = snaps[0].captured_at
        finally:
            mon_repo.close()

    assert live_metrics is not None
    ref_obj: ReferenceProfile | None = None
    if isinstance(reference_profile, ReferenceProfile):
        ref_obj = reference_profile
    elif reference_profile is not None:
        ref_obj = load_reference_profile(reference_profile)

    in_drift: DriftEvaluationResult | None = None
    pred_drift: DriftEvaluationResult | None = None
    if ref_obj is not None:
        if ref_obj.input_summary is not None and in_sum is not None:
            in_drift = evaluate_input_drift(
                ref_obj,
                in_sum,
                deployment_id=resolved_dep_id,
                release_id=live_metrics.release_id,
                thresholds=drift_thresholds,
            )
            if historical_summary_at is not None:
                in_drift = in_drift.model_copy(
                    update={
                        "evaluated_at": historical_summary_at,
                        "message": f"[Historical snapshot @ {historical_summary_at}] {in_drift.message}",  # noqa: E501
                    }
                )
        if ref_obj.prediction_summary is not None and pred_sum is not None:
            pred_drift = evaluate_prediction_drift(
                ref_obj,
                pred_sum,
                deployment_id=resolved_dep_id,
                release_id=live_metrics.release_id,
                thresholds=drift_thresholds,
            )
            if historical_summary_at is not None:
                pred_drift = pred_drift.model_copy(
                    update={
                        "evaluated_at": historical_summary_at,
                        "message": f"[Historical snapshot @ {historical_summary_at}] {pred_drift.message}",  # noqa: E501
                    }
                )

    perf_res: PerformanceEvaluationResult | None = None
    if evaluate_performance and has_db:
        perf_res = evaluate_deployment_performance(
            resolved_dep_id,
            database_url=db_url,
            min_samples=min_eval_samples,
            persist=persist,
        )

    open_alerts: list[AlertRecord] = []
    resolved_alerts: list[AlertRecord] = []
    if has_db and persist:
        mon_repo = MonitoringRepository(db_url)  # type: ignore[arg-type]
        try:
            snap = MonitoringSnapshotRecord(
                snapshot_id=f"snap_{uuid.uuid4().hex[:14]}",
                deployment_id=resolved_dep_id,
                release_id=live_metrics.release_id,
                environment=live_metrics.environment,
                captured_at=datetime.now(tz=UTC).isoformat(),
                metrics=live_metrics,
                input_summary=in_sum if historical_summary_at is None else None,
                prediction_summary=pred_sum if historical_summary_at is None else None,
            )
            mon_repo.record_snapshot(snap)
            if in_drift is not None and historical_summary_at is None:
                mon_repo.record_drift_evaluation(in_drift)
            if pred_drift is not None and historical_summary_at is None:
                mon_repo.record_drift_evaluation(pred_drift)
        finally:
            mon_repo.close()

        open_alerts, _ = evaluate_and_persist_alerts(
            resolved_dep_id,
            database_url=db_url,
            metrics=live_metrics,
            input_drift=in_drift,
            prediction_drift=pred_drift,
            performance=perf_res,
            thresholds=alert_thresholds,
        )
        mon_repo2 = MonitoringRepository(db_url)  # type: ignore[arg-type]
        try:
            resolved_alerts = mon_repo2.list_alerts(
                deployment_id=resolved_dep_id, status="RESOLVED", limit=20
            )
        finally:
            mon_repo2.close()
    elif has_db:
        mon_repo = MonitoringRepository(db_url)  # type: ignore[arg-type]
        try:
            stored_open = mon_repo.list_alerts(deployment_id=resolved_dep_id, status="OPEN")
            resolved_alerts = mon_repo.list_alerts(
                deployment_id=resolved_dep_id, status="RESOLVED", limit=20
            )
        finally:
            mon_repo.close()
        stateless_open = evaluate_alert_rules_stateless(
            deployment_id=resolved_dep_id,
            release_id=live_metrics.release_id,
            environment=live_metrics.environment,
            metrics=live_metrics,
            input_drift=in_drift,
            prediction_drift=pred_drift,
            performance=perf_res,
            thresholds=alert_thresholds,
        )
        merged_by_key: dict[str, AlertRecord] = {a.dedupe_key: a for a in stored_open}
        for sa in stateless_open:
            merged_by_key[sa.dedupe_key] = sa
        open_alerts = list(merged_by_key.values())
    else:
        open_alerts = evaluate_alert_rules_stateless(
            deployment_id=resolved_dep_id,
            release_id=live_metrics.release_id,
            environment=live_metrics.environment,
            metrics=live_metrics,
            input_drift=in_drift,
            prediction_drift=pred_drift,
            performance=perf_res,
            thresholds=alert_thresholds,
        )

    health, recs = _derive_overall_health(
        metrics=live_metrics,
        input_drift=in_drift,
        prediction_drift=pred_drift,
        open_alerts=open_alerts,
    )
    return MonitoringReport(
        report_id=f"rep_{uuid.uuid4().hex[:14]}",
        generated_at=datetime.now(tz=UTC).isoformat(),
        deployment_id=resolved_dep_id,
        release_id=live_metrics.release_id,
        environment=live_metrics.environment,
        overall_health=health,
        metrics=live_metrics,
        input_drift=in_drift,
        prediction_drift=pred_drift,
        performance=perf_res,
        open_alerts=open_alerts,
        resolved_alerts=resolved_alerts,
        recommendations=recs,
    )
