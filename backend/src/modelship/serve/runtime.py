"""Framework-independent inference runtime interface and ONNX Runtime CPU backend."""

import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import numpy as np
import onnxruntime as ort

from modelship.contracts.models import PreprocessSpec
from modelship.deploy.models import DeploymentManifest
from modelship.deploy.package import verify_deployment_package
from modelship.exceptions import InferenceRuntimeError, ModelShipError, ServingError
from modelship.receipts.models import TrustPolicy
from modelship.serve.preprocess import (
    DEFAULT_MAX_IMAGE_PIXELS,
    InputPreprocessor,
    build_preprocessor,
)

_ORT_DTYPE_COMPAT: dict[str, set[str]] = {
    "float32": {"tensor(float)"},
    "float64": {"tensor(double)"},
    "float16": {"tensor(float16)"},
    "int64": {"tensor(int64)"},
    "int32": {"tensor(int32)"},
    "int16": {"tensor(int16)"},
    "int8": {"tensor(int8)"},
    "uint8": {"tensor(uint8)"},
    "bool": {"tensor(bool)"},
}


@dataclass(frozen=True, slots=True)
class RuntimeHealth:
    """Structured health snapshot reported by an ``InferenceRuntime`` instance."""

    healthy: bool
    backend: str
    runtime_version: str
    package_id: str | None = None
    release_id: str | None = None
    detail: str = ""


class InferenceRuntime(Protocol):
    """Framework-independent inference runtime lifecycle contract."""

    def load(
        self,
        package_path: Path | str,
        *,
        keys_dir: Path | str | None = None,
        trust_policy: TrustPolicy | None = None,
    ) -> DeploymentManifest:
        """Verify and load a deployment package into memory."""

    def predict(self, inputs: dict[str, Any]) -> dict[str, np.ndarray]:
        """Validate inputs, preprocess, execute inference, and return output arrays."""

    def health(self) -> RuntimeHealth:
        """Report current runtime readiness/health without raising."""

    def close(self) -> None:
        """Release runtime resources cleanly."""


class ONNXRuntimeInferenceRuntime:
    """ONNX Runtime CPU inference backend with zero PyTorch dependency or mutable globals."""

    backend_name: str = "onnxruntime-cpu"

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._session: ort.InferenceSession | None = None
        self._manifest: DeploymentManifest | None = None
        self._preprocessor: InputPreprocessor | None = None
        self._init_error: str | None = None

    @property
    def manifest(self) -> DeploymentManifest | None:
        with self._lock:
            return self._manifest

    def load(
        self,
        package_path: Path | str,
        *,
        keys_dir: Path | str | None = None,
        trust_policy: TrustPolicy | None = None,
        max_image_pixels: int = DEFAULT_MAX_IMAGE_PIXELS,
    ) -> DeploymentManifest:
        """Independently verify ``package_path`` and initialize ONNX Runtime CPU session."""
        with self._lock:
            self.close()
            try:
                manifest = verify_deployment_package(
                    package_path,
                    keys_dir=keys_dir,
                    trust_policy=trust_policy,
                )
                pkg_root = Path(package_path).resolve()
                pp_spec = PreprocessSpec.from_json(
                    (pkg_root / manifest.preprocess_relative_path).read_bytes()
                )
                preprocessor = build_preprocessor(
                    pp_spec,
                    manifest.model_metadata.io_spec,
                    max_image_pixels=max_image_pixels,
                )

                sess_opts = ort.SessionOptions()
                cfg = manifest.serving_config
                if cfg.intra_op_num_threads is not None:
                    sess_opts.intra_op_num_threads = cfg.intra_op_num_threads
                if cfg.inter_op_num_threads is not None:
                    sess_opts.inter_op_num_threads = cfg.inter_op_num_threads

                model_file = pkg_root / manifest.model_relative_path
                session = ort.InferenceSession(
                    str(model_file),
                    sess_options=sess_opts,
                    providers=["CPUExecutionProvider"],
                )
                self._verify_session_io_contract(session, manifest)

                self._manifest = manifest
                self._preprocessor = preprocessor
                self._session = session
                self._init_error = None
                return manifest
            except ModelShipError as exc:
                self._init_error = exc.message
                raise InferenceRuntimeError(str(exc), details=exc.details) from exc
            except Exception as exc:
                msg = f"Failed to initialize ONNX Runtime backend: {exc}"
                self._init_error = msg
                raise InferenceRuntimeError(msg) from exc

    @staticmethod
    def _verify_session_io_contract(
        session: ort.InferenceSession,
        manifest: DeploymentManifest,
    ) -> None:
        io_spec = manifest.model_metadata.io_spec
        ort_in = {node.name: node for node in session.get_inputs()}
        ort_out = {node.name: node for node in session.get_outputs()}

        exp_in_names = [s.name for s in io_spec.inputs]
        exp_out_names = [s.name for s in io_spec.outputs]
        if list(ort_in.keys()) != exp_in_names:
            raise InferenceRuntimeError(
                f"ONNX input names {list(ort_in.keys())} disagree with contract {exp_in_names}."
            )
        if list(ort_out.keys()) != exp_out_names:
            raise InferenceRuntimeError(
                f"ONNX output names {list(ort_out.keys())} disagree with contract {exp_out_names}."
            )

        for spec in [*io_spec.inputs, *io_spec.outputs]:
            node = ort_in.get(spec.name) if spec in io_spec.inputs else ort_out.get(spec.name)
            assert node is not None
            compat = _ORT_DTYPE_COMPAT.get(spec.dtype, set())
            if compat and node.type not in compat:
                raise InferenceRuntimeError(
                    f"ONNX tensor {spec.name!r} type {node.type} disagrees with "
                    f"declared {spec.dtype}."
                )
            if len(node.shape) != len(spec.shape):
                raise InferenceRuntimeError(
                    f"ONNX tensor {spec.name!r} rank mismatch: contract={spec.shape}, "
                    f"runtime={node.shape}."
                )

    def predict_with_prepared(
        self, inputs: dict[str, Any]
    ) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray]]:
        """Validate inputs, run CPU inference, and return ``(prepared_inputs, outputs)``."""
        with self._lock:
            session = self._session
            manifest = self._manifest
            preprocessor = self._preprocessor

        if session is None or manifest is None or preprocessor is None:
            raise InferenceRuntimeError("Inference runtime is not initialized.")

        prepared = preprocessor.prepare_inputs(inputs)
        # Verify consistent batch sizes across multiple inputs when leading axis is batched
        batch_sizes = {arr.shape[0] for arr in prepared.values() if arr.ndim >= 1}
        if len(batch_sizes) > 1:
            raise ServingError(
                f"Inconsistent batch sizes across model inputs: {sorted(batch_sizes)}."
            )

        out_specs = manifest.model_metadata.io_spec.outputs
        out_names = [s.name for s in out_specs]
        try:
            raw_outputs = session.run(out_names, prepared)
        except Exception as exc:
            raise InferenceRuntimeError(f"ONNX Runtime execution failed: {exc}") from exc

        results: dict[str, np.ndarray] = {}
        for spec, arr in zip(out_specs, raw_outputs, strict=True):
            np_arr = np.asarray(arr)
            if np.issubdtype(np_arr.dtype, np.floating) and not np.all(np.isfinite(np_arr)):
                raise InferenceRuntimeError(
                    f"Model produced non-finite output values for {spec.name!r}."
                )
            results[spec.name] = np_arr
        return prepared, results

    def predict(self, inputs: dict[str, Any]) -> dict[str, np.ndarray]:
        """Run validated synchronous CPU inference for one batch of inputs."""
        _, results = self.predict_with_prepared(inputs)
        return results

    def health(self) -> RuntimeHealth:
        with self._lock:
            if self._session is None or self._manifest is None:
                return RuntimeHealth(
                    healthy=False,
                    backend=self.backend_name,
                    runtime_version=ort.__version__,
                    detail=self._init_error or "Not loaded",
                )
            return RuntimeHealth(
                healthy=True,
                backend=self.backend_name,
                runtime_version=ort.__version__,
                package_id=self._manifest.package_id,
                release_id=self._manifest.release_id,
                detail="Ready",
            )

    def close(self) -> None:
        with self._lock:
            self._session = None
            self._manifest = None
            self._preprocessor = None
