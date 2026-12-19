"""Candidate packaging, verification, and quality-gate routes."""

from fastapi import APIRouter, Depends, Query, Request, status

from modelship.control_plane.dependencies import enforce_write_rate_limit
from modelship.control_plane.pagination import PaginatedResponse, PaginationParams
from modelship.control_plane.schemas.candidates import (
    CandidateGateReportResponse,
    CandidateItem,
    CandidateVerificationResponse,
    CreateCandidateRequest,
    EvaluateGateRequest,
    JobResponse,
)
from modelship.control_plane.security.authorization import AuthenticatedActor, require_permission
from modelship.control_plane.security.permissions import Permission
from modelship.control_plane.services.candidate_service import CandidateService
from modelship.control_plane.services.factory import get_candidate_service

router = APIRouter(prefix="/v1/candidates", tags=["candidates"])


@router.get("", response_model=PaginatedResponse[CandidateItem])
def list_candidates(
    model_id: str | None = Query(default=None),
    gate_decision: str | None = Query(default=None),
    pagination: PaginationParams = Depends(),  # noqa: B008
    _: AuthenticatedActor = Depends(require_permission(Permission.CANDIDATES_READ)),  # noqa: B008
    service: CandidateService = Depends(get_candidate_service),  # noqa: B008
) -> PaginatedResponse[CandidateItem]:
    return service.list_candidates(  # type: ignore[return-value]
        model_id=model_id,
        gate_decision=gate_decision,
        pagination=pagination,
    )


@router.post(
    "",
    response_model=CandidateItem,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(enforce_write_rate_limit)],
)
def create_candidate(
    request: Request,
    payload: CreateCandidateRequest,
    actor: AuthenticatedActor = Depends(require_permission(Permission.CANDIDATES_CREATE)),  # noqa: B008
    service: CandidateService = Depends(get_candidate_service),  # noqa: B008
) -> CandidateItem:
    record = service.create_candidate(
        payload,
        actor_id=actor.user_id,
        actor_role=actor.role,
        request_id=getattr(request.state, "request_id", ""),
    )
    return CandidateItem.model_validate(record)


@router.get("/{candidate_id}", response_model=CandidateItem)
def get_candidate(
    candidate_id: str,
    _: AuthenticatedActor = Depends(require_permission(Permission.CANDIDATES_READ)),  # noqa: B008
    service: CandidateService = Depends(get_candidate_service),  # noqa: B008
) -> CandidateItem:
    return CandidateItem.model_validate(service.get_candidate(candidate_id))


@router.get("/{candidate_id}/verification", response_model=CandidateVerificationResponse)
def get_candidate_verification(
    candidate_id: str,
    _: AuthenticatedActor = Depends(require_permission(Permission.CANDIDATES_READ)),  # noqa: B008
    service: CandidateService = Depends(get_candidate_service),  # noqa: B008
) -> CandidateVerificationResponse:
    return CandidateVerificationResponse.model_validate(service.get_verification(candidate_id))


@router.get("/{candidate_id}/gate-report", response_model=CandidateGateReportResponse)
def get_candidate_gate_report(
    candidate_id: str,
    _: AuthenticatedActor = Depends(require_permission(Permission.CANDIDATES_READ)),  # noqa: B008
    service: CandidateService = Depends(get_candidate_service),  # noqa: B008
) -> CandidateGateReportResponse:
    return CandidateGateReportResponse.model_validate(service.get_gate_report(candidate_id))


@router.post(
    "/{candidate_id}/evaluate",
    response_model=JobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(enforce_write_rate_limit)],
)
def evaluate_candidate(
    request: Request,
    candidate_id: str,
    payload: EvaluateGateRequest,
    actor: AuthenticatedActor = Depends(require_permission(Permission.CANDIDATES_EVALUATE)),  # noqa: B008
    service: CandidateService = Depends(get_candidate_service),  # noqa: B008
) -> JobResponse:
    job = service.evaluate_gate(
        candidate_id,
        payload,
        actor_id=actor.user_id,
        actor_role=actor.role,
        request_id=getattr(request.state, "request_id", ""),
    )
    return JobResponse.model_validate(job)
