"""Factory helpers wiring repositories and services per request."""

from collections.abc import Iterator

from fastapi import Depends

from modelship.control_plane.dependencies import (
    ControlPlaneState,
    get_cp_state,
    require_session_factory,
)
from modelship.control_plane.repositories.approval_repo import ApprovalRequestRepository
from modelship.control_plane.repositories.audit_repo import AuditLogRepository
from modelship.control_plane.repositories.job_repo import JobRepository
from modelship.control_plane.repositories.metadata_repo import ControlPlaneMetadataRepository
from modelship.control_plane.repositories.rollback_repo import RollbackRepository
from modelship.control_plane.services.artifact_store import ArtifactStore
from modelship.control_plane.services.audit_service import AuditService
from modelship.control_plane.services.candidate_service import CandidateService
from modelship.control_plane.services.deployment_service import DeploymentService
from modelship.control_plane.services.experiment_service import ExperimentService
from modelship.control_plane.services.job_service import JobService
from modelship.control_plane.services.monitoring_service import MonitoringService
from modelship.control_plane.services.release_service import ReleaseService
from modelship.control_plane.services.rollback_service import RollbackService
from modelship.deploy.repository import DeploymentRepository
from modelship.receipts.models import AuthorizationPolicy


def build_artifact_store(state: ControlPlaneState) -> ArtifactStore:
    sf = require_session_factory(state)
    return ArtifactStore(
        artifacts_dir=state.artifacts_dir,
        metadata_repo=ControlPlaneMetadataRepository(sf),
    )


def build_audit_service(state: ControlPlaneState) -> AuditService:
    sf = require_session_factory(state)
    return AuditService(AuditLogRepository(sf))


def get_job_service(
    state: ControlPlaneState = Depends(get_cp_state),  # noqa: B008
) -> JobService:
    sf = require_session_factory(state)
    return JobService(job_repo=JobRepository(sf), metrics=state.job_metrics)


def get_experiment_service(
    state: ControlPlaneState = Depends(get_cp_state),  # noqa: B008
) -> ExperimentService:
    sf = require_session_factory(state)
    repo = ControlPlaneMetadataRepository(sf)
    store = ArtifactStore(artifacts_dir=state.artifacts_dir, metadata_repo=repo)
    return ExperimentService(metadata_repo=repo, artifact_store=store)


def get_candidate_service(
    state: ControlPlaneState = Depends(get_cp_state),  # noqa: B008
) -> CandidateService:
    sf = require_session_factory(state)
    repo = ControlPlaneMetadataRepository(sf)
    store = ArtifactStore(artifacts_dir=state.artifacts_dir, metadata_repo=repo)
    jobs = JobService(job_repo=JobRepository(sf), metrics=state.job_metrics)
    audit = AuditService(AuditLogRepository(sf))
    return CandidateService(
        metadata_repo=repo,
        artifact_store=store,
        job_service=jobs,
        audit_service=audit,
        data_dir=state.data_dir,
    )


def _server_auth_policy(state: ControlPlaneState) -> AuthorizationPolicy:
    mode = state.settings.authorization_policy_mode
    distinct = state.settings.require_distinct_approver if mode == "team" else False
    return AuthorizationPolicy(mode=mode, require_distinct_approver=distinct)


def get_release_service(
    state: ControlPlaneState = Depends(get_cp_state),  # noqa: B008
) -> ReleaseService:
    sf = require_session_factory(state)
    repo = ControlPlaneMetadataRepository(sf)
    store = ArtifactStore(artifacts_dir=state.artifacts_dir, metadata_repo=repo)
    audit = AuditService(AuditLogRepository(sf))
    return ReleaseService(
        metadata_repo=repo,
        artifact_store=store,
        audit_service=audit,
        keys_dir=state.keys_dir,
        trust_policy_path=state.trust_policy_path,
        deployment_repo=DeploymentRepository(sf),
        approval_repo=ApprovalRequestRepository(sf),
        authorization_policy=_server_auth_policy(state),
        approval_ttl_seconds=state.settings.approval_request_ttl_seconds,
    )


def get_deployment_service(
    state: ControlPlaneState = Depends(get_cp_state),  # noqa: B008
) -> DeploymentService:
    sf = require_session_factory(state)
    repo = ControlPlaneMetadataRepository(sf)
    store = ArtifactStore(artifacts_dir=state.artifacts_dir, metadata_repo=repo)
    audit = AuditService(AuditLogRepository(sf))
    assert state.database_url is not None
    return DeploymentService(
        session_factory=sf,
        database_url=state.database_url,
        artifact_store=store,
        audit_service=audit,
        keys_dir=state.keys_dir,
        trust_policy_path=state.trust_policy_path,
        runtime_controller=state.runtime_controller,
    )


def get_monitoring_service(
    state: ControlPlaneState = Depends(get_cp_state),  # noqa: B008
) -> Iterator[MonitoringService]:
    sf = require_session_factory(state)
    audit = AuditService(AuditLogRepository(sf))
    assert state.database_url is not None
    service = MonitoringService(
        database_url=state.database_url,
        audit_service=audit,
    )
    try:
        yield service
    finally:
        service.close()


def get_rollback_service(
    state: ControlPlaneState = Depends(get_cp_state),  # noqa: B008
) -> RollbackService:
    sf = require_session_factory(state)
    repo = ControlPlaneMetadataRepository(sf)
    store = ArtifactStore(artifacts_dir=state.artifacts_dir, metadata_repo=repo)
    audit = AuditService(AuditLogRepository(sf))
    assert state.database_url is not None
    return RollbackService(
        rollback_repo=RollbackRepository(sf),
        metadata_repo=repo,
        deployment_repo=DeploymentRepository(sf),
        artifact_store=store,
        audit_service=audit,
        database_url=state.database_url,
        keys_dir=state.keys_dir,
        trust_policy_path=state.trust_policy_path,
        rollback_lock=state.rollback_lock,
        runtime_controller=state.runtime_controller,
        approval_repo=ApprovalRequestRepository(sf),
        authorization_policy=_server_auth_policy(state),
        approval_ttl_seconds=state.settings.approval_request_ttl_seconds,
    )
