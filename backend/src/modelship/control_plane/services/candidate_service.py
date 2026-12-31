"""Candidate packaging, verification, and quality-gate evaluation orchestration."""

from pathlib import Path
from typing import Any

from modelship.candidate.packager import create_candidate_from_run
from modelship.candidate.verifier import verify_candidate
from modelship.contracts import DatasetMetadata, ModelMetadata, PreprocessSpec
from modelship.control_plane.jobs.schemas import CandidateGateJobPayload
from modelship.control_plane.pagination import (
    PaginatedResponse,
    PaginationParams,
    build_paginated_response,
)
from modelship.control_plane.repositories.metadata_repo import ControlPlaneMetadataRepository
from modelship.control_plane.schemas.candidates import (
    CreateCandidateRequest,
    EvaluateGateRequest,
)
from modelship.control_plane.services.artifact_store import (
    ArtifactStore,
    artifact_uri,
    validate_safe_id,
)
from modelship.control_plane.services.audit_service import AuditService
from modelship.control_plane.services.job_service import JobService
from modelship.exceptions import ConflictError, ResourceNotFoundError
from modelship.gates.config import QualityGateConfig
from modelship.gates.runner import evaluate_candidate_gate


class CandidateService:
    """Orchestrates candidate creation, integrity verification, and gate evaluation."""

    def __init__(
        self,
        *,
        metadata_repo: ControlPlaneMetadataRepository,
        artifact_store: ArtifactStore,
        job_service: JobService,
        audit_service: AuditService,
        data_dir: Path,
    ) -> None:
        self._repo = metadata_repo
        self._store = artifact_store
        self._jobs = job_service
        self._audit = audit_service
        self._data_dir = Path(data_dir)

    def list_candidates(
        self,
        *,
        model_id: str | None = None,
        gate_decision: str | None = None,
        pagination: PaginationParams,
    ) -> PaginatedResponse[dict[str, Any]]:
        self._store.sync_candidates()
        rows, total = self._repo.list_candidates(
            model_id=model_id,
            gate_decision=gate_decision,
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

    def get_candidate(self, candidate_id: str) -> dict[str, Any]:
        safe_id = validate_safe_id(candidate_id, label="candidate_id")
        self._store.sync_candidates()
        row = self._repo.get_candidate(safe_id)
        if row is None:
            raise ResourceNotFoundError(
                f"Candidate '{safe_id}' was not found.",
                details={"candidate_id": safe_id},
            )
        return row

    def create_candidate(
        self,
        payload: CreateCandidateRequest,
        *,
        actor_id: str,
        actor_role: str,
        request_id: str,
    ) -> dict[str, Any]:
        self._store.sync_runs()
        run_dir = self._store.resolve_run_dir(payload.run_id)
        safe_candidate_id = (
            validate_safe_id(payload.candidate_id, label="candidate_id")
            if payload.candidate_id is not None
            else None
        )
        if safe_candidate_id and self._repo.get_candidate(safe_candidate_id) is not None:
            raise ConflictError(
                f"Candidate '{safe_candidate_id}' already exists.",
                details={"candidate_id": safe_candidate_id},
            )

        mm = (
            ModelMetadata.model_validate(payload.model_metadata) if payload.model_metadata else None
        )
        dm = (
            DatasetMetadata.model_validate(payload.dataset_metadata)
            if payload.dataset_metadata
            else None
        )
        pp = (
            PreprocessSpec.model_validate(payload.preprocess_spec)
            if payload.preprocess_spec
            else None
        )

        cand_dir = create_candidate_from_run(
            run_dir,
            candidate_id=safe_candidate_id,
            model_version=payload.model_version,
            output_dir=self._store.candidates_root,
            preprocess_spec=pp,
            model_metadata=mm,
            dataset_metadata=dm,
            checkpoint_which=payload.checkpoint_which,
        )
        verify_candidate(cand_dir, write_report=True)
        record = self._store.index_candidate_dir(cand_dir)
        if record is None:
            raise ResourceNotFoundError("Packaged candidate could not be indexed.")

        self._audit.record(
            actor_id=actor_id,
            actor_role=actor_role,
            action="candidate.create",
            resource_type="candidate",
            resource_id=record["candidate_id"],
            outcome="SUCCESS",
            request_id=request_id,
            details={"run_id": payload.run_id, "artifact_uri": record["artifact_uri"]},
        )
        return record

    def get_verification(self, candidate_id: str) -> dict[str, Any]:
        cand_dir = self._store.resolve_candidate_dir(candidate_id)
        if not (cand_dir / "verification_report.json").is_file():
            verify_candidate(cand_dir, write_report=True)
        record = self._store.index_candidate_dir(cand_dir)
        if record is None:
            raise ResourceNotFoundError(
                f"Candidate '{candidate_id}' was not found.",
                details={"candidate_id": candidate_id},
            )
        return {
            "candidate_id": record["candidate_id"],
            "artifact_uri": record["artifact_uri"],
            "verification_passed": record["verification_passed"],
            "report": record["verification_payload"],
        }

    def get_gate_report(self, candidate_id: str) -> dict[str, Any]:
        record = self.get_candidate(candidate_id)
        return {
            "candidate_id": record["candidate_id"],
            "artifact_uri": record["artifact_uri"],
            "gate_decision": record["gate_decision"],
            "report": record["gate_report_payload"],
        }

    def evaluate_gate(
        self,
        candidate_id: str,
        payload: EvaluateGateRequest,
        *,
        actor_id: str,
        actor_role: str,
        request_id: str,
    ) -> dict[str, Any]:
        cand_dir = self._store.resolve_candidate_dir(candidate_id)
        safe_id = cand_dir.name
        gate_cfg = payload.gate_config or QualityGateConfig()

        def _execute() -> dict[str, Any]:
            gate_report, decision_obj = evaluate_candidate_gate(
                cand_dir,
                gate_config=gate_cfg,
                data_dir=self._data_dir,
                device=payload.device,
                batch_size=payload.batch_size,
                num_workers=payload.num_workers,
                measure_latency=payload.measure_latency,
            )
            self._store.index_candidate_dir(cand_dir)
            self._audit.record(
                actor_id=actor_id,
                actor_role=actor_role,
                action="candidate.evaluate_gate",
                resource_type="candidate",
                resource_id=safe_id,
                outcome="SUCCESS",
                request_id=request_id,
                details={
                    "decision": decision_obj.decision,
                    "artifact_uri": artifact_uri("candidates", safe_id),
                },
            )
            return {
                "candidate_id": safe_id,
                "decision": decision_obj.decision,
                "gate_report": gate_report.model_dump(mode="json"),
                "quality_decision": decision_obj.model_dump(mode="json"),
            }

        job_payload = CandidateGateJobPayload(
            candidate_id=safe_id,
            gate_config=gate_cfg.model_dump(mode="json"),
            device=payload.device,
            batch_size=payload.batch_size,
            num_workers=payload.num_workers,
            measure_latency=payload.measure_latency,
            actor_id=actor_id,
            actor_role=actor_role,
            request_id=request_id,
        ).model_dump(mode="json")

        if not payload.async_mode:
            try:
                return self._jobs.run_inline(
                    job_type="candidate_gate_evaluation",
                    resource_id=safe_id,
                    actor_id=actor_id,
                    payload=job_payload,
                    task=_execute,
                    reject_if_active=True,
                )
            except Exception as exc:
                self._audit.record(
                    actor_id=actor_id,
                    actor_role=actor_role,
                    action="candidate.evaluate_gate",
                    resource_type="candidate",
                    resource_id=safe_id,
                    outcome="FAILED",
                    request_id=request_id,
                    reason=str(exc),
                )
                raise

        return self._jobs.enqueue(
            job_type="candidate_gate_evaluation",
            resource_id=safe_id,
            actor_id=actor_id,
            payload=job_payload,
            reject_if_active=True,
        )
