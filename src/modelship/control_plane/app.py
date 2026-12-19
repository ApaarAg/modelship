"""FastAPI Control Plane application factory, middleware, and exception mapping."""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from modelship.control_plane.config import ControlPlaneSettings
from modelship.control_plane.dependencies import ControlPlaneState
from modelship.control_plane.routers import (
    audit_router,
    auth_router,
    candidates_router,
    deployments_router,
    experiments_router,
    exports_router,
    health_router,
    jobs_router,
    monitoring_router,
    predictions_router,
    releases_router,
    rollbacks_router,
)
from modelship.control_plane.schemas.common import ControlPlaneErrorResponse
from modelship.exceptions import (
    ArtifactIntegrityError,
    AttestationError,
    AuthenticationError,
    AuthorizationError,
    CandidateError,
    ConfigError,
    ConflictError,
    ContractValidationError,
    ControlPlaneError,
    DataValidationError,
    DeploymentPackageError,
    ExportError,
    InferenceRuntimeError,
    ModelShipError,
    MonitoringError,
    PermissionDeniedError,
    PersistenceError,
    QualityGateError,
    RateLimitError,
    ReleaseError,
    ResourceNotFoundError,
    ServingError,
    SignatureError,
)
from modelship.logging import configure_logging, get_logger
from modelship.version import __version__

logger = get_logger("modelship.control_plane.app")


class ControlPlaneRequestMiddleware:
    """ASGI middleware enforcing body limits and propagating ``X-Request-ID``."""

    def __init__(self, app: ASGIApp, *, max_request_bytes: int) -> None:
        self.app = app
        self.max_request_bytes = max_request_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        req_id = headers.get(b"x-request-id", b"").decode("ascii", errors="ignore").strip()
        if not req_id:
            req_id = f"cpreq_{uuid.uuid4().hex[:16]}"
        scope.setdefault("state", {})
        scope["state"]["request_id"] = req_id

        content_len_raw = headers.get(b"content-length")
        if content_len_raw is not None:
            try:
                content_len = int(content_len_raw.decode("ascii"))
            except ValueError:
                content_len = -1
            if content_len < 0 or content_len > self.max_request_bytes:
                resp = JSONResponse(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    content=ControlPlaneErrorResponse(
                        request_id=req_id,
                        error_code="payload_too_large",
                        message=(
                            "Request exceeds maximum allowed size "
                            f"({self.max_request_bytes} bytes)."
                        ),
                    ).model_dump(mode="python"),
                    headers={
                        "X-Request-ID": req_id,
                        "X-Content-Type-Options": "nosniff",
                        "X-Frame-Options": "DENY",
                        "Referrer-Policy": "no-referrer",
                        "Cache-Control": "no-store",
                    },
                )
                await resp(scope, receive, send)
                return

        total_bytes = 0

        async def _bounded_receive() -> Message:
            nonlocal total_bytes
            message = await receive()
            if message["type"] == "http.request":
                body = message.get("body", b"")
                total_bytes += len(body)
                if total_bytes > self.max_request_bytes:
                    raise _PayloadTooLargeError(
                        "Request body exceeds maximum allowed size "
                        f"({self.max_request_bytes} bytes)."
                    )
            return message

        async def _send_with_request_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                raw_headers = list(message.get("headers", []))
                raw_headers.extend(
                    [
                        (b"x-request-id", req_id.encode("ascii")),
                        (b"x-content-type-options", b"nosniff"),
                        (b"x-frame-options", b"DENY"),
                        (b"referrer-policy", b"no-referrer"),
                        (b"cache-control", b"no-store"),
                    ]
                )
                message["headers"] = raw_headers
            await send(message)

        try:
            await self.app(scope, _bounded_receive, _send_with_request_id)
        except _PayloadTooLargeError as exc:
            resp = JSONResponse(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                content=ControlPlaneErrorResponse(
                    request_id=req_id,
                    error_code="payload_too_large",
                    message=str(exc),
                ).model_dump(mode="python"),
                headers={
                    "X-Request-ID": req_id,
                    "X-Content-Type-Options": "nosniff",
                    "X-Frame-Options": "DENY",
                    "Referrer-Policy": "no-referrer",
                    "Cache-Control": "no-store",
                },
            )
            await resp(scope, receive, send)


class _PayloadTooLargeError(Exception):
    pass


def _request_id(request: Request) -> str:
    return str(getattr(request.state, "request_id", "unknown"))


def _map_modelship_error(exc: ModelShipError) -> tuple[int, str]:
    if isinstance(exc, AuthenticationError):
        return status.HTTP_401_UNAUTHORIZED, "unauthorized"
    if isinstance(exc, (PermissionDeniedError, AuthorizationError)):
        return status.HTTP_403_FORBIDDEN, "forbidden"
    if isinstance(exc, ResourceNotFoundError):
        return status.HTTP_404_NOT_FOUND, "not_found"
    if isinstance(exc, ConflictError):
        return status.HTTP_409_CONFLICT, "conflict"
    if isinstance(exc, RateLimitError):
        return status.HTTP_429_TOO_MANY_REQUESTS, "rate_limit_exceeded"
    if isinstance(exc, (PersistenceError, InferenceRuntimeError)):
        return status.HTTP_503_SERVICE_UNAVAILABLE, "service_unavailable"
    if isinstance(
        exc,
        (
            ConfigError,
            ContractValidationError,
            DataValidationError,
            CandidateError,
            QualityGateError,
            ReleaseError,
            SignatureError,
            AttestationError,
            ExportError,
            DeploymentPackageError,
            ServingError,
            MonitoringError,
            ArtifactIntegrityError,
            ControlPlaneError,
        ),
    ):
        return status.HTTP_422_UNPROCESSABLE_CONTENT, type(exc).__name__
    return status.HTTP_400_BAD_REQUEST, type(exc).__name__


def create_control_plane_app(settings: ControlPlaneSettings | None = None) -> FastAPI:
    """Create and configure the standalone ModelShip Control Plane FastAPI app."""
    cfg = settings or ControlPlaneSettings()
    configure_logging(level=cfg.log_level, log_format=cfg.log_format)

    state = ControlPlaneState(cfg)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        state.startup()
        try:
            yield
        finally:
            state.shutdown()

    api = FastAPI(
        title="ModelShip Control Plane API",
        version=__version__,
        description=(
            "Frontend-facing Control Plane exposing ModelShip lifecycle metadata, "
            "RBAC, release governance, deployment orchestration, and monitoring."
        ),
        lifespan=lifespan,
    )
    api.state.cp_state = state

    if cfg.cors_origins:
        api.add_middleware(
            CORSMiddleware,
            allow_origins=cfg.cors_origins,
            allow_credentials=cfg.cors_allow_credentials,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
            expose_headers=["X-Request-ID"],
        )

    api.add_middleware(
        ControlPlaneRequestMiddleware,
        max_request_bytes=cfg.max_request_bytes,
    )

    @api.exception_handler(RequestValidationError)
    async def _validation_exc_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        _ = exc
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content=ControlPlaneErrorResponse(
                request_id=_request_id(request),
                error_code="validation_error",
                message="Malformed or invalid request payload.",
            ).model_dump(mode="python"),
        )

    @api.exception_handler(ModelShipError)
    async def _modelship_exc_handler(request: Request, exc: ModelShipError) -> JSONResponse:
        http_status, err_code = _map_modelship_error(exc)
        headers = {"WWW-Authenticate": "Bearer"} if http_status == 401 else None
        return JSONResponse(
            status_code=http_status,
            content=ControlPlaneErrorResponse(
                request_id=_request_id(request),
                error_code=err_code,
                message=exc.message,
            ).model_dump(mode="python"),
            headers=headers,
        )

    @api.exception_handler(Exception)
    async def _unhandled_exc_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.error(
            "control_plane_unhandled_exception",
            extra={"request_id": _request_id(request), "exc_type": type(exc).__name__},
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=ControlPlaneErrorResponse(
                request_id=_request_id(request),
                error_code="internal_error",
                message="An unexpected internal control-plane error occurred.",
            ).model_dump(mode="python"),
        )

    api.include_router(health_router)
    api.include_router(auth_router)
    api.include_router(experiments_router)
    api.include_router(candidates_router)
    api.include_router(releases_router)
    api.include_router(exports_router)
    api.include_router(deployments_router)
    api.include_router(predictions_router)
    api.include_router(monitoring_router)
    api.include_router(rollbacks_router)
    api.include_router(jobs_router)
    api.include_router(audit_router)
    return api


app = create_control_plane_app()
