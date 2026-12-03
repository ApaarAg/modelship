"""Transactional SQLAlchemy repository for Stage 3 monitoring persistence."""

import os
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from modelship.config import load_config
from modelship.deploy.db import DeploymentORM, PredictionORM, create_db_engine
from modelship.deploy.models import DeploymentRecord, PredictionRecord
from modelship.exceptions import MonitoringError, PersistenceError
from modelship.monitor.db import (
    MONITORING_TABLE_NAMES,
    DriftEvaluationORM,
    GroundTruthLabelORM,
    MonitoringAlertORM,
    MonitoringSnapshotORM,
    PerformanceEvaluationORM,
    PredictionOutcomeORM,
)
from modelship.monitor.models import (
    AlertRecord,
    AlertRuleType,
    AlertSeverity,
    AlertStatus,
    DeploymentMetricsSummary,
    DriftEvaluationResult,
    DriftScope,
    GroundTruthLabelInput,
    GroundTruthLabelRecord,
    InputBatchSummary,
    MonitoringSnapshotRecord,
    PerformanceEvaluationResult,
    PredictionBatchSummary,
    PredictionOutcomeItem,
)


def _to_utc_iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC).isoformat()
    return dt.astimezone(UTC).isoformat()


def _parse_iso_dt(value: str | datetime) -> datetime:
    if isinstance(value, datetime):
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    parsed = datetime.fromisoformat(value)
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def resolve_monitoring_database_url(database_url: str | None = None) -> str:
    """Resolve explicit/environment database URL, or default local SQLite path."""
    if database_url is not None and database_url.strip():
        return database_url.strip()
    for env_key in ("MODELSHIP_SERVE_DATABASE_URL", "DATABASE_URL"):
        env_val = os.environ.get(env_key, "").strip()
        if env_val:
            return env_val
    db_file = (load_config().work_dir / "deploy_records.db").resolve().as_posix()
    return f"sqlite+pysqlite:///{db_file}"


def ensure_monitoring_tables(database_url: str) -> None:
    """Verify required deployment and monitoring tables exist in target database."""
    engine = create_db_engine(database_url)
    try:
        tables = set(inspect(engine).get_table_names())
    except SQLAlchemyError as exc:
        raise PersistenceError(
            f"Unable to inspect monitoring database schema: {type(exc).__name__}"
        ) from exc
    finally:
        engine.dispose()

    required = {"deployments", "predictions", *MONITORING_TABLE_NAMES}
    missing = sorted(required - tables)
    if missing:
        raise PersistenceError(
            "Monitoring database tables are not initialized; run 'mship deploy migrate' first.",
            details={"missing_tables": missing},
        )


def _row_to_snapshot(row: MonitoringSnapshotORM) -> MonitoringSnapshotRecord:
    return MonitoringSnapshotRecord(
        snapshot_id=row.snapshot_id,
        deployment_id=row.deployment_id,
        release_id=row.release_id,
        environment=row.environment,
        captured_at=_to_utc_iso(row.captured_at) or "",
        metrics=DeploymentMetricsSummary.model_validate(row.metrics_payload),
        input_summary=(
            InputBatchSummary.model_validate(row.input_summary)
            if row.input_summary is not None
            else None
        ),
        prediction_summary=(
            PredictionBatchSummary.model_validate(row.prediction_summary)
            if row.prediction_summary is not None
            else None
        ),
    )


def _row_to_gt_label(row: GroundTruthLabelORM) -> GroundTruthLabelRecord:
    return GroundTruthLabelRecord(
        label_id=row.label_id,
        prediction_id=row.prediction_id,
        sample_index=int(row.sample_index),
        deployment_id=row.deployment_id,
        release_id=row.release_id,
        task=row.task,
        true_label=row.true_label,
        label_source=row.label_source,
        label_metadata=dict(row.label_metadata),
        recorded_at=_to_utc_iso(row.recorded_at) or "",
    )


def _apply_alert_refresh(
    existing: MonitoringAlertORM,
    *,
    severity: AlertSeverity,
    title: str,
    explanation: str,
    recommendation: str,
    metric_value: float | None,
    threshold_value: float | None,
    context: dict[str, Any] | None,
    obs_dt: datetime,
    now: datetime,
) -> AlertRecord:
    """Refresh an OPEN alert row consistently (current severity aligned with breach details)."""
    prev_ctx = dict(existing.context or {})
    prev_peak = str(prev_ctx.get("peak_severity", existing.severity))
    peak_severity: AlertSeverity = (
        "CRITICAL" if prev_peak == "CRITICAL" or severity == "CRITICAL" else severity
    )
    prev_obs_raw = prev_ctx.get("_last_breach_observed_at")
    effective_obs = obs_dt
    if isinstance(prev_obs_raw, str):
        try:
            prev_obs = _parse_iso_dt(prev_obs_raw)
            if prev_obs > effective_obs:
                effective_obs = prev_obs
        except ValueError:
            pass

    merged_ctx = dict(context or {})
    merged_ctx["peak_severity"] = peak_severity
    merged_ctx["_last_breach_observed_at"] = effective_obs.isoformat()

    existing.severity = severity
    existing.title = title
    existing.explanation = explanation
    existing.recommendation = recommendation
    existing.metric_value = metric_value
    existing.threshold_value = threshold_value
    existing.context = merged_ctx
    existing.last_seen_at = now
    existing.occurrence_count += 1
    return _row_to_alert(existing)


def _row_to_alert(row: MonitoringAlertORM) -> AlertRecord:
    return AlertRecord(
        alert_id=row.alert_id,
        dedupe_key=row.dedupe_key,
        deployment_id=row.deployment_id,
        environment=row.environment,
        release_id=row.release_id,
        rule_type=row.rule_type,  # type: ignore[arg-type]
        severity=row.severity,  # type: ignore[arg-type]
        status=row.status,  # type: ignore[arg-type]
        title=row.title,
        explanation=row.explanation,
        recommendation=row.recommendation,
        metric_name=row.metric_name,
        metric_value=row.metric_value,
        threshold_value=row.threshold_value,
        context=dict(row.context),
        triggered_at=_to_utc_iso(row.triggered_at) or "",
        last_seen_at=_to_utc_iso(row.last_seen_at) or "",
        occurrence_count=int(row.occurrence_count),
        resolved_at=_to_utc_iso(row.resolved_at),
        resolution_note=row.resolution_note,
    )


class MonitoringRepository:
    """Transactional SQLAlchemy repository managing durable monitoring tables."""

    def __init__(self, database_url: str) -> None:
        self.engine = create_db_engine(database_url)
        self.session_factory = sessionmaker(bind=self.engine, expire_on_commit=False)

    def ping(self) -> bool:
        try:
            with self.engine.connect() as conn:
                conn.exec_driver_sql("SELECT 1")
            return True
        except SQLAlchemyError:
            return False

    def close(self) -> None:
        self.engine.dispose()

    def get_deployment(self, deployment_id: str) -> DeploymentRecord | None:
        try:
            with self.session_factory() as session:
                row = session.get(DeploymentORM, deployment_id)
                if row is None:
                    return None
                return DeploymentRecord(
                    deployment_id=row.deployment_id,
                    release_id=row.release_id,
                    export_id=row.export_id,
                    promotion_id=row.promotion_id,
                    environment=row.environment,
                    package_digest_sha256=row.package_digest_sha256,
                    runtime_backend=row.runtime_backend,
                    runtime_version=row.runtime_version,
                    status=row.status,  # type: ignore[arg-type]
                    previous_deployment_id=row.previous_deployment_id,
                    started_at=_to_utc_iso(row.started_at) or "",
                    completed_at=_to_utc_iso(row.completed_at),
                    failure_reason=row.failure_reason,
                    deployment_metadata=dict(row.deployment_metadata),
                )
        except SQLAlchemyError as exc:
            raise PersistenceError(f"Failed loading deployment '{deployment_id}'.") from exc

    def list_predictions(self, deployment_id: str, *, limit: int = 1000) -> list[PredictionRecord]:
        try:
            with self.session_factory() as session:
                stmt = (
                    select(PredictionORM)
                    .where(PredictionORM.deployment_id == deployment_id)
                    .order_by(PredictionORM.requested_at.desc())
                    .limit(limit)
                )
                rows = session.scalars(stmt).all()
                return [
                    PredictionRecord(
                        prediction_id=r.prediction_id,
                        deployment_id=r.deployment_id,
                        release_id=r.release_id,
                        model_version=r.model_version,
                        request_id=r.request_id,
                        requested_at=_to_utc_iso(r.requested_at) or "",
                        completed_at=_to_utc_iso(r.completed_at) or "",
                        latency_ms=float(r.latency_ms),
                        status=r.status,  # type: ignore[arg-type]
                        batch_size=int(r.batch_size),
                        error_category=r.error_category,
                    )
                    for r in rows
                ]
        except SQLAlchemyError as exc:
            raise PersistenceError(
                f"Failed listing predictions for deployment '{deployment_id}'."
            ) from exc

    def record_snapshot(
        self,
        snapshot: MonitoringSnapshotRecord,
    ) -> MonitoringSnapshotRecord:
        try:
            with self.session_factory() as session, session.begin():
                existing = session.get(MonitoringSnapshotORM, snapshot.snapshot_id)
                if existing is not None:
                    return _row_to_snapshot(existing)

                row = MonitoringSnapshotORM(
                    snapshot_id=snapshot.snapshot_id,
                    deployment_id=snapshot.deployment_id,
                    release_id=snapshot.release_id,
                    environment=snapshot.environment,
                    captured_at=_parse_iso_dt(snapshot.captured_at),
                    total_requests=snapshot.metrics.total_requests,
                    successful_predictions=snapshot.metrics.successful_predictions,
                    failed_predictions=snapshot.metrics.failed_predictions,
                    persistence_failures=snapshot.metrics.persistence_failures,
                    error_rate=snapshot.metrics.error_rate,
                    throughput_rps=snapshot.metrics.throughput_rps,
                    latency_p50_ms=snapshot.metrics.latency.p50_ms,
                    latency_p95_ms=snapshot.metrics.latency.p95_ms,
                    latency_p99_ms=snapshot.metrics.latency.p99_ms,
                    deployment_available=snapshot.metrics.deployment_available,
                    metrics_payload=snapshot.metrics.model_dump(mode="python"),
                    input_summary=(
                        snapshot.input_summary.model_dump(mode="python")
                        if snapshot.input_summary is not None
                        else None
                    ),
                    prediction_summary=(
                        snapshot.prediction_summary.model_dump(mode="python")
                        if snapshot.prediction_summary is not None
                        else None
                    ),
                )
                session.add(row)
                session.flush()
                return _row_to_snapshot(row)
        except SQLAlchemyError as exc:
            raise PersistenceError(
                f"Failed to persist monitoring snapshot '{snapshot.snapshot_id}': "
                f"{type(exc).__name__}",
                details={"deployment_id": snapshot.deployment_id},
            ) from exc

    def list_snapshots(
        self, deployment_id: str, *, limit: int = 50
    ) -> list[MonitoringSnapshotRecord]:
        try:
            with self.session_factory() as session:
                stmt = (
                    select(MonitoringSnapshotORM)
                    .where(MonitoringSnapshotORM.deployment_id == deployment_id)
                    .order_by(MonitoringSnapshotORM.captured_at.desc())
                    .limit(limit)
                )
                return [_row_to_snapshot(r) for r in session.scalars(stmt).all()]
        except SQLAlchemyError as exc:
            raise PersistenceError(
                f"Failed listing monitoring snapshots for '{deployment_id}'."
            ) from exc

    def record_drift_evaluation(
        self,
        result: DriftEvaluationResult,
        *,
        idempotency_key: str | None = None,
    ) -> DriftEvaluationResult:
        try:
            with self.session_factory() as session, session.begin():
                if idempotency_key is not None:
                    existing = session.scalars(
                        select(DriftEvaluationORM).where(
                            DriftEvaluationORM.deployment_id == result.deployment_id,
                            DriftEvaluationORM.idempotency_key == idempotency_key,
                        )
                    ).first()
                    if existing is not None:
                        return DriftEvaluationResult.model_validate(existing.result_payload)

                existing_pk = session.get(DriftEvaluationORM, result.evaluation_id)
                if existing_pk is not None:
                    return DriftEvaluationResult.model_validate(existing_pk.result_payload)

                row = DriftEvaluationORM(
                    evaluation_id=result.evaluation_id,
                    deployment_id=result.deployment_id,
                    release_id=result.release_id,
                    drift_scope=result.scope,
                    reference_id=result.reference_id,
                    status=result.status,
                    sample_count=result.sample_count,
                    reference_sample_count=result.reference_sample_count,
                    max_psi=result.max_psi,
                    min_p_value=result.min_p_value,
                    idempotency_key=idempotency_key,
                    result_payload=result.model_dump(mode="python"),
                    evaluated_at=_parse_iso_dt(result.evaluated_at),
                )
                session.add(row)
                session.flush()
                return result
        except IntegrityError as exc:
            if idempotency_key is not None:
                with self.session_factory() as session:
                    existing = session.scalars(
                        select(DriftEvaluationORM).where(
                            DriftEvaluationORM.deployment_id == result.deployment_id,
                            DriftEvaluationORM.idempotency_key == idempotency_key,
                        )
                    ).first()
                    if existing is not None:
                        return DriftEvaluationResult.model_validate(existing.result_payload)
            raise PersistenceError(
                f"Failed persisting drift evaluation '{result.evaluation_id}': {type(exc).__name__}"
            ) from exc
        except SQLAlchemyError as exc:
            raise PersistenceError(
                f"Failed persisting drift evaluation '{result.evaluation_id}': {type(exc).__name__}"
            ) from exc

    def list_drift_evaluations(
        self,
        deployment_id: str,
        *,
        scope: DriftScope | None = None,
        limit: int = 50,
    ) -> list[DriftEvaluationResult]:
        try:
            with self.session_factory() as session:
                stmt = select(DriftEvaluationORM).where(
                    DriftEvaluationORM.deployment_id == deployment_id
                )
                if scope is not None:
                    stmt = stmt.where(DriftEvaluationORM.drift_scope == scope)
                stmt = stmt.order_by(DriftEvaluationORM.evaluated_at.desc()).limit(limit)
                return [
                    DriftEvaluationResult.model_validate(r.result_payload)
                    for r in session.scalars(stmt).all()
                ]
        except SQLAlchemyError as exc:
            raise PersistenceError(
                f"Failed listing drift evaluations for '{deployment_id}'."
            ) from exc

    def add_ground_truth_labels(
        self,
        labels: list[GroundTruthLabelInput],
        *,
        skip_duplicates: bool = False,
    ) -> list[GroundTruthLabelRecord]:
        """Validate prediction IDs, enforce duplicate-label protection, and insert atomically."""
        if not labels:
            raise MonitoringError("At least one ground-truth label is required.")

        now = datetime.now(tz=UTC)
        created: list[GroundTruthLabelRecord] = []
        try:
            with self.session_factory() as session, session.begin():
                seen_pairs: set[tuple[str, int]] = set()
                for item in labels:
                    pair = (item.prediction_id, item.sample_index)
                    if pair in seen_pairs:
                        if skip_duplicates:
                            continue
                        raise MonitoringError(
                            f"Duplicate ground-truth label in batch for prediction "
                            f"'{item.prediction_id}' (sample_index={item.sample_index}).",
                            details={"prediction_id": item.prediction_id},
                        )
                    seen_pairs.add(pair)

                    pred_row = session.get(PredictionORM, item.prediction_id)
                    if pred_row is None:
                        raise MonitoringError(
                            f"Unknown prediction_id '{item.prediction_id}'; cannot attach label.",
                            details={"prediction_id": item.prediction_id},
                        )
                    dep_row = session.get(DeploymentORM, pred_row.deployment_id)
                    outcome_row = session.get(
                        PredictionOutcomeORM, (item.prediction_id, item.sample_index)
                    )
                    if item.sample_index >= pred_row.batch_size:
                        raise MonitoringError(
                            f"sample_index={item.sample_index} exceeds recorded prediction "
                            f"batch_size={pred_row.batch_size} for '{item.prediction_id}'.",
                            details={
                                "prediction_id": item.prediction_id,
                                "batch_size": pred_row.batch_size,
                            },
                        )

                    dup = session.scalars(
                        select(GroundTruthLabelORM).where(
                            GroundTruthLabelORM.prediction_id == item.prediction_id,
                            GroundTruthLabelORM.sample_index == item.sample_index,
                        )
                    ).first()
                    if dup is not None:
                        if skip_duplicates:
                            continue
                        raise MonitoringError(
                            f"Ground-truth label already recorded for prediction "
                            f"'{item.prediction_id}' (sample_index={item.sample_index}).",
                            details={
                                "prediction_id": item.prediction_id,
                                "existing_label_id": dup.label_id,
                            },
                        )

                    task_name = (
                        outcome_row.task
                        if outcome_row is not None
                        else str(
                            (dep_row.deployment_metadata or {}).get("task", "unknown")
                            if dep_row is not None
                            else "unknown"
                        )
                    )
                    lbl_id = f"lbl_{uuid.uuid4().hex[:16]}"
                    orm_row = GroundTruthLabelORM(
                        label_id=lbl_id,
                        prediction_id=item.prediction_id,
                        sample_index=item.sample_index,
                        deployment_id=pred_row.deployment_id,
                        release_id=pred_row.release_id,
                        task=task_name,
                        true_label=item.true_label,
                        label_source=item.label_source,
                        label_metadata=dict(item.label_metadata),
                        recorded_at=now,
                    )
                    if skip_duplicates:
                        try:
                            with session.begin_nested():
                                session.add(orm_row)
                                session.flush()
                        except IntegrityError:
                            winner = session.scalars(
                                select(GroundTruthLabelORM).where(
                                    GroundTruthLabelORM.prediction_id == item.prediction_id,
                                    GroundTruthLabelORM.sample_index == item.sample_index,
                                )
                            ).first()
                            if winner is not None:
                                continue
                            raise
                    else:
                        session.add(orm_row)
                    created.append(_row_to_gt_label(orm_row))

                session.flush()
                return created
        except MonitoringError:
            raise
        except IntegrityError as exc:
            raise MonitoringError(
                f"Duplicate or invalid ground-truth label rejected by DB constraint: "
                f"{type(exc).__name__}"
            ) from exc
        except SQLAlchemyError as exc:
            raise PersistenceError(
                f"Failed persisting ground-truth labels: {type(exc).__name__}"
            ) from exc

    def list_ground_truth_labels(
        self, deployment_id: str, *, limit: int = 500
    ) -> list[GroundTruthLabelRecord]:
        try:
            with self.session_factory() as session:
                stmt = (
                    select(GroundTruthLabelORM)
                    .where(GroundTruthLabelORM.deployment_id == deployment_id)
                    .order_by(GroundTruthLabelORM.recorded_at.desc())
                    .limit(limit)
                )
                return [_row_to_gt_label(r) for r in session.scalars(stmt).all()]
        except SQLAlchemyError as exc:
            raise PersistenceError(
                f"Failed listing ground-truth labels for '{deployment_id}'."
            ) from exc

    def fetch_labeled_prediction_pairs(
        self,
        deployment_id: str,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> list[tuple[GroundTruthLabelRecord, PredictionOutcomeItem | None, PredictionRecord]]:
        """Load matched ``(GroundTruthLabelRecord, PredictionOutcomeItem, PredictionRecord)``."""
        try:
            with self.session_factory() as session:
                stmt = (
                    select(GroundTruthLabelORM, PredictionOutcomeORM, PredictionORM)
                    .join(
                        PredictionORM,
                        GroundTruthLabelORM.prediction_id == PredictionORM.prediction_id,
                    )
                    .outerjoin(
                        PredictionOutcomeORM,
                        (PredictionOutcomeORM.prediction_id == GroundTruthLabelORM.prediction_id)
                        & (PredictionOutcomeORM.sample_index == GroundTruthLabelORM.sample_index),
                    )
                    .where(GroundTruthLabelORM.deployment_id == deployment_id)
                )
                if since is not None:
                    stmt = stmt.where(GroundTruthLabelORM.recorded_at >= _parse_iso_dt(since))
                if until is not None:
                    stmt = stmt.where(GroundTruthLabelORM.recorded_at <= _parse_iso_dt(until))
                stmt = stmt.order_by(GroundTruthLabelORM.recorded_at.asc())

                pairs: list[
                    tuple[GroundTruthLabelRecord, PredictionOutcomeItem | None, PredictionRecord]
                ] = []
                for lbl_row, out_row, pred_row in session.execute(stmt).all():
                    outcome = (
                        PredictionOutcomeItem(
                            sample_index=int(out_row.sample_index),
                            task=out_row.task,
                            predicted_value=out_row.predicted_value,
                            confidence=out_row.confidence,
                        )
                        if out_row is not None
                        else None
                    )
                    pred = PredictionRecord(
                        prediction_id=pred_row.prediction_id,
                        deployment_id=pred_row.deployment_id,
                        release_id=pred_row.release_id,
                        model_version=pred_row.model_version,
                        request_id=pred_row.request_id,
                        requested_at=_to_utc_iso(pred_row.requested_at) or "",
                        completed_at=_to_utc_iso(pred_row.completed_at) or "",
                        latency_ms=float(pred_row.latency_ms),
                        status=pred_row.status,  # type: ignore[arg-type]
                        batch_size=int(pred_row.batch_size),
                        error_category=pred_row.error_category,
                    )
                    pairs.append((_row_to_gt_label(lbl_row), outcome, pred))
                return pairs
        except SQLAlchemyError as exc:
            raise PersistenceError(
                f"Failed loading labeled prediction pairs for '{deployment_id}'."
            ) from exc

    def record_performance_evaluation(
        self, result: PerformanceEvaluationResult
    ) -> PerformanceEvaluationResult:
        try:
            with self.session_factory() as session, session.begin():
                existing = session.get(PerformanceEvaluationORM, result.perf_eval_id)
                if existing is not None:
                    return PerformanceEvaluationResult.model_validate(existing.result_payload)
                row = PerformanceEvaluationORM(
                    perf_eval_id=result.perf_eval_id,
                    deployment_id=result.deployment_id,
                    release_id=result.release_id,
                    task=result.task,
                    status=result.status,
                    labeled_count=result.labeled_count,
                    result_payload=result.model_dump(mode="python"),
                    evaluated_at=_parse_iso_dt(result.evaluated_at),
                )
                session.add(row)
                session.flush()
                return result
        except SQLAlchemyError as exc:
            raise PersistenceError(
                f"Failed persisting performance evaluation '{result.perf_eval_id}': "
                f"{type(exc).__name__}"
            ) from exc

    def list_performance_evaluations(
        self, deployment_id: str, *, limit: int = 50
    ) -> list[PerformanceEvaluationResult]:
        try:
            with self.session_factory() as session:
                stmt = (
                    select(PerformanceEvaluationORM)
                    .where(PerformanceEvaluationORM.deployment_id == deployment_id)
                    .order_by(PerformanceEvaluationORM.evaluated_at.desc())
                    .limit(limit)
                )
                return [
                    PerformanceEvaluationResult.model_validate(r.result_payload)
                    for r in session.scalars(stmt).all()
                ]
        except SQLAlchemyError as exc:
            raise PersistenceError(
                f"Failed listing performance evaluations for '{deployment_id}'."
            ) from exc

    def upsert_alert(
        self,
        *,
        dedupe_key: str,
        deployment_id: str,
        environment: str,
        release_id: str,
        rule_type: AlertRuleType,
        severity: AlertSeverity,
        title: str,
        explanation: str,
        recommendation: str,
        metric_name: str,
        metric_value: float | None,
        threshold_value: float | None,
        context: dict[str, Any] | None = None,
        observed_at: datetime | str | None = None,
    ) -> tuple[AlertRecord, bool]:
        """Insert or update an OPEN alert deduplicated by ``(deployment_id, dedupe_key)``."""
        now = datetime.now(tz=UTC)
        obs_dt = _parse_iso_dt(observed_at) if observed_at is not None else now
        try:
            with self.session_factory() as session, session.begin():
                existing = session.scalars(
                    select(MonitoringAlertORM)
                    .where(
                        MonitoringAlertORM.deployment_id == deployment_id,
                        MonitoringAlertORM.dedupe_key == dedupe_key,
                        MonitoringAlertORM.status == "OPEN",
                    )
                    .with_for_update()
                ).first()
                if existing is not None:
                    refreshed = _apply_alert_refresh(
                        existing,
                        severity=severity,
                        title=title,
                        explanation=explanation,
                        recommendation=recommendation,
                        metric_value=metric_value,
                        threshold_value=threshold_value,
                        context=context,
                        obs_dt=obs_dt,
                        now=now,
                    )
                    session.flush()
                    return refreshed, False

                init_ctx = dict(context or {})
                init_ctx.setdefault("peak_severity", severity)
                init_ctx["_last_breach_observed_at"] = obs_dt.isoformat()
                row = MonitoringAlertORM(
                    alert_id=f"alt_{uuid.uuid4().hex[:16]}",
                    dedupe_key=dedupe_key,
                    deployment_id=deployment_id,
                    environment=environment,
                    release_id=release_id,
                    rule_type=rule_type,
                    severity=severity,
                    status="OPEN",
                    title=title,
                    explanation=explanation,
                    recommendation=recommendation,
                    metric_name=metric_name,
                    metric_value=metric_value,
                    threshold_value=threshold_value,
                    context=init_ctx,
                    triggered_at=now,
                    last_seen_at=now,
                    occurrence_count=1,
                    resolved_at=None,
                    resolution_note=None,
                )
                session.add(row)
                session.flush()
                return _row_to_alert(row), True
        except IntegrityError as exc:
            try:
                with self.session_factory() as session, session.begin():
                    winner = session.scalars(
                        select(MonitoringAlertORM)
                        .where(
                            MonitoringAlertORM.deployment_id == deployment_id,
                            MonitoringAlertORM.dedupe_key == dedupe_key,
                            MonitoringAlertORM.status == "OPEN",
                        )
                        .with_for_update()
                    ).first()
                    if winner is None:
                        raise PersistenceError(
                            f"Failed upserting alert '{dedupe_key}': IntegrityError"
                        ) from exc
                    refreshed = _apply_alert_refresh(
                        winner,
                        severity=severity,
                        title=title,
                        explanation=explanation,
                        recommendation=recommendation,
                        metric_value=metric_value,
                        threshold_value=threshold_value,
                        context=context,
                        obs_dt=obs_dt,
                        now=now,
                    )
                    session.flush()
                    return refreshed, False
            except SQLAlchemyError as inner_exc:
                raise PersistenceError(
                    f"Failed upserting alert '{dedupe_key}': {type(inner_exc).__name__}"
                ) from inner_exc
        except SQLAlchemyError as exc:
            raise PersistenceError(
                f"Failed upserting alert '{dedupe_key}': {type(exc).__name__}"
            ) from exc

    def resolve_open_alert_by_key(
        self,
        *,
        deployment_id: str,
        dedupe_key: str,
        note: str,
        observed_at: datetime | str | None = None,
    ) -> AlertRecord | None:
        now = datetime.now(tz=UTC)
        obs_dt = _parse_iso_dt(observed_at) if observed_at is not None else None
        try:
            with self.session_factory() as session, session.begin():
                row = session.scalars(
                    select(MonitoringAlertORM)
                    .where(
                        MonitoringAlertORM.deployment_id == deployment_id,
                        MonitoringAlertORM.dedupe_key == dedupe_key,
                        MonitoringAlertORM.status == "OPEN",
                    )
                    .with_for_update()
                ).first()
                if row is None:
                    return None
                if obs_dt is not None:
                    breach_raw = (row.context or {}).get("_last_breach_observed_at")
                    breach_dt = (
                        _parse_iso_dt(breach_raw)
                        if isinstance(breach_raw, str)
                        else _parse_iso_dt(row.last_seen_at)
                    )
                    if obs_dt < breach_dt:
                        return None
                row.status = "RESOLVED"
                row.resolved_at = now
                row.resolution_note = note
                session.flush()
                return _row_to_alert(row)
        except SQLAlchemyError as exc:
            raise PersistenceError(
                f"Failed resolving alert by key '{dedupe_key}': {type(exc).__name__}"
            ) from exc

    def resolve_alert(self, alert_id: str, *, note: str = "Resolved manually.") -> AlertRecord:
        now = datetime.now(tz=UTC)
        try:
            with self.session_factory() as session, session.begin():
                row = session.get(MonitoringAlertORM, alert_id)
                if row is None:
                    raise MonitoringError(
                        f"Alert not found: {alert_id}", details={"alert_id": alert_id}
                    )
                if row.status == "RESOLVED":
                    return _row_to_alert(row)
                row.status = "RESOLVED"
                row.resolved_at = now
                row.resolution_note = note
                session.flush()
                return _row_to_alert(row)
        except MonitoringError:
            raise
        except SQLAlchemyError as exc:
            raise PersistenceError(
                f"Failed resolving alert '{alert_id}': {type(exc).__name__}"
            ) from exc

    def list_alerts(
        self,
        *,
        deployment_id: str | None = None,
        status: AlertStatus | None = None,
        limit: int = 100,
    ) -> list[AlertRecord]:
        try:
            with self.session_factory() as session:
                stmt = select(MonitoringAlertORM)
                if deployment_id is not None:
                    stmt = stmt.where(MonitoringAlertORM.deployment_id == deployment_id)
                if status is not None:
                    stmt = stmt.where(MonitoringAlertORM.status == status)
                stmt = stmt.order_by(MonitoringAlertORM.last_seen_at.desc()).limit(limit)
                return [_row_to_alert(r) for r in session.scalars(stmt).all()]
        except SQLAlchemyError as exc:
            raise PersistenceError(f"Failed listing alerts: {type(exc).__name__}") from exc
