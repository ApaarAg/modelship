"""Inference orchestration service decoupling FastAPI routes from runtime & persistence."""

import time
import uuid
from datetime import UTC, datetime
from typing import Any, Protocol

from modelship.deploy.models import DeploymentManifest, PersistenceMode
from modelship.exceptions import InferenceRuntimeError, PersistenceError, ServingError
from modelship.logging import get_logger
from modelship.receipts.signing import load_trust_policy
from modelship.serve.config import ServingSettings
from modelship.serve.runtime import ONNXRuntimeInferenceRuntime, RuntimeHealth
from modelship.serve.schemas import HealthReadyResponse, ModelInfoResponse, PredictResponse
from modelship.version import __version__

logger = get_logger("modelship.serve.service")


class PersistenceAdapter(Protocol):
    """Abstract repository interface consumed by ``InferenceService`` for DB durability."""

    def ping(self) -> bool:
        """Check whether the database backend is reachable."""

    def start_deployment(
        self,
        *,
        deployment_id: str,
        manifest: DeploymentManifest,
        package_digest_sha256: str,
        runtime_backend: str,
        runtime_version: str,
    ) -> None:
        """Persist deployment initiation before marking ready/ACTIVE."""

    def mark_deployment_active(self, deployment_id: str) -> None:
        """Promote a ready deployment to ACTIVE cleanly in a transaction."""

    def mark_deployment_failed(self, deployment_id: str, reason: str) -> None:
        """Mark deployment FAILED cleanly without exposing sensitive details."""

    def record_prediction(
        self,
        *,
        prediction_id: str,
        deployment_id: str,
        release_id: str,
        model_version: str,
        request_id: str,
        requested_at: datetime,
        completed_at: datetime,
        latency_ms: float,
        status: str,
        batch_size: int,
        error_category: str | None = None,
    ) -> None:
        """Persist and commit a prediction metadata record."""

    def close(self) -> None:
        """Dispose DB connections cleanly."""


class InferenceService:
    """Manages verified package loading, prediction execution, and persistence handling."""

    def __init__(
        self,
        settings: ServingSettings,
        *,
        runtime: ONNXRuntimeInferenceRuntime | None = None,
        persistence: PersistenceAdapter | None = None,
    ) -> None:
        self.settings = settings
        self.runtime = runtime or ONNXRuntimeInferenceRuntime()
        self.persistence = persistence
        self.deployment_id: str | None = settings.deployment_id
        self.startup_error: str | None = None
        self.package_verified: bool = False

    def startup(self) -> None:
        """Verify deployment package and initialize inference runtime during app lifespan."""
        self.startup_error = None
        self.package_verified = False

        if self.settings.package_dir is None:
            self.startup_error = "MODELSHIP_SERVE_PACKAGE_DIR is not configured."
            logger.warning("serving_startup_skipped", extra={"reason": self.startup_error})
            return

        policy = None
        if self.settings.trust_policy_path is not None or self.settings.require_signature:
            policy = load_trust_policy(trust_policy_path=self.settings.trust_policy_path)
            if self.settings.require_signature:
                policy = policy.model_copy(update={"require_signature": True})

        try:
            manifest = self.runtime.load(
                self.settings.package_dir,
                keys_dir=self.settings.keys_dir,
                trust_policy=policy,
            )
            self.package_verified = True
            if self.deployment_id is None:
                self.deployment_id = f"dep-{manifest.environment}-{uuid.uuid4().hex[:10]}"

            if self.persistence is not None:
                from modelship.hashing import hash_file

                pkg_digest = hash_file(self.settings.package_dir / "manifest.json")
                rt_health = self.runtime.health()
                self.persistence.start_deployment(
                    deployment_id=self.deployment_id,
                    manifest=manifest,
                    package_digest_sha256=pkg_digest,
                    runtime_backend=rt_health.backend,
                    runtime_version=rt_health.runtime_version,
                )
                self.persistence.mark_deployment_active(self.deployment_id)

            logger.info(
                "serving_runtime_ready",
                extra={
                    "release_id": manifest.release_id,
                    "export_id": manifest.export_id,
                    "environment": manifest.environment,
                    "deployment_id": self.deployment_id,
                },
            )
        except Exception as exc:
            self.startup_error = str(exc)
            self.package_verified = False
            logger.error("serving_startup_failed", extra={"error": self.startup_error})

    def shutdown(self) -> None:
        """Release runtime and persistence resources on app shutdown."""
        self.runtime.close()
        if self.persistence is not None:
            self.persistence.close()

    def get_readiness(self) -> HealthReadyResponse:
        """Check package verification, runtime health, and optional database connectivity."""
        rt_health: RuntimeHealth = self.runtime.health()
        db_ok: bool | None = None
        if self.persistence is not None:
            try:
                db_ok = self.persistence.ping()
            except Exception:
                db_ok = False

        ready = (
            self.package_verified
            and rt_health.healthy
            and (not self.settings.require_database_ready or db_ok is True)
        )
        detail = (
            "Ready"
            if ready
            else (
                self.startup_error
                or (
                    "Database not reachable"
                    if self.settings.require_database_ready and db_ok is not True
                    else rt_health.detail
                )
            )
        )
        return HealthReadyResponse(
            status="ready" if ready else "not_ready",
            ready=ready,
            runtime_healthy=rt_health.healthy,
            package_verified=self.package_verified,
            database_healthy=db_ok,
            release_id=rt_health.release_id,
            deployment_id=self.deployment_id,
            detail=detail,
        )

    def get_model_info(self) -> ModelInfoResponse:
        """Return safe contract metadata for the loaded release."""
        manifest = self.runtime.manifest
        rt_health = self.runtime.health()
        if not self.package_verified or manifest is None or not rt_health.healthy:
            raise InferenceRuntimeError("Model runtime is not ready.")

        class_labels: list[str] | None = None
        if manifest.class_to_idx:
            class_labels = [
                label for label, _ in sorted(manifest.class_to_idx.items(), key=lambda kv: kv[1])
            ]

        return ModelInfoResponse(
            model_name=manifest.model_metadata.name,
            model_version=manifest.model_metadata.model_version,
            framework=manifest.model_metadata.framework,
            task=manifest.model_metadata.task,
            release_id=manifest.release_id,
            release_version=manifest.release_version,
            export_id=manifest.export_id,
            package_id=manifest.package_id,
            environment=manifest.environment,
            runtime_backend=rt_health.backend,
            runtime_version=rt_health.runtime_version,
            inputs=manifest.model_metadata.io_spec.inputs,
            outputs=manifest.model_metadata.io_spec.outputs,
            class_labels=class_labels,
        )

    @staticmethod
    def _infer_batch_size(inputs: dict[str, Any]) -> int:
        if "images_base64" in inputs and isinstance(inputs["images_base64"], list):
            return len(inputs["images_base64"])
        for val in inputs.values():
            if isinstance(val, list):
                return max(1, len(val))
        return 1

    def predict(
        self,
        raw_inputs: dict[str, Any],
        *,
        request_id: str,
        persistence_mode_override: PersistenceMode | None = None,
    ) -> PredictResponse:
        """Execute batch inference, enforce limits, and record prediction outcome."""
        manifest = self.runtime.manifest
        if not self.package_verified or manifest is None or not self.runtime.health().healthy:
            raise InferenceRuntimeError("Service is not ready for inference.")

        # Enforce configurable batch size limit (both settings and package config)
        max_batch = min(self.settings.max_batch_size, manifest.serving_config.max_batch_size)
        inferred_batch = self._infer_batch_size(raw_inputs)
        if inferred_batch > max_batch:
            raise ServingError(
                f"Batch size {inferred_batch} exceeds maximum allowed limit ({max_batch}).",
                details={"batch_size": inferred_batch, "max_batch_size": max_batch},
            )

        requested_at = datetime.now(tz=UTC)
        start = time.perf_counter()
        mode: PersistenceMode = persistence_mode_override or self.settings.persistence_mode

        try:
            outputs_np = self.runtime.predict(raw_inputs)
        except Exception as exc:
            completed_at = datetime.now(tz=UTC)
            latency_ms = round((time.perf_counter() - start) * 1000.0, 4)
            self._try_record(
                manifest=manifest,
                request_id=request_id,
                requested_at=requested_at,
                completed_at=completed_at,
                latency_ms=latency_ms,
                status="ERROR",
                batch_size=max(1, inferred_batch),
                error_category=type(exc).__name__,
                mode=mode,
                raise_on_fail=False,
            )
            raise

        completed_at = datetime.now(tz=UTC)
        latency_ms = round((time.perf_counter() - start) * 1000.0, 4)
        first_out = next(iter(outputs_np.values()))
        actual_batch = int(first_out.shape[0]) if first_out.ndim >= 1 else 1
        if actual_batch > max_batch:
            raise ServingError(
                f"Batch size {actual_batch} exceeds maximum allowed limit ({max_batch})."
            )

        serialized_outputs = {name: arr.tolist() for name, arr in outputs_np.items()}
        prediction_id, recorded = self._try_record(
            manifest=manifest,
            request_id=request_id,
            requested_at=requested_at,
            completed_at=completed_at,
            latency_ms=latency_ms,
            status="SUCCESS",
            batch_size=actual_batch,
            error_category=None,
            mode=mode,
            raise_on_fail=(mode == "fail_closed"),
        )

        logger.info(
            "prediction_completed",
            extra={
                "request_id": request_id,
                "prediction_id": prediction_id,
                "release_id": manifest.release_id,
                "batch_size": actual_batch,
                "latency_ms": latency_ms,
                "recorded": recorded,
            },
        )
        return PredictResponse(
            request_id=request_id,
            prediction_id=prediction_id,
            deployment_id=self.deployment_id if recorded else None,
            release_id=manifest.release_id,
            model_version=manifest.model_metadata.model_version,
            outputs=serialized_outputs,
            latency_ms=latency_ms,
            batch_size=actual_batch,
            recorded=recorded,
        )

    def _try_record(
        self,
        *,
        manifest: DeploymentManifest,
        request_id: str,
        requested_at: datetime,
        completed_at: datetime,
        latency_ms: float,
        status: str,
        batch_size: int,
        error_category: str | None,
        mode: PersistenceMode,
        raise_on_fail: bool,
    ) -> tuple[str | None, bool]:
        if self.persistence is None or self.deployment_id is None:
            if mode == "fail_closed" and raise_on_fail:
                raise PersistenceError(
                    "Database persistence is required (mode='fail_closed') but not configured."
                )
            return None, False

        candidate_pred_id = f"pred_{uuid.uuid4().hex[:16]}"
        try:
            self.persistence.record_prediction(
                prediction_id=candidate_pred_id,
                deployment_id=self.deployment_id,
                release_id=manifest.release_id,
                model_version=manifest.model_metadata.model_version,
                request_id=request_id,
                requested_at=requested_at,
                completed_at=completed_at,
                latency_ms=latency_ms,
                status=status,
                batch_size=batch_size,
                error_category=error_category,
            )
            return candidate_pred_id, True
        except Exception as exc:
            logger.error(
                "prediction_persistence_failed",
                extra={
                    "request_id": request_id,
                    "release_id": manifest.release_id,
                    "mode": mode,
                    "error_type": type(exc).__name__,
                },
            )
            if raise_on_fail:
                raise PersistenceError(
                    "Failed to persist prediction record in fail_closed mode."
                ) from exc
            return None, False


def build_service_version() -> str:
    return __version__
