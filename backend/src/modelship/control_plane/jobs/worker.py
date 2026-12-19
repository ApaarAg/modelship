"""Independent PostgreSQL-backed durable job worker with leases, heartbeats, and retries."""

from __future__ import annotations

import socket
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from modelship.control_plane.jobs.handlers import JobHandlerRegistry
from modelship.control_plane.jobs.metrics import JobMetricsRegistry
from modelship.control_plane.repositories.job_repo import JobRepository
from modelship.logging import get_logger

logger = get_logger("modelship.control_plane.worker")


@dataclass(frozen=True, slots=True)
class WorkerConfig:
    """Configuration for an independent durable job worker process."""

    worker_id: str = ""
    concurrency: int = 2
    poll_interval_seconds: float = 0.5
    lease_duration_seconds: float = 60.0
    heartbeat_interval_seconds: float = 15.0
    lease_recovery_interval_seconds: float = 15.0
    base_backoff_seconds: float = 2.0
    max_backoff_seconds: float = 60.0
    shutdown_timeout_seconds: float = 15.0
    job_types: tuple[str, ...] | None = None

    def resolved_worker_id(self) -> str:
        if self.worker_id.strip():
            return self.worker_id.strip()
        return f"worker-{socket.gethostname()}-{uuid.uuid4().hex[:6]}"


def _parse_iso(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


class JobWorker:
    """Executes queued durable jobs with heartbeats, lease recovery, and retries."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        registry: JobHandlerRegistry,
        config: WorkerConfig | None = None,
        metrics: JobMetricsRegistry | None = None,
    ) -> None:
        self._sf = session_factory
        self._repo = JobRepository(session_factory)
        self._registry = registry
        self._config = config or WorkerConfig()
        self.worker_id = self._config.resolved_worker_id()
        self.metrics = metrics or JobMetricsRegistry()
        self._stop_event = threading.Event()
        self._threads: list[threading.Thread] = []

    def request_stop(self) -> None:
        """Signal worker loops to stop claiming new jobs cleanly."""
        self._stop_event.set()

    @property
    def stop_requested(self) -> bool:
        return self._stop_event.is_set()

    def recover_leases_once(self) -> tuple[int, int]:
        """Recover expired RUNNING leases; return ``(requeued, failed)``."""
        requeued, failed = self._repo.recover_expired_leases(
            base_backoff_seconds=self._config.base_backoff_seconds,
            max_backoff_seconds=self._config.max_backoff_seconds,
        )
        if requeued or failed:
            self.metrics.record_lease_recoveries(requeued=requeued, failed=failed)
            logger.info(
                "worker_recovered_expired_leases",
                extra={"worker_id": self.worker_id, "requeued": requeued, "failed": failed},
            )
        return requeued, failed

    def _execute_claimed_job(self, job: dict[str, Any]) -> None:
        job_id = str(job["job_id"])
        job_type = str(job["job_type"])
        payload = dict(job.get("payload") or {})

        sched_dt = _parse_iso(job.get("scheduled_at")) or _parse_iso(job.get("created_at"))
        wait_secs = (
            max(0.0, (datetime.now(tz=UTC) - sched_dt).total_seconds())
            if sched_dt is not None
            else 0.0
        )
        self.metrics.record_started(job_type, queue_wait_seconds=wait_secs)

        hb_stop = threading.Event()

        def _heartbeat_loop() -> None:
            interval = max(0.05, float(self._config.heartbeat_interval_seconds))
            while not hb_stop.wait(interval):
                try:
                    still_owned = self._repo.renew_heartbeat(
                        job_id,
                        worker_id=self.worker_id,
                        lease_seconds=self._config.lease_duration_seconds,
                    )
                    if not still_owned:
                        logger.warning(
                            "worker_lost_job_lease",
                            extra={"worker_id": self.worker_id, "job_id": job_id},
                        )
                        return
                except Exception as exc:
                    logger.warning(
                        "worker_heartbeat_error",
                        extra={
                            "worker_id": self.worker_id,
                            "job_id": job_id,
                            "exc_type": type(exc).__name__,
                        },
                    )

        hb_thread = threading.Thread(
            target=_heartbeat_loop,
            name=f"hb-{job_id[:10]}",
            daemon=True,
        )
        hb_thread.start()
        t0 = time.monotonic()
        try:
            # Execute handler outside any open DB transaction.
            result = self._registry.execute(job_type, payload)
        except Exception as exc:
            duration = time.monotonic() - t0
            hb_stop.set()
            hb_thread.join(timeout=2.0)
            updated, retried = self._repo.fail_or_retry_job(
                job_id,
                worker_id=self.worker_id,
                error_code=type(exc).__name__,
                error_message=f"{type(exc).__name__}: {exc}",
                base_backoff_seconds=self._config.base_backoff_seconds,
                max_backoff_seconds=self._config.max_backoff_seconds,
            )
            outcome = "retried" if retried else "failed"
            self.metrics.record_finished(job_type, outcome=outcome, duration_seconds=duration)
            if updated is None:
                logger.warning(
                    "worker_completion_skipped_lease_lost",
                    extra={"worker_id": self.worker_id, "job_id": job_id},
                )
            return

        duration = time.monotonic() - t0
        hb_stop.set()
        hb_thread.join(timeout=2.0)
        completed = self._repo.complete_job(
            job_id,
            worker_id=self.worker_id,
            result_payload=result,
        )
        self.metrics.record_finished(job_type, outcome="succeeded", duration_seconds=duration)
        if completed is None:
            logger.warning(
                "worker_completion_skipped_lease_lost",
                extra={"worker_id": self.worker_id, "job_id": job_id},
            )

    def run_once(self) -> int:
        """Recover expired leases and execute up to ``concurrency`` queued jobs once."""
        self.recover_leases_once()
        claimed: list[dict[str, Any]] = []
        supported = self._config.job_types or self._registry.supported_types()
        for _ in range(max(1, self._config.concurrency)):
            if self._stop_event.is_set():
                break
            job = self._repo.claim_next_job(
                worker_id=self.worker_id,
                lease_seconds=self._config.lease_duration_seconds,
                job_types=supported or None,
            )
            if job is None:
                break
            claimed.append(job)

        if not claimed:
            self.metrics.update_queue_counts(self._repo.get_queue_counts())
            return 0

        if len(claimed) == 1:
            self._execute_claimed_job(claimed[0])
        else:
            threads = [
                threading.Thread(
                    target=self._execute_claimed_job,
                    args=(job,),
                    name=f"job-{job['job_id'][:10]}",
                )
                for job in claimed
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

        self.metrics.update_queue_counts(self._repo.get_queue_counts())
        return len(claimed)

    def _worker_loop(self, slot_idx: int) -> None:
        supported = self._config.job_types or self._registry.supported_types()
        poll = max(0.02, float(self._config.poll_interval_seconds))
        while not self._stop_event.is_set():
            try:
                job = self._repo.claim_next_job(
                    worker_id=self.worker_id,
                    lease_seconds=self._config.lease_duration_seconds,
                    job_types=supported or None,
                )
            except Exception as exc:
                logger.warning(
                    "worker_claim_error",
                    extra={
                        "worker_id": self.worker_id,
                        "slot": slot_idx,
                        "exc_type": type(exc).__name__,
                    },
                )
                self._stop_event.wait(poll)
                continue

            if job is None:
                self._stop_event.wait(poll)
                continue

            self._execute_claimed_job(job)

    def _recovery_loop(self) -> None:
        interval = max(0.1, float(self._config.lease_recovery_interval_seconds))
        while not self._stop_event.wait(interval):
            try:
                self.recover_leases_once()
                self.metrics.update_queue_counts(self._repo.get_queue_counts())
            except Exception as exc:
                logger.warning(
                    "worker_recovery_loop_error",
                    extra={"worker_id": self.worker_id, "exc_type": type(exc).__name__},
                )

    def run_forever(self) -> None:
        """Start worker slots and lease-recovery loop until ``request_stop()`` is called."""
        try:
            self.recover_leases_once()
        except Exception as exc:
            logger.warning(
                "worker_startup_recovery_error",
                extra={"worker_id": self.worker_id, "exc_type": type(exc).__name__},
            )
        threads: list[threading.Thread] = [
            threading.Thread(
                target=self._worker_loop,
                args=(idx,),
                name=f"{self.worker_id}-slot-{idx}",
            )
            for idx in range(max(1, self._config.concurrency))
        ]
        threads.append(
            threading.Thread(
                target=self._recovery_loop,
                name=f"{self.worker_id}-recovery",
                daemon=True,
            )
        )
        self._threads = threads
        for t in threads:
            t.start()

        try:
            while not self._stop_event.is_set():
                self._stop_event.wait(0.5)
        finally:
            self.request_stop()
            deadline = time.monotonic() + float(self._config.shutdown_timeout_seconds)
            for t in threads:
                remaining = max(0.05, deadline - time.monotonic())
                t.join(timeout=remaining)
