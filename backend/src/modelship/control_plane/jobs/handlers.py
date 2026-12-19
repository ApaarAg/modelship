"""Job handler registry and built-in idempotent durable job handlers."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from modelship.control_plane.jobs.schemas import CandidateGateJobPayload, validate_job_payload
from modelship.control_plane.repositories.audit_repo import AuditLogRepository
from modelship.control_plane.repositories.metadata_repo import ControlPlaneMetadataRepository
from modelship.control_plane.services.artifact_store import ArtifactStore, artifact_uri
from modelship.control_plane.services.audit_service import AuditService
from modelship.exceptions import ContractValidationError
from modelship.gates.config import QualityGateConfig
from modelship.gates.runner import evaluate_candidate_gate

JobHandler = Callable[[dict[str, Any]], dict[str, Any]]


class JobHandlerRegistry:
    """Registry mapping validated ``job_type`` identifiers to idempotent handlers."""

    def __init__(self) -> None:
        self._handlers: dict[str, JobHandler] = {}

    def register(self, job_type: str, handler: JobHandler) -> None:
        self._handlers[job_type] = handler

    def supported_types(self) -> tuple[str, ...]:
        return tuple(sorted(self._handlers.keys()))

    def execute(self, job_type: str, payload: dict[str, Any]) -> dict[str, Any]:
        handler = self._handlers.get(job_type)
        if handler is None:
            raise ContractValidationError(
                f"No registered worker handler for job_type {job_type!r}.",
                details={"job_type": job_type},
            )
        clean_payload = validate_job_payload(job_type, payload)
        return handler(clean_payload)


def build_default_handler_registry(
    *,
    session_factory: sessionmaker[Session],
    artifacts_dir: Path,
    data_dir: Path,
) -> JobHandlerRegistry:
    """Register all built-in durable Control Plane job handlers."""
    registry = JobHandlerRegistry()
    artifacts_root = Path(artifacts_dir)
    data_root = Path(data_dir)

    def _handle_candidate_gate(raw_payload: dict[str, Any]) -> dict[str, Any]:
        parsed = CandidateGateJobPayload.model_validate(raw_payload)
        meta_repo = ControlPlaneMetadataRepository(session_factory)
        store = ArtifactStore(artifacts_dir=artifacts_root, metadata_repo=meta_repo)
        audit = AuditService(AuditLogRepository(session_factory))

        cand_dir = store.resolve_candidate_dir(parsed.candidate_id)
        safe_id = cand_dir.name
        gate_cfg = (
            QualityGateConfig.model_validate(parsed.gate_config)
            if parsed.gate_config
            else QualityGateConfig()
        )
        try:
            gate_report, decision_obj = evaluate_candidate_gate(
                cand_dir,
                gate_config=gate_cfg,
                data_dir=data_root,
                device=parsed.device,
                batch_size=parsed.batch_size,
                num_workers=parsed.num_workers,
                measure_latency=parsed.measure_latency,
            )
            store.index_candidate_dir(cand_dir)
            audit.record(
                actor_id=parsed.actor_id,
                actor_role=parsed.actor_role,
                action="candidate.evaluate_gate",
                resource_type="candidate",
                resource_id=safe_id,
                outcome="SUCCESS",
                request_id=parsed.request_id,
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
        except Exception as exc:
            audit.record(
                actor_id=parsed.actor_id,
                actor_role=parsed.actor_role,
                action="candidate.evaluate_gate",
                resource_type="candidate",
                resource_id=safe_id,
                outcome="FAILED",
                request_id=parsed.request_id,
                reason=str(exc),
            )
            raise

    registry.register("candidate_gate_evaluation", _handle_candidate_gate)
    return registry
