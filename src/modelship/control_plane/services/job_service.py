"""Lightweight background job manager backed by ``ThreadPoolExecutor`` and PostgreSQL."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from modelship.control_plane.repositories.job_repo import JobRepository
from modelship.exceptions import ResourceNotFoundError


class JobService:
    """Dispatches long-running Control Plane tasks and records durable status."""

    def __init__(
        self,
        *,
        job_repo: JobRepository,
        executor: ThreadPoolExecutor | None,
    ) -> None:
        self._job_repo = job_repo
        self._executor = executor

    def submit(
        self,
        *,
        job_type: str,
        resource_id: str,
        actor_id: str,
        task: Callable[[], dict[str, Any]],
        reject_if_active: bool = False,
    ) -> dict[str, Any]:
        """Create a ``QUEUED`` job row and run ``task`` asynchronously (or inline if no pool)."""
        job = self._job_repo.create_job(
            job_type=job_type,
            resource_id=resource_id,
            actor_id=actor_id,
            reject_if_active=reject_if_active,
        )
        job_id = str(job["job_id"])

        def _runner() -> None:
            self._job_repo.mark_running(job_id)
            try:
                result = task()
                self._job_repo.mark_finished(job_id, succeeded=True, result_payload=result)
            except Exception as exc:
                self._job_repo.mark_finished(
                    job_id,
                    succeeded=False,
                    error_message=f"{type(exc).__name__}: {exc}",
                )

        if self._executor is not None:
            self._executor.submit(_runner)
            return job
        _runner()
        updated = self._job_repo.get_job(job_id)
        return updated or job

    def run_inline(
        self,
        *,
        job_type: str,
        resource_id: str,
        actor_id: str,
        task: Callable[[], dict[str, Any]],
        reject_if_active: bool = False,
    ) -> dict[str, Any]:
        """Run a job synchronously in-process while persisting full job status history."""
        job = self._job_repo.create_job(
            job_type=job_type,
            resource_id=resource_id,
            actor_id=actor_id,
            reject_if_active=reject_if_active,
        )
        job_id = str(job["job_id"])
        self._job_repo.mark_running(job_id)
        try:
            result = task()
        except Exception as exc:
            self._job_repo.mark_finished(
                job_id,
                succeeded=False,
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
