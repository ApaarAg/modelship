"""FastAPI application factory, routes, middleware, and exception handlers."""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from modelship.exceptions import (
    DeploymentPackageError,
    InferenceRuntimeError,
    PersistenceError,
    ServingError,
)
from modelship.logging import configure_logging, get_logger
from modelship.serve.config import ServingSettings
from modelship.serve.runtime import ONNXRuntimeInferenceRuntime
from modelship.serve.schemas import (
    ErrorResponse,
    HealthLiveResponse,
    HealthReadyResponse,
    ModelInfoResponse,
    PredictRequest,
    PredictResponse,
)
from modelship.serve.service import InferenceService, PersistenceAdapter
from modelship.version import __version__

logger = get_logger("modelship.serve.app")


class RequestLimitAndIDMiddleware:
    """ASGI middleware assigning ``request_id`` and enforcing strict max request byte limits."""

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
            req_id = f"req_{uuid.uuid4().hex[:16]}"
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
                    content=ErrorResponse(
                        request_id=req_id,
                        error_code="payload_too_large",
                        message=(
                            "Request exceeds maximum allowed size "
                            f"({self.max_request_bytes} bytes)."
                        ),
                    ).model_dump(mode="python"),
                    headers={"X-Request-ID": req_id},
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
                raw_headers.append((b"x-request-id", req_id.encode("ascii")))
                message["headers"] = raw_headers
            await send(message)

        try:
            await self.app(scope, _bounded_receive, _send_with_request_id)
        except _PayloadTooLargeError as exc:
            resp = JSONResponse(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                content=ErrorResponse(
                    request_id=req_id,
                    error_code="payload_too_large",
                    message=str(exc),
                ).model_dump(mode="python"),
                headers={"X-Request-ID": req_id},
            )
            await resp(scope, receive, send)


class _PayloadTooLargeError(Exception):
    pass


def _request_id(request: Request) -> str:
    return str(getattr(request.state, "request_id", "unknown"))


def _resolve_persistence(settings: ServingSettings) -> PersistenceAdapter | None:
    if not settings.database_url:
        return None
    from modelship.deploy.repository import SQLAlchemyPersistenceAdapter

    return SQLAlchemyPersistenceAdapter(settings.database_url)


def create_app(
    settings: ServingSettings | None = None,
    *,
    runtime: ONNXRuntimeInferenceRuntime | None = None,
    persistence: PersistenceAdapter | None = None,
) -> FastAPI:
    """Create and configure the standalone ModelShip FastAPI inference application."""
    cfg = settings or ServingSettings()
    configure_logging(level=cfg.log_level, log_format=cfg.log_format)

    active_persistence = persistence if persistence is not None else _resolve_persistence(cfg)
    service = InferenceService(cfg, runtime=runtime, persistence=active_persistence)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        service.startup()
        try:
            yield
        finally:
            service.shutdown()

    api = FastAPI(
        title="ModelShip Inference API",
        version=__version__,
        description="Framework-independent ML model serving from verified packages.",
        lifespan=lifespan,
    )
    api.state.inference_service = service
    api.add_middleware(RequestLimitAndIDMiddleware, max_request_bytes=cfg.max_request_bytes)

    @api.exception_handler(RequestValidationError)
    async def _validation_exc_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        _ = exc
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content=ErrorResponse(
                request_id=_request_id(request),
                error_code="validation_error",
                message="Malformed or invalid request payload.",
            ).model_dump(mode="python"),
        )

    @api.exception_handler(ServingError)
    async def _serving_exc_handler(request: Request, exc: ServingError) -> JSONResponse:
        if isinstance(exc, InferenceRuntimeError):
            code = status.HTTP_503_SERVICE_UNAVAILABLE
            err_code = "runtime_unavailable"
        else:
            code = status.HTTP_422_UNPROCESSABLE_CONTENT
            err_code = "invalid_input"
        return JSONResponse(
            status_code=code,
            content=ErrorResponse(
                request_id=_request_id(request),
                error_code=err_code,
                message=exc.message,
            ).model_dump(mode="python"),
        )

    @api.exception_handler(DeploymentPackageError)
    async def _package_exc_handler(request: Request, exc: DeploymentPackageError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=ErrorResponse(
                request_id=_request_id(request),
                error_code="invalid_deployment_package",
                message=exc.message,
            ).model_dump(mode="python"),
        )

    @api.exception_handler(PersistenceError)
    async def _persistence_exc_handler(request: Request, exc: PersistenceError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=ErrorResponse(
                request_id=_request_id(request),
                error_code="persistence_unavailable",
                message=exc.message,
            ).model_dump(mode="python"),
        )

    @api.exception_handler(Exception)
    async def _unhandled_exc_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.error(
            "unhandled_serving_exception",
            extra={"request_id": _request_id(request), "exc_type": type(exc).__name__},
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=ErrorResponse(
                request_id=_request_id(request),
                error_code="internal_error",
                message="An unexpected internal serving error occurred.",
            ).model_dump(mode="python"),
        )

    @api.get("/health/live", response_model=HealthLiveResponse, tags=["health"])
    def health_live() -> HealthLiveResponse:
        return HealthLiveResponse(version=__version__)

    @api.get(
        "/health/ready",
        response_model=HealthReadyResponse,
        responses={503: {"model": HealthReadyResponse}},
        tags=["health"],
    )
    def health_ready() -> JSONResponse:
        readiness = service.get_readiness()
        http_code = status.HTTP_200_OK if readiness.ready else status.HTTP_503_SERVICE_UNAVAILABLE
        return JSONResponse(status_code=http_code, content=readiness.model_dump(mode="python"))

    @api.get("/v1/model", response_model=ModelInfoResponse, tags=["model"])
    def get_model_info() -> ModelInfoResponse:
        return service.get_model_info()

    @api.post("/v1/predict", response_model=PredictResponse, tags=["inference"])
    def predict(payload: PredictRequest, request: Request) -> PredictResponse:
        return service.predict(payload.inputs, request_id=_request_id(request))

    return api


app = create_app()
