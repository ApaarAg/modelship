"""ONNX export and self-contained deployment package routes."""

from fastapi import APIRouter, Depends, Query, Request, status

from modelship.control_plane.dependencies import enforce_write_rate_limit
from modelship.control_plane.pagination import PaginatedResponse, PaginationParams
from modelship.control_plane.schemas.releases import (
    CreateExportRequest,
    CreatePackageRequest,
    ExportItem,
    PackageItem,
    PackageVerificationResponse,
)
from modelship.control_plane.security.authorization import AuthenticatedActor, require_permission
from modelship.control_plane.security.permissions import Permission
from modelship.control_plane.services.factory import get_release_service
from modelship.control_plane.services.release_service import ReleaseService

router = APIRouter(prefix="/v1", tags=["exports-and-packages"])


@router.get("/exports", response_model=PaginatedResponse[ExportItem])
def list_exports(
    release_id: str | None = Query(default=None),
    pagination: PaginationParams = Depends(),  # noqa: B008
    _: AuthenticatedActor = Depends(require_permission(Permission.EXPORTS_READ)),  # noqa: B008
    service: ReleaseService = Depends(get_release_service),  # noqa: B008
) -> PaginatedResponse[ExportItem]:
    return service.list_exports(  # type: ignore[return-value]
        release_id=release_id,
        pagination=pagination,
    )


@router.post(
    "/exports",
    response_model=ExportItem,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(enforce_write_rate_limit)],
)
def create_export(
    request: Request,
    payload: CreateExportRequest,
    actor: AuthenticatedActor = Depends(require_permission(Permission.EXPORTS_CREATE)),  # noqa: B008
    service: ReleaseService = Depends(get_release_service),  # noqa: B008
) -> ExportItem:
    row = service.create_export(
        payload,
        actor_id=actor.user_id,
        actor_role=actor.role,
        request_id=getattr(request.state, "request_id", ""),
    )
    return ExportItem.model_validate(row)


@router.get("/exports/{export_id}", response_model=ExportItem)
def get_export(
    export_id: str,
    _: AuthenticatedActor = Depends(require_permission(Permission.EXPORTS_READ)),  # noqa: B008
    service: ReleaseService = Depends(get_release_service),  # noqa: B008
) -> ExportItem:
    return ExportItem.model_validate(service.get_export(export_id))


@router.get("/packages", response_model=PaginatedResponse[PackageItem])
def list_packages(
    release_id: str | None = Query(default=None),
    environment: str | None = Query(default=None),
    pagination: PaginationParams = Depends(),  # noqa: B008
    _: AuthenticatedActor = Depends(require_permission(Permission.PACKAGES_READ)),  # noqa: B008
    service: ReleaseService = Depends(get_release_service),  # noqa: B008
) -> PaginatedResponse[PackageItem]:
    return service.list_packages(  # type: ignore[return-value]
        release_id=release_id,
        environment=environment,
        pagination=pagination,
    )


@router.post(
    "/packages",
    response_model=PackageItem,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(enforce_write_rate_limit)],
)
def create_package(
    request: Request,
    payload: CreatePackageRequest,
    actor: AuthenticatedActor = Depends(require_permission(Permission.PACKAGES_CREATE)),  # noqa: B008
    service: ReleaseService = Depends(get_release_service),  # noqa: B008
) -> PackageItem:
    row = service.create_package(
        payload,
        actor_id=actor.user_id,
        actor_role=actor.role,
        request_id=getattr(request.state, "request_id", ""),
    )
    return PackageItem.model_validate(row)


@router.get("/packages/{package_id}", response_model=PackageItem)
def get_package(
    package_id: str,
    _: AuthenticatedActor = Depends(require_permission(Permission.PACKAGES_READ)),  # noqa: B008
    service: ReleaseService = Depends(get_release_service),  # noqa: B008
) -> PackageItem:
    return PackageItem.model_validate(service.get_package(package_id))


@router.post(
    "/packages/{package_id}/verify",
    response_model=PackageVerificationResponse,
    dependencies=[Depends(enforce_write_rate_limit)],
)
def verify_package(
    request: Request,
    package_id: str,
    actor: AuthenticatedActor = Depends(require_permission(Permission.PACKAGES_CREATE)),  # noqa: B008
    service: ReleaseService = Depends(get_release_service),  # noqa: B008
) -> PackageVerificationResponse:
    res = service.verify_package(
        package_id,
        actor_id=actor.user_id,
        actor_role=actor.role,
        request_id=getattr(request.state, "request_id", ""),
    )
    return PackageVerificationResponse.model_validate(res)
