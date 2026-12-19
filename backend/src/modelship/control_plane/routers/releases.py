"""Release, receipt verification, cryptographic signing, and promotion routes."""

from fastapi import APIRouter, Depends, Query, Request, status

from modelship.control_plane.dependencies import enforce_write_rate_limit
from modelship.control_plane.pagination import PaginatedResponse, PaginationParams
from modelship.control_plane.schemas.releases import (
    ApprovalRequestItem,
    CreatePromotionRequestBody,
    CreateReleaseRequest,
    PromoteReleaseRequest,
    PromotionItem,
    ReleaseItem,
    ReleaseReceiptResponse,
    ReleaseVerificationResponse,
    RevokeReleaseRequest,
    SignatureEnvelopeResponse,
    SignReleaseRequest,
)
from modelship.control_plane.security.authorization import AuthenticatedActor, require_permission
from modelship.control_plane.security.permissions import Permission
from modelship.control_plane.services.factory import get_release_service
from modelship.control_plane.services.release_service import ReleaseService

router = APIRouter(prefix="/v1", tags=["releases-and-promotions"])


@router.get("/releases", response_model=PaginatedResponse[ReleaseItem])
def list_releases(
    status_filter: str | None = Query(default=None, alias="status"),
    model_id: str | None = Query(default=None),
    pagination: PaginationParams = Depends(),  # noqa: B008
    _: AuthenticatedActor = Depends(require_permission(Permission.RELEASES_READ)),  # noqa: B008
    service: ReleaseService = Depends(get_release_service),  # noqa: B008
) -> PaginatedResponse[ReleaseItem]:
    return service.list_releases(  # type: ignore[return-value]
        status=status_filter,
        model_id=model_id,
        pagination=pagination,
    )


@router.post(
    "/releases",
    response_model=ReleaseItem,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(enforce_write_rate_limit)],
)
def create_release(
    request: Request,
    payload: CreateReleaseRequest,
    actor: AuthenticatedActor = Depends(require_permission(Permission.RELEASES_CREATE)),  # noqa: B008
    service: ReleaseService = Depends(get_release_service),  # noqa: B008
) -> ReleaseItem:
    row = service.create_release(
        payload,
        actor_id=actor.user_id,
        actor_username=actor.username,
        actor_role=actor.role,
        request_id=getattr(request.state, "request_id", ""),
    )
    return ReleaseItem.model_validate(row)


@router.get("/releases/{release_id}", response_model=ReleaseItem)
def get_release(
    release_id: str,
    _: AuthenticatedActor = Depends(require_permission(Permission.RELEASES_READ)),  # noqa: B008
    service: ReleaseService = Depends(get_release_service),  # noqa: B008
) -> ReleaseItem:
    return ReleaseItem.model_validate(service.get_release(release_id))


@router.get("/releases/{release_id}/receipt", response_model=ReleaseReceiptResponse)
def get_release_receipt(
    release_id: str,
    _: AuthenticatedActor = Depends(require_permission(Permission.RELEASES_READ)),  # noqa: B008
    service: ReleaseService = Depends(get_release_service),  # noqa: B008
) -> ReleaseReceiptResponse:
    return ReleaseReceiptResponse.model_validate(service.get_receipt(release_id))


@router.get("/releases/{release_id}/verification", response_model=ReleaseVerificationResponse)
def get_release_verification(
    release_id: str,
    _: AuthenticatedActor = Depends(require_permission(Permission.RELEASES_READ)),  # noqa: B008
    service: ReleaseService = Depends(get_release_service),  # noqa: B008
) -> ReleaseVerificationResponse:
    return ReleaseVerificationResponse.model_validate(service.get_verification(release_id))


@router.post(
    "/releases/{release_id}/sign",
    response_model=SignatureEnvelopeResponse,
    dependencies=[Depends(enforce_write_rate_limit)],
)
def sign_release(
    request: Request,
    release_id: str,
    payload: SignReleaseRequest,
    actor: AuthenticatedActor = Depends(require_permission(Permission.RELEASES_SIGN)),  # noqa: B008
    service: ReleaseService = Depends(get_release_service),  # noqa: B008
) -> SignatureEnvelopeResponse:
    res = service.sign_release(
        release_id,
        payload,
        actor_id=actor.user_id,
        actor_role=actor.role,
        request_id=getattr(request.state, "request_id", ""),
    )
    return SignatureEnvelopeResponse.model_validate(res)


@router.post(
    "/releases/{release_id}/verify",
    response_model=ReleaseVerificationResponse,
    dependencies=[Depends(enforce_write_rate_limit)],
)
def verify_release(
    request: Request,
    release_id: str,
    actor: AuthenticatedActor = Depends(require_permission(Permission.RELEASES_VERIFY)),  # noqa: B008
    service: ReleaseService = Depends(get_release_service),  # noqa: B008
) -> ReleaseVerificationResponse:
    res = service.verify_release(
        release_id,
        actor_id=actor.user_id,
        actor_role=actor.role,
        request_id=getattr(request.state, "request_id", ""),
    )
    return ReleaseVerificationResponse.model_validate(res)


@router.post(
    "/releases/{release_id}/promotion-requests",
    response_model=ApprovalRequestItem,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(enforce_write_rate_limit)],
)
def create_promotion_request(
    request: Request,
    release_id: str,
    payload: CreatePromotionRequestBody,
    actor: AuthenticatedActor = Depends(require_permission(Permission.RELEASES_CREATE)),  # noqa: B008
    service: ReleaseService = Depends(get_release_service),  # noqa: B008
) -> ApprovalRequestItem:
    row = service.request_promotion(
        release_id,
        payload,
        actor_id=actor.user_id,
        actor_username=actor.username,
        actor_role=actor.role,
        request_id=getattr(request.state, "request_id", ""),
    )
    return ApprovalRequestItem.model_validate(row)


@router.post(
    "/releases/{release_id}/promotions",
    response_model=PromotionItem,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(enforce_write_rate_limit)],
)
def promote_release(
    request: Request,
    release_id: str,
    payload: PromoteReleaseRequest,
    actor: AuthenticatedActor = Depends(require_permission(Permission.RELEASES_PROMOTE)),  # noqa: B008
    service: ReleaseService = Depends(get_release_service),  # noqa: B008
) -> PromotionItem:
    row = service.promote_release(
        release_id,
        payload,
        actor_id=actor.user_id,
        actor_username=actor.username,
        actor_role=actor.role,
        request_id=getattr(request.state, "request_id", ""),
    )
    return PromotionItem.model_validate(row)


@router.post(
    "/releases/{release_id}/revoke",
    response_model=ReleaseItem,
    dependencies=[Depends(enforce_write_rate_limit)],
)
def revoke_release(
    request: Request,
    release_id: str,
    payload: RevokeReleaseRequest,
    actor: AuthenticatedActor = Depends(require_permission(Permission.RELEASES_REVOKE)),  # noqa: B008
    service: ReleaseService = Depends(get_release_service),  # noqa: B008
) -> ReleaseItem:
    row = service.revoke_release(
        release_id,
        payload,
        actor_id=actor.user_id,
        actor_role=actor.role,
        request_id=getattr(request.state, "request_id", ""),
    )
    return ReleaseItem.model_validate(row)


@router.get("/promotion-requests", response_model=PaginatedResponse[ApprovalRequestItem])
def list_promotion_requests(
    status_filter: str | None = Query(default=None, alias="status"),
    release_id: str | None = Query(default=None),
    environment: str | None = Query(default=None),
    pagination: PaginationParams = Depends(),  # noqa: B008
    _: AuthenticatedActor = Depends(require_permission(Permission.RELEASES_READ)),  # noqa: B008
    service: ReleaseService = Depends(get_release_service),  # noqa: B008
) -> PaginatedResponse[ApprovalRequestItem]:
    return service.list_promotion_requests(  # type: ignore[return-value]
        status=status_filter,
        release_id=release_id,
        environment=environment,
        pagination=pagination,
    )


@router.get("/promotions", response_model=PaginatedResponse[PromotionItem])
def list_promotions(
    release_id: str | None = Query(default=None),
    environment: str | None = Query(default=None),
    pagination: PaginationParams = Depends(),  # noqa: B008
    _: AuthenticatedActor = Depends(require_permission(Permission.RELEASES_READ)),  # noqa: B008
    service: ReleaseService = Depends(get_release_service),  # noqa: B008
) -> PaginatedResponse[PromotionItem]:
    return service.list_promotions(  # type: ignore[return-value]
        release_id=release_id,
        environment=environment,
        pagination=pagination,
    )


@router.get("/promotions/{promotion_id}", response_model=PromotionItem)
def get_promotion(
    promotion_id: str,
    _: AuthenticatedActor = Depends(require_permission(Permission.RELEASES_READ)),  # noqa: B008
    service: ReleaseService = Depends(get_release_service),  # noqa: B008
) -> PromotionItem:
    return PromotionItem.model_validate(service.get_promotion(promotion_id))
