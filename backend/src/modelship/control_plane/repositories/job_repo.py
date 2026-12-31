"""SQLAlchemy repository for durable PostgreSQL-backed Control Plane jobs."""

import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import case, func, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from modelship.control_plane.db import (
    ControlPlaneJobMetricCounterORM,
    ControlPlaneJobORM,
)
from modelship.control_plane.repositories.helpers import to_utc_iso, utc_now
from modelship.exceptions import ConflictError, PersistenceError


def _row_to_job(row: ControlPlaneJobORM) -> dict[str, Any]:
    return {
        "job_id": row.job_id,
        "job_type": row.job_type,
        "resource_id": row.resource_id,
        "payload": dict(row.payload or {}),
        "status": row.status,
        "actor_id": row.actor_id,
        "result_payload": row.result_payload,
        "error_code": row.error_code,
        "error_message": row.error_message,
        "attempt_count": int(row.attempt_count),
        "max_attempts": int(row.max_attempts),
        "created_at": to_utc_iso(row.created_at) or "",
        "scheduled_at": to_utc_iso(row.scheduled_at),
        "started_at": to_utc_iso(row.started_at),
        "completed_at": to_utc_iso(row.completed_at),
        "worker_id": row.worker_id,
        "lease_expires_at": to_utc_iso(row.lease_expires_at),
        "heartbeat_at": to_utc_iso(row.heartbeat_at),
        "idempotency_key": row.idempotency_key,
    }


def _backoff_seconds(
    attempt_count: int,
    *,
    base_backoff_seconds: float,
    max_backoff_seconds: float,
) -> float:
    exp = max(0, attempt_count - 1)
    return min(float(max_backoff_seconds), float(base_backoff_seconds) * (2**exp))


class JobRepository:
    """Repository managing durable QUEUED / RUNNING / SUCCEEDED / FAILED jobs."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def create_job(
        self,
        *,
        job_type: str,
        resource_id: str,
        actor_id: str,
        payload: dict[str, Any] | None = None,
        max_attempts: int = 3,
        idempotency_key: str | None = None,
        reject_if_active: bool = False,
        validate_payload: bool = True,
    ) -> dict[str, Any]:
        if validate_payload and payload is not None:
            from modelship.control_plane.jobs.schemas import validate_job_payload

            clean_payload = validate_job_payload(job_type, payload)
        else:
            clean_payload = dict(payload or {})
        now = utc_now()
        jid = f"job_{uuid.uuid4().hex[:14]}"
        clean_idem = idempotency_key.strip() if idempotency_key else None
        try:
            with self._session_factory() as session, session.begin():
                if clean_idem is not None:
                    by_idem = session.scalars(
                        select(ControlPlaneJobORM).where(
                            ControlPlaneJobORM.idempotency_key == clean_idem
                        )
                    ).first()
                    if by_idem is not None:
                        return _row_to_job(by_idem)

                if reject_if_active:
                    existing = session.scalars(
                        select(ControlPlaneJobORM).where(
                            ControlPlaneJobORM.job_type == job_type,
                            ControlPlaneJobORM.resource_id == resource_id,
                            ControlPlaneJobORM.status.in_(("QUEUED", "RUNNING")),
                        )
                    ).first()
                    if existing is not None:
                        raise ConflictError(
                            f"A '{job_type}' job is already active for '{resource_id}' "
                            f"(job_id={existing.job_id}).",
                            details={"job_id": existing.job_id, "resource_id": resource_id},
                        )

                row = ControlPlaneJobORM(
                    job_id=jid,
                    job_type=job_type,
                    resource_id=resource_id,
                    payload=clean_payload,
                    status="QUEUED",
                    actor_id=actor_id,
                    result_payload=None,
                    error_code=None,
                    error_message=None,
                    attempt_count=0,
                    max_attempts=max(1, int(max_attempts)),
                    created_at=now,
                    scheduled_at=now,
                    started_at=None,
                    completed_at=None,
                    worker_id=None,
                    lease_expires_at=None,
                    heartbeat_at=None,
                    idempotency_key=clean_idem,
                )
                session.add(row)
                session.flush()
                return _row_to_job(row)
        except ConflictError:
            raise
        except IntegrityError as exc:
            if clean_idem is not None:
                with self._session_factory() as session:
                    existing = session.scalars(
                        select(ControlPlaneJobORM).where(
                            ControlPlaneJobORM.idempotency_key == clean_idem
                        )
                    ).first()
                    if existing is not None:
                        return _row_to_job(existing)
            raise ConflictError(
                f"Job creation conflicted for '{resource_id}': {type(exc).__name__}"
            ) from exc
        except SQLAlchemyError as exc:
            raise PersistenceError(f"Failed creating job for '{resource_id}'.") from exc

    def claim_next_job(
        self,
        *,
        worker_id: str,
        lease_seconds: float = 60.0,
        job_types: tuple[str, ...] | None = None,
    ) -> dict[str, Any] | None:
        """Atomically claim one eligible QUEUED job via SELECT FOR UPDATE SKIP LOCKED."""
        now = utc_now()
        lease_until = now + timedelta(seconds=lease_seconds)
        try:
            with self._session_factory() as session, session.begin():
                stmt = select(ControlPlaneJobORM).where(
                    ControlPlaneJobORM.status == "QUEUED",
                    ControlPlaneJobORM.scheduled_at <= now,
                )
                if job_types:
                    stmt = stmt.where(ControlPlaneJobORM.job_type.in_(job_types))
                stmt = stmt.order_by(
                    ControlPlaneJobORM.scheduled_at.asc(),
                    ControlPlaneJobORM.created_at.asc(),
                ).limit(1)

                bind = session.get_bind()
                if bind is not None and bind.dialect.name != "sqlite":
                    stmt = stmt.with_for_update(skip_locked=True)

                row = session.scalars(stmt).first()
                if row is None:
                    return None

                upd = (
                    update(ControlPlaneJobORM)
                    .where(
                        ControlPlaneJobORM.job_id == row.job_id,
                        ControlPlaneJobORM.status == "QUEUED",
                        ControlPlaneJobORM.attempt_count == row.attempt_count,
                    )
                    .values(
                        status="RUNNING",
                        attempt_count=row.attempt_count + 1,
                        worker_id=worker_id,
                        started_at=row.started_at or now,
                        heartbeat_at=now,
                        lease_expires_at=lease_until,
                        error_code=None,
                    )
                )
                res = session.execute(upd)
                if (res.rowcount or 0) == 0:
                    return None
                session.expire(row)
                claimed = session.get(ControlPlaneJobORM, row.job_id)
                return _row_to_job(claimed) if claimed is not None else None
        except SQLAlchemyError as exc:
            raise PersistenceError(
                f"Failed claiming next durable job: {type(exc).__name__}"
            ) from exc

    def renew_heartbeat(
        self,
        job_id: str,
        *,
        worker_id: str,
        lease_seconds: float = 60.0,
    ) -> bool:
        """Extend lease and heartbeat only if this worker still owns the RUNNING job."""
        now = utc_now()
        lease_until = now + timedelta(seconds=lease_seconds)
        try:
            with self._session_factory() as session, session.begin():
                res = session.execute(
                    update(ControlPlaneJobORM)
                    .where(
                        ControlPlaneJobORM.job_id == job_id,
                        ControlPlaneJobORM.status == "RUNNING",
                        ControlPlaneJobORM.worker_id == worker_id,
                    )
                    .values(heartbeat_at=now, lease_expires_at=lease_until)
                )
                return int(res.rowcount or 0) == 1
        except SQLAlchemyError as exc:
            raise PersistenceError(f"Failed renewing heartbeat for job '{job_id}'.") from exc

    def complete_job(
        self,
        job_id: str,
        *,
        worker_id: str,
        result_payload: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """Mark RUNNING job SUCCEEDED only if owned by ``worker_id``."""
        now = utc_now()
        try:
            with self._session_factory() as session, session.begin():
                res = session.execute(
                    update(ControlPlaneJobORM)
                    .where(
                        ControlPlaneJobORM.job_id == job_id,
                        ControlPlaneJobORM.status == "RUNNING",
                        ControlPlaneJobORM.worker_id == worker_id,
                    )
                    .values(
                        status="SUCCEEDED",
                        result_payload=result_payload,
                        error_code=None,
                        error_message=None,
                        completed_at=now,
                        lease_expires_at=None,
                    )
                )
                if (res.rowcount or 0) == 0:
                    return None
                row = session.get(ControlPlaneJobORM, job_id)
                return _row_to_job(row) if row is not None else None
        except SQLAlchemyError as exc:
            raise PersistenceError(f"Failed completing job '{job_id}'.") from exc

    def fail_or_retry_job(
        self,
        job_id: str,
        *,
        worker_id: str,
        error_code: str,
        error_message: str,
        base_backoff_seconds: float = 1.0,
        max_backoff_seconds: float = 60.0,
    ) -> tuple[dict[str, Any] | None, bool]:
        """Requeue with exponential backoff if attempts remain; otherwise mark FAILED.

        Returns ``(job_dict, retried)``. Returns ``(None, False)`` if ownership was lost.
        """
        now = utc_now()
        try:
            with self._session_factory() as session, session.begin():
                row = session.get(ControlPlaneJobORM, job_id)
                if row is None or row.status != "RUNNING" or row.worker_id != worker_id:
                    return None, False

                if row.attempt_count < row.max_attempts:
                    delay = _backoff_seconds(
                        row.attempt_count,
                        base_backoff_seconds=base_backoff_seconds,
                        max_backoff_seconds=max_backoff_seconds,
                    )
                    row.status = "QUEUED"
                    row.scheduled_at = now + timedelta(seconds=delay)
                    row.worker_id = None
                    row.lease_expires_at = None
                    row.heartbeat_at = None
                    row.error_code = error_code[:128]
                    row.error_message = error_message[:2000]
                    retried = True
                else:
                    row.status = "FAILED"
                    row.completed_at = now
                    row.worker_id = None
                    row.lease_expires_at = None
                    row.error_code = error_code[:128]
                    row.error_message = error_message[:2000]
                    retried = False
                session.flush()
                return _row_to_job(row), retried
        except SQLAlchemyError as exc:
            raise PersistenceError(f"Failed recording error for job '{job_id}'.") from exc

    def recover_expired_leases(
        self,
        *,
        base_backoff_seconds: float = 1.0,
        max_backoff_seconds: float = 60.0,
    ) -> tuple[int, int]:
        """Recover RUNNING jobs whose leases expired; return ``(requeued_count, failed_count)``."""
        now = utc_now()
        requeued = 0
        failed = 0
        try:
            with self._session_factory() as session, session.begin():
                stmt = select(ControlPlaneJobORM).where(
                    ControlPlaneJobORM.status == "RUNNING",
                    ControlPlaneJobORM.lease_expires_at.is_not(None),
                    ControlPlaneJobORM.lease_expires_at < now,
                )
                bind = session.get_bind()
                if bind is not None and bind.dialect.name != "sqlite":
                    stmt = stmt.with_for_update(skip_locked=True)

                expired_rows = session.scalars(stmt).all()
                for row in expired_rows:
                    if row.attempt_count < row.max_attempts:
                        delay = _backoff_seconds(
                            row.attempt_count,
                            base_backoff_seconds=base_backoff_seconds,
                            max_backoff_seconds=max_backoff_seconds,
                        )
                        row.status = "QUEUED"
                        row.scheduled_at = now + timedelta(seconds=delay)
                        row.worker_id = None
                        row.lease_expires_at = None
                        row.heartbeat_at = None
                        row.error_code = "lease_expired"
                        row.error_message = "Worker lease expired; re-queued for retry."
                        requeued += 1
                    else:
                        row.status = "FAILED"
                        row.completed_at = now
                        row.worker_id = None
                        row.lease_expires_at = None
                        row.error_code = "lease_expired"
                        row.error_message = (
                            "Worker lease expired and maximum retry attempts were exhausted."
                        )
                        failed += 1
                if requeued > 0:
                    self._increment_metric_counter(
                        session, "lease_recoveries_total", "requeued", requeued, now
                    )
                if failed > 0:
                    self._increment_metric_counter(
                        session, "lease_recoveries_total", "failed", failed, now
                    )
                session.flush()
            return requeued, failed
        except SQLAlchemyError as exc:
            raise PersistenceError("Failed recovering expired worker leases.") from exc

    @staticmethod
    def _increment_metric_counter(
        session: Session,
        metric_name: str,
        label_key: str,
        delta: int,
        now: Any,
    ) -> None:
        if delta <= 0:
            return
        bind = session.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            from sqlalchemy.dialects.postgresql import insert as pg_insert

            stmt = pg_insert(ControlPlaneJobMetricCounterORM).values(
                metric_name=metric_name,
                label_key=label_key,
                value=int(delta),
                updated_at=now,
            )
            stmt = stmt.on_conflict_do_update(
                index_elements=["metric_name", "label_key"],
                set_={
                    "value": ControlPlaneJobMetricCounterORM.value + stmt.excluded.value,
                    "updated_at": now,
                },
            )
            session.execute(stmt)
            return
        row = session.get(ControlPlaneJobMetricCounterORM, (metric_name, label_key))
        if row is None:
            session.add(
                ControlPlaneJobMetricCounterORM(
                    metric_name=metric_name,
                    label_key=label_key,
                    value=int(delta),
                    updated_at=now,
                )
            )
        else:
            row.value = int(row.value) + int(delta)
            row.updated_at = now

    def mark_running(self, job_id: str, *, worker_id: str = "inline") -> dict[str, Any] | None:
        now = utc_now()
        try:
            with self._session_factory() as session, session.begin():
                row = session.get(ControlPlaneJobORM, job_id)
                if row is None:
                    return None
                row.status = "RUNNING"
                row.worker_id = worker_id
                row.attempt_count = max(1, row.attempt_count + 1)
                row.started_at = row.started_at or now
                row.heartbeat_at = now
                session.flush()
                return _row_to_job(row)
        except SQLAlchemyError as exc:
            raise PersistenceError(f"Failed marking job '{job_id}' RUNNING.") from exc

    def mark_finished(
        self,
        job_id: str,
        *,
        succeeded: bool,
        result_payload: dict[str, Any] | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> dict[str, Any] | None:
        now = utc_now()
        try:
            with self._session_factory() as session, session.begin():
                row = session.get(ControlPlaneJobORM, job_id)
                if row is None:
                    return None
                row.status = "SUCCEEDED" if succeeded else "FAILED"
                row.result_payload = result_payload
                row.error_code = error_code[:128] if error_code else None
                row.error_message = error_message[:2000] if error_message else None
                row.completed_at = now
                row.lease_expires_at = None
                session.flush()
                return _row_to_job(row)
        except SQLAlchemyError as exc:
            raise PersistenceError(f"Failed completing job '{job_id}'.") from exc

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        try:
            with self._session_factory() as session:
                row = session.get(ControlPlaneJobORM, job_id)
                return _row_to_job(row) if row is not None else None
        except SQLAlchemyError as exc:
            raise PersistenceError(f"Failed loading job '{job_id}'.") from exc

    def list_jobs(
        self,
        *,
        resource_id: str | None = None,
        status: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        try:
            with self._session_factory() as session:
                stmt = select(ControlPlaneJobORM)
                if resource_id is not None:
                    stmt = stmt.where(ControlPlaneJobORM.resource_id == resource_id)
                if status is not None:
                    stmt = stmt.where(ControlPlaneJobORM.status == status)
                stmt = stmt.order_by(ControlPlaneJobORM.created_at.desc()).limit(limit)
                rows = session.scalars(stmt).all()
                return [_row_to_job(r) for r in rows]
        except SQLAlchemyError as exc:
            raise PersistenceError("Failed listing jobs.") from exc

    def get_queue_counts(self) -> dict[str, int]:
        """Return counts of jobs grouped by status for observability."""
        counts = {"QUEUED": 0, "RUNNING": 0, "SUCCEEDED": 0, "FAILED": 0}
        try:
            with self._session_factory() as session:
                rows = session.execute(
                    select(
                        ControlPlaneJobORM.status, func.count(ControlPlaneJobORM.job_id)
                    ).group_by(ControlPlaneJobORM.status)
                ).all()
                for st, cnt in rows:
                    if st in counts:
                        counts[str(st)] = int(cnt)
                return counts
        except SQLAlchemyError as exc:
            raise PersistenceError("Failed counting durable jobs.") from exc

    def get_metrics_snapshot(self) -> dict[str, Any]:
        """Compute authoritative cluster-wide job metrics directly from shared DB state."""
        from modelship.control_plane.jobs.metrics import _bound_job_type

        queue_counts = {"QUEUED": 0, "RUNNING": 0, "SUCCEEDED": 0, "FAILED": 0}
        jobs_total: dict[tuple[str, str], int] = {}
        retries_total: dict[str, int] = {}
        lease_recoveries_total: dict[str, int] = {"requeued": 0, "failed": 0}
        queue_wait_sum: dict[str, float] = {}
        queue_wait_count: dict[str, int] = {}
        duration_sum: dict[str, float] = {}
        duration_count: dict[str, int] = {}

        try:
            with self._session_factory() as session:
                bind = session.get_bind()
                is_pg = bind is not None and bind.dialect.name == "postgresql"
                if is_pg:
                    wait_seconds_expr = func.coalesce(
                        func.greatest(
                            0.0,
                            func.extract(
                                "epoch",
                                ControlPlaneJobORM.started_at - ControlPlaneJobORM.scheduled_at,
                            ),
                        ),
                        0.0,
                    )
                    dur_seconds_expr = func.coalesce(
                        func.greatest(
                            0.0,
                            func.extract(
                                "epoch",
                                ControlPlaneJobORM.completed_at - ControlPlaneJobORM.started_at,
                            ),
                        ),
                        0.0,
                    )
                else:
                    wait_raw = (
                        func.julianday(ControlPlaneJobORM.started_at)
                        - func.julianday(ControlPlaneJobORM.scheduled_at)
                    ) * 86400.0
                    wait_seconds_expr = case((wait_raw > 0.0, wait_raw), else_=0.0)
                    dur_raw = (
                        func.julianday(ControlPlaneJobORM.completed_at)
                        - func.julianday(ControlPlaneJobORM.started_at)
                    ) * 86400.0
                    dur_seconds_expr = case((dur_raw > 0.0, dur_raw), else_=0.0)

                has_wait = ControlPlaneJobORM.started_at.is_not(
                    None
                ) & ControlPlaneJobORM.scheduled_at.is_not(None)
                has_dur = ControlPlaneJobORM.started_at.is_not(
                    None
                ) & ControlPlaneJobORM.completed_at.is_not(None)

                agg_rows = session.execute(
                    select(
                        ControlPlaneJobORM.job_type,
                        ControlPlaneJobORM.status,
                        func.count(ControlPlaneJobORM.job_id),
                        func.coalesce(
                            func.sum(
                                case(
                                    (
                                        ControlPlaneJobORM.attempt_count > 1,
                                        ControlPlaneJobORM.attempt_count - 1,
                                    ),
                                    else_=0,
                                )
                            ),
                            0,
                        ),
                        func.sum(case((has_wait, 1), else_=0)),
                        func.coalesce(
                            func.sum(case((has_wait, wait_seconds_expr), else_=0.0)), 0.0
                        ),
                        func.sum(case((has_dur, 1), else_=0)),
                        func.coalesce(func.sum(case((has_dur, dur_seconds_expr), else_=0.0)), 0.0),
                    ).group_by(ControlPlaneJobORM.job_type, ControlPlaneJobORM.status)
                ).all()

                for (
                    job_type,
                    status,
                    job_cnt,
                    retry_cnt,
                    w_cnt,
                    w_sum,
                    d_cnt,
                    d_sum,
                ) in agg_rows:
                    jt = _bound_job_type(str(job_type))
                    st = str(status)
                    cnt_i = int(job_cnt or 0)
                    if st in queue_counts:
                        queue_counts[st] += cnt_i
                    jobs_total[(jt, "enqueued")] = jobs_total.get((jt, "enqueued"), 0) + cnt_i
                    if st == "SUCCEEDED":
                        jobs_total[(jt, "succeeded")] = jobs_total.get((jt, "succeeded"), 0) + cnt_i
                    elif st == "FAILED":
                        jobs_total[(jt, "failed")] = jobs_total.get((jt, "failed"), 0) + cnt_i
                    retries_i = int(retry_cnt or 0)
                    if retries_i > 0:
                        retries_total[jt] = retries_total.get(jt, 0) + retries_i
                        jobs_total[(jt, "retried")] = jobs_total.get((jt, "retried"), 0) + retries_i
                    if w_cnt:
                        queue_wait_sum[jt] = queue_wait_sum.get(jt, 0.0) + float(w_sum or 0.0)
                        queue_wait_count[jt] = queue_wait_count.get(jt, 0) + int(w_cnt)
                    if d_cnt:
                        duration_sum[jt] = duration_sum.get(jt, 0.0) + float(d_sum or 0.0)
                        duration_count[jt] = duration_count.get(jt, 0) + int(d_cnt)

                counter_rows = session.execute(
                    select(
                        ControlPlaneJobMetricCounterORM.label_key,
                        ControlPlaneJobMetricCounterORM.value,
                    ).where(ControlPlaneJobMetricCounterORM.metric_name == "lease_recoveries_total")
                ).all()
                for label_key, val in counter_rows:
                    if label_key in lease_recoveries_total:
                        lease_recoveries_total[str(label_key)] = int(val)

            return {
                "jobs_total": jobs_total,
                "retries_total": retries_total,
                "lease_recoveries_total": lease_recoveries_total,
                "in_flight": queue_counts["RUNNING"],
                "queue_counts": queue_counts,
                "queue_wait_sum": queue_wait_sum,
                "queue_wait_count": queue_wait_count,
                "duration_sum": duration_sum,
                "duration_count": duration_count,
            }
        except SQLAlchemyError as exc:
            raise PersistenceError("Failed computing shared durable job metrics.") from exc
