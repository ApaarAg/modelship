"""Inference orchestration service decoupling FastAPI routes from runtime & persistence."""

import inspect
import threading
import time
import uuid
from datetime import UTC, datetime
from typing import Any, Protocol

from modelship.deploy.models import DeploymentManifest, PersistenceMode
from modelship.exceptions import InferenceRuntimeError, PersistenceError, ServingError
from modelship.logging import get_logger
from modelship.monitor.adapters import (
    MonitoringAdapterRegistry,
    build_default_registry,
)
from modelship.monitor.metrics import (
    DeploymentIdentity,
    MetricsRegistry,
    StreamingTelemetryAccumulator,
)
from modelship.monitor.models import PredictionOutcomeItem, ReferenceProfile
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
    """Manages verified package loading, prediction execution, telemetry, and persistence."""

    def __init__(
        self,
        settings: ServingSettings,
        *,
        runtime: ONNXRuntimeInferenceRuntime | None = None,
        persistence: PersistenceAdapter | None = None,
        metrics_registry: MetricsRegistry | None = None,
        adapter_registry: MonitoringAdapterRegistry | None = None,
        reference_profile: ReferenceProfile | None = None,
    ) -> None:
        self.settings = settings
        self.runtime = runtime or ONNXRuntimeInferenceRuntime()
        self.persistence = persistence
        self.deployment_id: str | None = settings.deployment_id
        self.startup_error: str | None = None
        self.package_verified: bool = False
        self.metrics_registry = metrics_registry or MetricsRegistry(
            window_size=settings.metrics_window_size,
            throughput_window_seconds=settings.throughput_window_seconds,
        )
        self.adapter_registry = adapter_registry or build_default_registry()
        self._reference_profile = reference_profile
        self._telemetry_accumulator: StreamingTelemetryAccumulator | None = None
        self._deployment_identity = DeploymentIdentity(
            deployment_id=settings.deployment_id or "unassigned",
            environment=settings.environment,
        ).sanitized()
        self._accepts_outcomes_kwarg = self._check_outcomes_support(persistence)
        self._gauge_refresh_lock = threading.Lock()
        self._last_gauge_refresh_mono: float = -60.0
        self.metrics_registry.register_deployment(self._deployment_identity, available=False)

    @staticmethod
    def _check_outcomes_support(persistence: PersistenceAdapter | None) -> bool:
        if persistence is None:
            return False
        try:
            sig = inspect.signature(persistence.record_prediction)
            return "predicted_outcomes" in sig.parameters
        except (TypeError, ValueError):
            return False

    def _build_identity(
        self,
        manifest: DeploymentManifest,
        *,
        runtime_backend: str,
    ) -> DeploymentIdentity:
        return DeploymentIdentity(
            deployment_id=self.deployment_id or f"dep-{manifest.environment}-local",
            release_id=manifest.release_id,
            environment=manifest.environment,
            model_name=manifest.model_metadata.name,
            model_version=manifest.model_metadata.model_version,
            task=manifest.model_metadata.task,
            runtime_backend=runtime_backend,
        ).sanitized()

    def startup(self) -> None:
        """Verify deployment package and initialize inference runtime during app lifespan."""
        self.startup_error = None
        self.package_verified = False

        if self._reference_profile is None and self.settings.reference_profile_path is not None:
            try:
                raw_ref = self.settings.reference_profile_path.read_text(encoding="utf-8")
                self._reference_profile = ReferenceProfile.model_validate_json(raw_ref)
            except Exception as exc:
                logger.warning(
                    "reference_profile_load_failed",
                    extra={"error_type": type(exc).__name__},
                )

        if self.settings.package_dir is None:
            self.startup_error = "MODELSHIP_SERVE_PACKAGE_DIR is not configured."
            logger.warning("serving_startup_skipped", extra={"reason": self.startup_error})
            self.metrics_registry.set_availability(self._deployment_identity.deployment_id, False)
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
                max_image_pixels=self.settings.max_image_pixels,
            )
            self.package_verified = True
            if self.deployment_id is None:
                self.deployment_id = f"dep-{manifest.environment}-{uuid.uuid4().hex[:10]}"

            rt_health = self.runtime.health()
            self._deployment_identity = self._build_identity(
                manifest, runtime_backend=rt_health.backend
            )
            if self.settings.enable_monitoring_summaries:
                self._telemetry_accumulator = StreamingTelemetryAccumulator(
                    task=manifest.model_metadata.task,
                    reference_profile=self._reference_profile,
                )

            if self.persistence is not None:
                from modelship.hashing import hash_file

                pkg_digest = hash_file(self.settings.package_dir / "manifest.json")
                self.persistence.start_deployment(
                    deployment_id=self.deployment_id,
                    manifest=manifest,
                    package_digest_sha256=pkg_digest,
                    runtime_backend=rt_health.backend,
                    runtime_version=rt_health.runtime_version,
                )
                self.persistence.mark_deployment_active(self.deployment_id)

            ready_now = not self.settings.require_database_ready or (
                self.persistence is not None and self.persistence.ping()
            )
            self.metrics_registry.register_deployment(
                self._deployment_identity,
                available=ready_now,
            )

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
            self.metrics_registry.set_availability(self._deployment_identity.deployment_id, False)
            logger.error("serving_startup_failed", extra={"error": self.startup_error})

    def shutdown(self) -> None:
        """Release runtime and persistence resources on app shutdown."""
        self.metrics_registry.set_availability(self._deployment_identity.deployment_id, False)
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
        self.metrics_registry.set_availability(self._deployment_identity.deployment_id, ready)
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

    def _maybe_refresh_db_monitoring_gauges(self) -> None:
        """Best-effort throttled sync of persisted drift, perf, and open alerts for Prometheus."""
        if self.persistence is None or self.deployment_id is None:
            return
        session_factory = getattr(self.persistence, "session_factory", None)
        if session_factory is None:
            return

        now_mono = time.monotonic()
        with self._gauge_refresh_lock:
            if (now_mono - self._last_gauge_refresh_mono) < 5.0:
                return
            self._last_gauge_refresh_mono = now_mono

        try:
            from sqlalchemy import select
            from sqlalchemy.exc import SQLAlchemyError

            from modelship.monitor.db import (
                DriftEvaluationORM,
                MonitoringAlertORM,
                PerformanceEvaluationORM,
            )

            drift_scores: dict[str, float] = {}
            perf_metrics: dict[str, float] = {}
            alert_counts: dict[str, int] = {"WARNING": 0, "CRITICAL": 0}
            with session_factory() as session:
                for scope in ("INPUT", "PREDICTION"):
                    row = session.scalars(
                        select(DriftEvaluationORM)
                        .where(
                            DriftEvaluationORM.deployment_id == self.deployment_id,
                            DriftEvaluationORM.drift_scope == scope,
                        )
                        .order_by(DriftEvaluationORM.evaluated_at.desc())
                        .limit(1)
                    ).first()
                    if row is not None and row.max_psi is not None:
                        drift_scores[scope] = float(row.max_psi)

                perf_row = session.scalars(
                    select(PerformanceEvaluationORM)
                    .where(
                        PerformanceEvaluationORM.deployment_id == self.deployment_id,
                        PerformanceEvaluationORM.status == "OK",
                    )
                    .order_by(PerformanceEvaluationORM.evaluated_at.desc())
                    .limit(1)
                ).first()
                if perf_row is not None:
                    metrics_dict = (perf_row.result_payload or {}).get("metrics", {})
                    for k, v in metrics_dict.items():
                        if isinstance(v, (int, float)) and not isinstance(v, bool):
                            perf_metrics[str(k)] = float(v)

                open_rows = session.scalars(
                    select(MonitoringAlertORM).where(
                        MonitoringAlertORM.deployment_id == self.deployment_id,
                        MonitoringAlertORM.status == "OPEN",
                    )
                ).all()
                for ar in open_rows:
                    if ar.severity in alert_counts:
                        alert_counts[ar.severity] += 1

            self.metrics_registry.set_monitoring_gauges(
                self._deployment_identity.deployment_id,
                drift_scores=drift_scores,
                performance_metrics=perf_metrics,
                open_alerts_by_severity=alert_counts,
            )
        except (SQLAlchemyError, Exception):
            # Never fail /metrics scrape if DB is unavailable or unmigrated for 0002
            return

    def _check_current_availability(self) -> bool:
        """Compute live readiness consistently with `/health/ready`."""
        rt_ready = self.package_verified and self.runtime.health().healthy
        if not rt_ready:
            return False
        if not self.settings.require_database_ready:
            return True
        if self.persistence is None:
            return False
        try:
            db_ok = bool(self.persistence.ping())
        except Exception:
            db_ok = False
        self.metrics_registry.set_availability(self._deployment_identity.deployment_id, db_ok)
        return db_ok

    def render_prometheus_metrics(self) -> str:
        """Render current deployment metrics in Prometheus exposition text format."""
        self._maybe_refresh_db_monitoring_gauges()
        avail = self._check_current_availability()
        dep_id = self._deployment_identity.deployment_id
        return self.metrics_registry.render_prometheus(available_override={dep_id: avail})

    def get_monitoring_status(self) -> dict[str, Any]:
        """Return bounded privacy-safe operational metrics and aggregated distribution summaries."""
        avail = self._check_current_availability()
        dep_id = self._deployment_identity.deployment_id
        metrics_summary = self.metrics_registry.get_summary(
            deployment_id=dep_id,
            available_override=avail,
        )
        in_sum = None
        pred_sum = None
        if self._telemetry_accumulator is not None:
            in_sum, pred_sum = self._telemetry_accumulator.snapshot_summaries()
        return {
            "metrics": metrics_summary.model_dump(mode="python"),
            "input_summary": in_sum.model_dump(mode="python") if in_sum is not None else None,
            "prediction_summary": (
                pred_sum.model_dump(mode="python") if pred_sum is not None else None
            ),
        }

    @staticmethod
    def _infer_batch_size(inputs: dict[str, Any]) -> int:
        if "images_base64" in inputs and isinstance(inputs["images_base64"], list):
            return len(inputs["images_base64"])
        for val in inputs.values():
            if isinstance(val, list):
                return max(1, len(val))
        return 1

    def _collect_telemetry(
        self,
        *,
        manifest: DeploymentManifest,
        prepared_inputs: dict[str, Any] | None,
        outputs_np: dict[str, Any],
    ) -> list[PredictionOutcomeItem]:
        """Extract compact outcomes & update bounded streaming summaries without failing serving."""
        class_labels: list[str] | None = None
        if manifest.class_to_idx:
            class_labels = [
                label for label, _ in sorted(manifest.class_to_idx.items(), key=lambda kv: kv[1])
            ]

        outcomes: list[PredictionOutcomeItem] = []
        task = manifest.model_metadata.task

        try:
            out_adapter = self.adapter_registry.resolve_output_adapter(task)
            if self.settings.capture_prediction_outcomes and self.persistence is not None:
                outcomes = out_adapter.extract_prediction_outcomes(
                    outputs_np,
                    task=task,
                    class_labels=class_labels,
                )
            if (
                self.settings.enable_monitoring_summaries
                and self._telemetry_accumulator is not None
            ):
                in_sum = None
                if prepared_inputs is not None:
                    in_adapter = self.adapter_registry.resolve_input_adapter(
                        task,
                        io_spec=manifest.model_metadata.io_spec,
                    )
                    ref_in = (
                        self._reference_profile.input_summary
                        if self._reference_profile is not None
                        else None
                    )
                    in_sum = in_adapter.summarize_inputs(
                        prepared_inputs,
                        io_spec=manifest.model_metadata.io_spec,
                        reference_summary=ref_in,
                    )
                ref_pred = (
                    self._reference_profile.prediction_summary
                    if self._reference_profile is not None
                    else None
                )
                pred_sum = out_adapter.summarize_outputs(
                    outputs_np,
                    task=task,
                    class_labels=class_labels,
                    reference_summary=ref_pred,
                )
                self._telemetry_accumulator.observe_batches(
                    input_summary=in_sum,
                    prediction_summary=pred_sum,
                )
        except Exception as exc:
            logger.warning(
                "monitoring_summary_skipped",
                extra={"release_id": manifest.release_id, "error_type": type(exc).__name__},
            )
        return outcomes

    def effective_max_request_bytes(self) -> int:
        """Enforce stricter of runtime settings and ServingPackageConfig request byte limits."""
        manifest = self.runtime.manifest
        if manifest is None:
            return self.settings.max_request_bytes
        return min(self.settings.max_request_bytes, manifest.serving_config.max_request_bytes)

    def predict(
        self,
        raw_inputs: dict[str, Any],
        *,
        request_id: str,
        persistence_mode_override: PersistenceMode | None = None,
    ) -> PredictResponse:
        """Execute batch inference, enforce limits, record metrics, and persist telemetry."""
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

        prepared_inputs: dict[str, Any] | None = None
        try:
            if hasattr(self.runtime, "predict_with_prepared"):
                prepared_inputs, outputs_np = self.runtime.predict_with_prepared(raw_inputs)
            else:
                outputs_np = self.runtime.predict(raw_inputs)
        except Exception as exc:
            completed_at = datetime.now(tz=UTC)
            latency_ms = round((time.perf_counter() - start) * 1000.0, 4)
            _, _, persistence_failed = self._try_record(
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
            if self.settings.enable_metrics:
                self.metrics_registry.record_prediction(
                    self._deployment_identity,
                    success=False,
                    latency_ms=latency_ms,
                    batch_size=max(1, inferred_batch),
                    persistence_failed=persistence_failed,
                    persistence_mode=mode,
                )
            raise

        completed_at = datetime.now(tz=UTC)
        latency_ms = round((time.perf_counter() - start) * 1000.0, 4)
        first_out = next(iter(outputs_np.values()))
        actual_batch = int(first_out.shape[0]) if first_out.ndim >= 1 else 1
        if actual_batch > max_batch:
            if self.settings.enable_metrics:
                self.metrics_registry.record_prediction(
                    self._deployment_identity,
                    success=False,
                    latency_ms=latency_ms,
                    batch_size=actual_batch,
                )
            raise ServingError(
                f"Batch size {actual_batch} exceeds maximum allowed limit ({max_batch})."
            )

        outcomes = self._collect_telemetry(
            manifest=manifest,
            prepared_inputs=prepared_inputs,
            outputs_np=outputs_np,
        )
        serialized_outputs = {name: arr.tolist() for name, arr in outputs_np.items()}

        try:
            prediction_id, recorded, persistence_failed = self._try_record(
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
                predicted_outcomes=outcomes if outcomes else None,
            )
        except PersistenceError:
            if self.settings.enable_metrics:
                self.metrics_registry.record_prediction(
                    self._deployment_identity,
                    success=False,
                    latency_ms=latency_ms,
                    batch_size=actual_batch,
                    persistence_failed=True,
                    persistence_mode=mode,
                )
            raise

        if self.settings.enable_metrics:
            self.metrics_registry.record_prediction(
                self._deployment_identity,
                success=True,
                latency_ms=latency_ms,
                batch_size=actual_batch,
                persistence_failed=persistence_failed,
                persistence_mode=mode,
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
        predicted_outcomes: list[PredictionOutcomeItem] | None = None,
    ) -> tuple[str | None, bool, bool]:
        if self.persistence is None or self.deployment_id is None:
            if mode == "fail_closed" and raise_on_fail:
                raise PersistenceError(
                    "Database persistence is required (mode='fail_closed') but not configured."
                )
            return None, False, False

        candidate_pred_id = f"pred_{uuid.uuid4().hex[:16]}"
        try:
            kwargs: dict[str, Any] = {
                "prediction_id": candidate_pred_id,
                "deployment_id": self.deployment_id,
                "release_id": manifest.release_id,
                "model_version": manifest.model_metadata.model_version,
                "request_id": request_id,
                "requested_at": requested_at,
                "completed_at": completed_at,
                "latency_ms": latency_ms,
                "status": status,
                "batch_size": batch_size,
                "error_category": error_category,
            }
            if self._accepts_outcomes_kwarg and predicted_outcomes is not None:
                kwargs["predicted_outcomes"] = predicted_outcomes
            self.persistence.record_prediction(**kwargs)
            return candidate_pred_id, True, False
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
            return None, False, True


def build_service_version() -> str:
    return __version__
