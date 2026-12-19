"""FastAPI application factory, routes, middleware, and exception handlers."""

import secrets
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from modelship.exceptions import (
    DeploymentPackageError,
    InferenceRuntimeError,
    PersistenceError,
    ServingError,
)
from modelship.logging import configure_logging, get_logger
from modelship.monitor.metrics import (
    PROMETHEUS_CONTENT_TYPE,
    MetricsRegistry,
    normalize_path_template,
)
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
    """ASGI middleware assigning ``request_id``, enforcing body limits, and counting errors."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        max_request_bytes: int | Callable[[], int],
        metrics_registry: MetricsRegistry | None = None,
        enable_metrics: bool = True,
    ) -> None:
        self.app = app
        self.max_request_bytes = max_request_bytes
        self.metrics_registry = metrics_registry
        self.enable_metrics = enable_metrics

    def _current_max_request_bytes(self) -> int:
        if callable(self.max_request_bytes):
            return int(self.max_request_bytes())
        return int(self.max_request_bytes)

    def _record_http_error(self, scope: Scope, status_code: int) -> None:
        if not self.enable_metrics or self.metrics_registry is None or status_code < 400:
            return
        route = scope.get("route")
        route_path = getattr(route, "path", None) if route is not None else None
        raw_path = route_path if isinstance(route_path, str) else scope.get("path", "")
        # Only track matched FastAPI route templates or explicit known endpoints (bounded labels)
        tmpl = normalize_path_template(raw_path if route_path else None)
        if status_code == status.HTTP_413_CONTENT_TOO_LARGE and isinstance(raw_path, str):
            tmpl = normalize_path_template(raw_path)
        self.metrics_registry.record_http_error(
            method=str(scope.get("method", "GET")),
            path_template=tmpl,
            status_code=status_code,
        )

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

        max_bytes = self._current_max_request_bytes()
        content_len_raw = headers.get(b"content-length")
        if content_len_raw is not None:
            try:
                content_len = int(content_len_raw.decode("ascii"))
            except ValueError:
                content_len = -1
            if content_len < 0 or content_len > max_bytes:
                self._record_http_error(scope, status.HTTP_413_CONTENT_TOO_LARGE)
                resp = JSONResponse(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    content=ErrorResponse(
                        request_id=req_id,
                        error_code="payload_too_large",
                        message=f"Request exceeds maximum allowed size ({max_bytes} bytes).",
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
                if total_bytes > max_bytes:
                    raise _PayloadTooLargeError(
                        f"Request body exceeds maximum allowed size ({max_bytes} bytes)."
                    )
            return message

        async def _send_with_request_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                resp_status = int(message.get("status", 200))
                if resp_status >= 400:
                    self._record_http_error(scope, resp_status)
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
            self._record_http_error(scope, status.HTTP_413_CONTENT_TOO_LARGE)
            resp = JSONResponse(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                content=ErrorResponse(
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


def _resolve_persistence(settings: ServingSettings) -> PersistenceAdapter | None:
    if not settings.database_url:
        return None
    from modelship.deploy.repository import SQLAlchemyPersistenceAdapter

    return SQLAlchemyPersistenceAdapter(settings.database_url)


def _check_monitoring_auth(request: Request, expected_token: str | None) -> JSONResponse | None:
    """Enforce optional constant-time monitoring bearer/header authentication."""
    if expected_token is None:
        return None
    auth_header = request.headers.get("authorization", "")
    supplied = ""
    if auth_header.lower().startswith("bearer "):
        supplied = auth_header[7:].strip()
    if not supplied:
        supplied = request.headers.get("x-modelship-monitoring-token", "").strip()
    if not supplied or not secrets.compare_digest(
        supplied.encode("utf-8"), expected_token.encode("utf-8")
    ):
        return JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content=ErrorResponse(
                request_id=_request_id(request),
                error_code="unauthorized",
                message="Valid monitoring credentials are required.",
            ).model_dump(mode="python"),
            headers={"WWW-Authenticate": "Bearer"},
        )
    return None


def create_app(
    settings: ServingSettings | None = None,
    *,
    runtime: ONNXRuntimeInferenceRuntime | None = None,
    persistence: PersistenceAdapter | None = None,
    metrics_registry: MetricsRegistry | None = None,
) -> FastAPI:
    """Create and configure the standalone ModelShip FastAPI inference application."""
    cfg = settings or ServingSettings()
    configure_logging(level=cfg.log_level, log_format=cfg.log_format)

    active_persistence = persistence if persistence is not None else _resolve_persistence(cfg)
    service = InferenceService(
        cfg,
        runtime=runtime,
        persistence=active_persistence,
        metrics_registry=metrics_registry,
    )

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
    api.state.metrics_registry = service.metrics_registry
    if cfg.cors_origins:
        api.add_middleware(
            CORSMiddleware,
            allow_origins=cfg.cors_origins,
            allow_credentials=False,
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["Content-Type", "X-Request-ID"],
            expose_headers=["X-Request-ID"],
        )
    api.add_middleware(
        RequestLimitAndIDMiddleware,
        max_request_bytes=service.effective_max_request_bytes,
        metrics_registry=service.metrics_registry,
        enable_metrics=cfg.enable_metrics,
    )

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

    @api.get("/metrics", tags=["monitoring"])
    def metrics(request: Request) -> Response:
        auth_err = _check_monitoring_auth(request, cfg.monitoring_auth_token)
        if auth_err is not None:
            return auth_err
        if not cfg.enable_metrics:
            return JSONResponse(
                status_code=status.HTTP_404_NOT_FOUND,
                content=ErrorResponse(
                    request_id=_request_id(request),
                    error_code="metrics_disabled",
                    message="Prometheus metrics endpoint is disabled by configuration.",
                ).model_dump(mode="python"),
            )
        return Response(
            content=service.render_prometheus_metrics(),
            media_type=PROMETHEUS_CONTENT_TYPE,
        )

    @api.get("/v1/monitoring/status", tags=["monitoring"])
    def monitoring_status(request: Request) -> Any:
        auth_err = _check_monitoring_auth(request, cfg.monitoring_auth_token)
        if auth_err is not None:
            return auth_err
        if not cfg.enable_metrics:
            return JSONResponse(
                status_code=status.HTTP_404_NOT_FOUND,
                content=ErrorResponse(
                    request_id=_request_id(request),
                    error_code="metrics_disabled",
                    message="Monitoring instrumentation is disabled by configuration.",
                ).model_dump(mode="python"),
            )
        return service.get_monitoring_status()

    return api


app = create_app()
