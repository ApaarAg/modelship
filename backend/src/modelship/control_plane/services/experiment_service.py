"""Experiment, run, and model query service backed by PostgreSQL + ArtifactStore."""

from typing import Any

from modelship.control_plane.pagination import (
    PaginatedResponse,
    PaginationParams,
    build_paginated_response,
)
from modelship.control_plane.repositories.metadata_repo import ControlPlaneMetadataRepository
from modelship.control_plane.services.artifact_store import ArtifactStore
from modelship.exceptions import ResourceNotFoundError


class ExperimentService:
    """Orchestrates listing and inspection of ModelShip experiments, runs, and models."""

    def __init__(
        self,
        *,
        metadata_repo: ControlPlaneMetadataRepository,
        artifact_store: ArtifactStore,
    ) -> None:
        self._repo = metadata_repo
        self._store = artifact_store

    def list_experiments(self, pagination: PaginationParams) -> PaginatedResponse[dict[str, Any]]:
        self._store.sync_runs()
        rows, total = self._repo.list_experiments_summary(
            limit=pagination.limit,
            offset=pagination.offset,
        )
        items = [
            {
                "experiment_id": row["experiment_id"],
                "experiment_name": row["name"],
                "run_count": row["run_count"],
                "latest_run_at": row["latest_run_at"],
            }
            for row in rows
        ]
        return build_paginated_response(
            items=items,
            limit=pagination.limit,
            offset=pagination.offset,
            total=total,
        )

    def get_experiment(self, experiment_id: str) -> dict[str, Any]:
        self._store.sync_runs()
        runs, total = self._repo.list_runs(
            experiment_name=experiment_id,
            sort_order="desc",
            limit=20,
            offset=0,
        )
        if total == 0:
            raise ResourceNotFoundError(
                f"Experiment '{experiment_id}' was not found.",
                details={"experiment_id": experiment_id},
            )
        return {
            "experiment_id": experiment_id,
            "experiment_name": experiment_id,
            "run_count": total,
            "latest_run_at": runs[0]["created_at"] if runs else None,
            "recent_runs": runs,
        }

    def list_experiment_runs(
        self,
        experiment_id: str,
        *,
        architecture: str | None = None,
        status: str | None = None,
        pagination: PaginationParams,
    ) -> PaginatedResponse[dict[str, Any]]:
        self._store.sync_runs()
        rows, total = self._repo.list_runs(
            experiment_name=experiment_id,
            architecture=architecture,
            status=status,
            sort_order=pagination.sort_order,
            limit=pagination.limit,
            offset=pagination.offset,
        )
        return build_paginated_response(
            items=rows,
            limit=pagination.limit,
            offset=pagination.offset,
            total=total,
        )

    def list_runs(
        self,
        *,
        experiment_name: str | None = None,
        architecture: str | None = None,
        status: str | None = None,
        model_id: str | None = None,
        pagination: PaginationParams,
    ) -> PaginatedResponse[dict[str, Any]]:
        self._store.sync_runs()
        rows, total = self._repo.list_runs(
            experiment_name=experiment_name,
            architecture=architecture,
            status=status,
            model_id=model_id,
            sort_order=pagination.sort_order,
            limit=pagination.limit,
            offset=pagination.offset,
        )
        return build_paginated_response(
            items=rows,
            limit=pagination.limit,
            offset=pagination.offset,
            total=total,
        )

    def get_run(self, run_id: str) -> dict[str, Any]:
        self._store.sync_runs()
        row = self._repo.get_run(run_id)
        if row is None:
            raise ResourceNotFoundError(
                f"Training run '{run_id}' was not found.",
                details={"run_id": run_id},
            )
        return row

    def get_run_metrics(self, run_id: str) -> dict[str, Any]:
        row = self.get_run(run_id)
        return {
            "run_id": row["run_id"],
            "experiment_name": row["experiment_name"],
            "architecture": row["architecture"],
            "metrics": row["metrics"],
            "hyperparameters": row["hyperparameters"],
        }

    def get_run_artifacts(self, run_id: str) -> dict[str, Any]:
        row = self.get_run(run_id)
        items = self._store.list_run_artifacts(row["run_id"])
        return {
            "run_id": row["run_id"],
            "artifact_uri": row["artifact_uri"],
            "items": items,
        }

    def list_models(
        self,
        *,
        task: str | None = None,
        framework: str | None = None,
        pagination: PaginationParams,
    ) -> PaginatedResponse[dict[str, Any]]:
        self._store.sync_runs()
        self._store.sync_candidates()
        rows, total = self._repo.list_models(
            task=task,
            framework=framework,
            limit=pagination.limit,
            offset=pagination.offset,
        )
        return build_paginated_response(
            items=rows,
            limit=pagination.limit,
            offset=pagination.offset,
            total=total,
        )

    def get_model(self, model_id: str) -> dict[str, Any]:
        self._store.sync_runs()
        self._store.sync_candidates()
        model = self._repo.get_model(model_id)
        if model is None:
            raise ResourceNotFoundError(
                f"Model '{model_id}' was not found.",
                details={"model_id": model_id},
            )
        runs, _ = self._repo.list_runs(model_id=model_id, sort_order="desc", limit=10, offset=0)
        return {
            **model,
            "recent_runs": runs,
        }
