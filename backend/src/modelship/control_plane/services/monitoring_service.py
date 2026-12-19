"""Monitoring, drift evaluation, delayed ground-truth labeling, and alerting service."""

from typing import Any

from modelship.control_plane.pagination import (
    PaginatedResponse,
    PaginationParams,
    paginate_sequence,
)
from modelship.control_plane.services.artifact_store import validate_safe_id
from modelship.control_plane.services.audit_service import AuditService
from modelship.control_plane.services.deployment_service import _sanitize_deployment_dict
from modelship.exceptions import MonitoringError, ResourceNotFoundError
from modelship.monitor.alerts import (
    evaluate_and_persist_alerts,
    list_monitoring_alerts,
    resolve_monitoring_alert,
)
from modelship.monitor.drift import evaluate_input_drift, evaluate_prediction_drift
from modelship.monitor.evaluation import (
    evaluate_deployment_performance,
    ingest_ground_truth_labels,
)
from modelship.monitor.models import AlertThresholdConfig, DriftThresholdConfig
from modelship.monitor.repository import MonitoringRepository
from modelship.monitor.service import _derive_overall_health, compute_db_metrics_summary


class MonitoringService:
    """Orchestrates telemetry queries, drift/performance checks, labels, and alerts."""

    def __init__(
        self,
        *,
        database_url: str,
        audit_service: AuditService,
    ) -> None:
        self._db_url = database_url
        self._repo = MonitoringRepository(database_url)
        self._audit = audit_service

    def close(self) -> None:
        """Dispose the underlying SQLAlchemy engine/connection pool cleanly."""
        self._repo.close()

    def get_status(
        self,
        *,
        deployment_id: str | None = None,
        environment: str = "staging",
    ) -> dict[str, Any]:
        from modelship.deploy.repository import DeploymentRepository

        dep_repo = DeploymentRepository(self._repo.session_factory)
        target_dep = None
        if deployment_id is not None:
            safe_id = validate_safe_id(deployment_id, label="deployment_id")
            target_dep = dep_repo.get_deployment(safe_id)
            if target_dep is None:
                raise ResourceNotFoundError(
                    f"Deployment '{safe_id}' was not found.",
                    details={"deployment_id": safe_id},
                )
        else:
            target_dep = dep_repo.get_active_deployment(environment)

        if target_dep is None:
            return {
                "environment": environment,
                "overall_health": "UNKNOWN",
                "active_deployment": None,
                "metrics_summary": None,
                "latest_input_drift": None,
                "latest_prediction_drift": None,
                "latest_performance": None,
                "open_alert_count": 0,
                "open_alerts": [],
            }

        metrics_summary = compute_db_metrics_summary(
            target_dep.deployment_id,
            database_url=self._db_url,
        )
        in_drifts = self._repo.list_drift_evaluations(
            target_dep.deployment_id,
            scope="INPUT",
            limit=1,
        )
        pred_drifts = self._repo.list_drift_evaluations(
            target_dep.deployment_id,
            scope="PREDICTION",
            limit=1,
        )
        perfs = self._repo.list_performance_evaluations(target_dep.deployment_id, limit=1)
        open_alerts = self._repo.list_alerts(
            deployment_id=target_dep.deployment_id,
            status="OPEN",
            limit=50,
        )
        health, _recommendations = _derive_overall_health(
            metrics=metrics_summary,
            input_drift=in_drifts[0] if in_drifts else None,
            prediction_drift=pred_drifts[0] if pred_drifts else None,
            open_alerts=open_alerts,
        )
        return {
            "environment": target_dep.environment,
            "overall_health": health,
            "active_deployment": _sanitize_deployment_dict(target_dep),
            "metrics_summary": metrics_summary.model_dump(mode="json") if metrics_summary else None,
            "latest_input_drift": in_drifts[0].model_dump(mode="json") if in_drifts else None,
            "latest_prediction_drift": (
                pred_drifts[0].model_dump(mode="json") if pred_drifts else None
            ),
            "latest_performance": perfs[0].model_dump(mode="json") if perfs else None,
            "open_alert_count": len(open_alerts),
            "open_alerts": [a.model_dump(mode="json") for a in open_alerts],
        }

    def list_snapshots(
        self,
        *,
        deployment_id: str,
        pagination: PaginationParams,
    ) -> PaginatedResponse[dict[str, Any]]:
        safe_id = validate_safe_id(deployment_id, label="deployment_id")
        rows = self._repo.list_snapshots(safe_id, limit=500)
        items = [r.model_dump(mode="json") for r in rows]
        if pagination.sort_order == "asc":
            items.reverse()
        return paginate_sequence(items, limit=pagination.limit, offset=pagination.offset)

    def list_drift(
        self,
        *,
        deployment_id: str,
        scope: str | None = None,
        pagination: PaginationParams,
    ) -> PaginatedResponse[dict[str, Any]]:
        safe_id = validate_safe_id(deployment_id, label="deployment_id")
        norm_scope = scope.upper() if scope is not None else None
        if norm_scope is not None and norm_scope not in ("INPUT", "PREDICTION"):
            raise MonitoringError(f"Unsupported drift scope '{scope}'.")
        rows = self._repo.list_drift_evaluations(
            safe_id,
            scope=norm_scope,  # type: ignore[arg-type]
            limit=500,
        )
        items = [r.model_dump(mode="json") for r in rows]
        if pagination.sort_order == "asc":
            items.reverse()
        return paginate_sequence(items, limit=pagination.limit, offset=pagination.offset)

    def list_performance(
        self,
        *,
        deployment_id: str,
        pagination: PaginationParams,
    ) -> PaginatedResponse[dict[str, Any]]:
        safe_id = validate_safe_id(deployment_id, label="deployment_id")
        rows = self._repo.list_performance_evaluations(safe_id, limit=500)
        items = [r.model_dump(mode="json") for r in rows]
        if pagination.sort_order == "asc":
            items.reverse()
        return paginate_sequence(items, limit=pagination.limit, offset=pagination.offset)

    def list_alerts(
        self,
        *,
        deployment_id: str | None = None,
        status: str | None = None,
        severity: str | None = None,
        pagination: PaginationParams,
    ) -> PaginatedResponse[dict[str, Any]]:
        norm_status = status.upper() if status is not None else None
        if norm_status is not None and norm_status not in ("OPEN", "RESOLVED"):
            raise MonitoringError(f"Unsupported alert status '{status}'.")
        rows = list_monitoring_alerts(
            deployment_id=deployment_id,
            status=norm_status,  # type: ignore[arg-type]
            limit=500,
            database_url=self._db_url,
        )
        if severity is not None:
            norm_sev = severity.upper()
            rows = [r for r in rows if r.severity == norm_sev]
        items = [r.model_dump(mode="json") for r in rows]
        return paginate_sequence(items, limit=pagination.limit, offset=pagination.offset)

    def get_alert(self, alert_id: str) -> dict[str, Any]:
        safe_id = validate_safe_id(alert_id, label="alert_id")
        rows = list_monitoring_alerts(limit=500, database_url=self._db_url)
        for row in rows:
            if row.alert_id == safe_id:
                return row.model_dump(mode="json")
        raise ResourceNotFoundError(
            f"Monitoring alert '{safe_id}' was not found.",
            details={"alert_id": safe_id},
        )

    def ingest_labels(
        self,
        *,
        labels: list[Any],
        skip_duplicates: bool,
        actor_id: str,
        actor_role: str,
        request_id: str,
    ) -> dict[str, Any]:
        records = ingest_ground_truth_labels(
            labels,
            database_url=self._db_url,
            skip_duplicates=skip_duplicates,
        )
        self._audit.record(
            actor_id=actor_id,
            actor_role=actor_role,
            action="monitoring.labels.ingest",
            resource_type="ground_truth_labels",
            resource_id=records[0].deployment_id if records else None,
            outcome="SUCCESS",
            request_id=request_id,
            details={"count": len(records), "skip_duplicates": skip_duplicates},
        )
        return {
            "ingested_count": len(records),
            "labels": [r.model_dump(mode="json") for r in records],
        }

    def evaluate_drift(
        self,
        *,
        deployment_id: str,
        scope: str,
        reference_profile: Any,
        current_input: Any,
        current_prediction: Any,
        drift_thresholds: DriftThresholdConfig | None,
        evaluate_alerts: bool,
        alert_thresholds: AlertThresholdConfig | None,
        actor_id: str,
        actor_role: str,
        request_id: str,
    ) -> dict[str, Any]:
        dep = self._repo.get_deployment(deployment_id)
        if dep is None:
            raise ResourceNotFoundError(
                f"Deployment '{deployment_id}' was not found.",
                details={"deployment_id": deployment_id},
            )
        thresholds = drift_thresholds or DriftThresholdConfig()
        in_res = None
        pred_res = None
        if scope in ("input", "both"):
            if current_input is None:
                raise MonitoringError(
                    "current_input summary is required when evaluating input drift."
                )
            in_res = evaluate_input_drift(
                reference_profile,
                current_input,
                deployment_id=dep.deployment_id,
                release_id=dep.release_id,
                thresholds=thresholds,
            )
            self._repo.record_drift_evaluation(in_res)

        if scope in ("prediction", "both"):
            if current_prediction is None:
                raise MonitoringError(
                    "current_prediction summary is required when evaluating prediction drift."
                )
            pred_res = evaluate_prediction_drift(
                reference_profile,
                current_prediction,
                deployment_id=dep.deployment_id,
                release_id=dep.release_id,
                thresholds=thresholds,
            )
            self._repo.record_drift_evaluation(pred_res)

        alerts_out: list[dict[str, Any]] = []
        if evaluate_alerts:
            metrics_summary = compute_db_metrics_summary(
                dep.deployment_id,
                database_url=self._db_url,
            )
            alerts, _ = evaluate_and_persist_alerts(
                dep.deployment_id,
                database_url=self._db_url,
                metrics=metrics_summary,
                input_drift=in_res,
                prediction_drift=pred_res,
                thresholds=alert_thresholds,
            )
            alerts_out = [a.model_dump(mode="json") for a in alerts]

        self._audit.record(
            actor_id=actor_id,
            actor_role=actor_role,
            action="monitoring.drift.evaluate",
            resource_type="deployment",
            resource_id=dep.deployment_id,
            outcome="SUCCESS",
            request_id=request_id,
            details={
                "scope": scope,
                "input_status": in_res.status if in_res else None,
                "prediction_status": pred_res.status if pred_res else None,
            },
        )
        return {
            "deployment_id": dep.deployment_id,
            "input_drift": in_res.model_dump(mode="json") if in_res else None,
            "prediction_drift": pred_res.model_dump(mode="json") if pred_res else None,
            "alerts_evaluated": alerts_out,
        }

    def evaluate_performance(
        self,
        *,
        deployment_id: str,
        task: str | None,
        min_samples: int,
        class_labels: list[str] | None,
        evaluate_alerts: bool,
        alert_thresholds: AlertThresholdConfig | None,
        actor_id: str,
        actor_role: str,
        request_id: str,
    ) -> dict[str, Any]:
        perf = evaluate_deployment_performance(
            deployment_id,
            database_url=self._db_url,
            task=task,
            min_samples=min_samples,
            class_labels=class_labels,
            persist=True,
        )
        alerts_out: list[dict[str, Any]] = []
        if evaluate_alerts:
            metrics_summary = compute_db_metrics_summary(
                deployment_id,
                database_url=self._db_url,
            )
            alerts, _ = evaluate_and_persist_alerts(
                deployment_id,
                database_url=self._db_url,
                metrics=metrics_summary,
                performance=perf,
                thresholds=alert_thresholds,
            )
            alerts_out = [a.model_dump(mode="json") for a in alerts]

        self._audit.record(
            actor_id=actor_id,
            actor_role=actor_role,
            action="monitoring.performance.evaluate",
            resource_type="deployment",
            resource_id=deployment_id,
            outcome="SUCCESS",
            request_id=request_id,
            details={"status": perf.status, "matched": perf.matched_prediction_count},
        )
        return {
            "deployment_id": deployment_id,
            "performance": perf.model_dump(mode="json"),
            "alerts_evaluated": alerts_out,
        }

    def resolve_alert(
        self,
        alert_id: str,
        *,
        note: str,
        actor_id: str,
        actor_role: str,
        request_id: str,
    ) -> dict[str, Any]:
        safe_id = validate_safe_id(alert_id, label="alert_id")
        resolved = resolve_monitoring_alert(
            safe_id,
            note=note,
            database_url=self._db_url,
        )
        self._audit.record(
            actor_id=actor_id,
            actor_role=actor_role,
            action="monitoring.alerts.resolve",
            resource_type="alert",
            resource_id=safe_id,
            outcome="SUCCESS",
            request_id=request_id,
            reason=note,
        )
        return resolved.model_dump(mode="json")
