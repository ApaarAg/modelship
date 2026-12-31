"""Durable Control Plane job orchestration service backed by PostgreSQL."""

from collections.abc import Callable
from typing import Any

from modelship.control_plane.jobs.metrics import JobMetricsRegistry
from modelship.control_plane.repositories.job_repo import JobRepository
from modelship.exceptions import ResourceNotFoundError


class JobService:
    """Enqueues durable background tasks and queries persistent job status."""

    def __init__(
        self,
        *,
        job_repo: JobRepository,
        metrics: JobMetricsRegistry | None = None,
    ) -> None:
        self._job_repo = job_repo
        self._metrics = metrics

    def enqueue(
        self,
        *,
        job_type: str,
        resource_id: str,
        actor_id: str,
        payload: dict[str, Any],
        max_attempts: int = 3,
        idempotency_key: str | None = None,
        reject_if_active: bool = False,
    ) -> dict[str, Any]:
        """Persist a validated ``QUEUED`` job row for asynchronous worker execution."""
        job = self._job_repo.create_job(
            job_type=job_type,
            resource_id=resource_id,
            actor_id=actor_id,
            payload=payload,
            max_attempts=max_attempts,
            idempotency_key=idempotency_key,
            reject_if_active=reject_if_active,
            validate_payload=True,
        )
        if self._metrics is not None:
            self._metrics.record_enqueued(job_type)
        return job

    def run_inline(
        self,
        *,
        job_type: str,
        resource_id: str,
        actor_id: str,
        payload: dict[str, Any],
        task: Callable[[], dict[str, Any]],
        reject_if_active: bool = False,
    ) -> dict[str, Any]:
        """Run a job synchronously in-process while persisting full job status history."""
        job = self._job_repo.create_job(
            job_type=job_type,
            resource_id=resource_id,
            actor_id=actor_id,
            payload=payload,
            max_attempts=1,
            reject_if_active=reject_if_active,
            validate_payload=True,
        )
        job_id = str(job["job_id"])
        self._job_repo.mark_running(job_id, worker_id="inline")
        try:
            result = task()
        except Exception as exc:
            self._job_repo.mark_finished(
                job_id,
                succeeded=False,
                error_code=type(exc).__name__,
                error_message=f"{type(exc).__name__}: {exc}",
            )
            raise
        finished = self._job_repo.mark_finished(job_id, succeeded=True, result_payload=result)
        return finished or job

    def get_job(self, job_id: str) -> dict[str, Any]:
        job = self._job_repo.get_job(job_id)
        if job is None:
            raise ResourceNotFoundError(
                f"Background job '{job_id}' was not found.",
                details={"job_id": job_id},
            )
        return job

    def list_jobs(
        self,
        *,
        resource_id: str | None = None,
        status: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        return self._job_repo.list_jobs(resource_id=resource_id, status=status, limit=limit)

    def get_queue_counts(self) -> dict[str, int]:
        return self._job_repo.get_queue_counts()

    def get_metrics_snapshot(self) -> dict[str, Any]:
        return self._job_repo.get_metrics_snapshot()
