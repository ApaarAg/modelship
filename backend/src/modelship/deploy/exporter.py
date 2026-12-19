"""Model export abstraction, PyTorch-to-ONNX exporter, and numerical parity validation."""

import io
import json
from collections.abc import Callable
from contextlib import redirect_stdout
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

import numpy as np
import onnx
import onnxruntime as ort
import torch
import torch.nn as nn

from modelship.candidate.manifest import load_manifest
from modelship.candidate.models import CandidateRecord
from modelship.config import load_config
from modelship.contracts.models import FeatureSpec, ModelMetadata, PreprocessSpec
from modelship.deploy.models import (
    ExportRecord,
    ExportValidationCheck,
    ExportValidationResult,
)
from modelship.exceptions import ExportError, ModelShipError
from modelship.hashing import hash_file
from modelship.receipts.lifecycle import (
    _validate_identifier,
    load_release,
    load_release_receipt,
)
from modelship.receipts.models import ReleaseRecord, TrustPolicy
from modelship.receipts.store import atomic_write_text, exclusive_file_lock, safe_resolve_under
from modelship.receipts.verification import verify_release_receipt
from modelship.train.architectures import SUPPORTED_ARCHITECTURES, build_architecture
from modelship.train.checkpoint import load_checkpoint_safetensors
from modelship.version import __version__

ModelExportAdapter = Callable[[CandidateRecord, ModelMetadata], nn.Module | None]

_TORCH_DTYPE_MAP: dict[str, torch.dtype] = {
    "float32": torch.float32,
    "float64": torch.float64,
    "float16": torch.float16,
    "int64": torch.int64,
    "int32": torch.int32,
    "int16": torch.int16,
    "int8": torch.int8,
    "uint8": torch.uint8,
    "bool": torch.bool,
}

_ORT_TYPE_COMPAT: dict[str, set[str]] = {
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


class ModelExporter(Protocol):
    """Framework-extensible interface for exporting verified releases into serving formats."""

    format_name: str
    exporter_name: str

    def export(
        self,
        release_id: str,
        *,
        output_dir: Path | str | None = None,
        releases_dir: Path | str | None = None,
    ) -> ExportRecord:
        """Export a verified release artifact and return a validated ``ExportRecord``."""


def exports_root(output_dir: Path | str | None = None) -> Path:
    """Resolve the root directory storing exported model artifacts."""
    if output_dir is not None:
        return Path(output_dir)
    return load_config().artifacts_dir / "exports"


def _make_sample_tensor(spec: FeatureSpec, *, batch_size: int) -> torch.Tensor:
    if spec.dtype not in _TORCH_DTYPE_MAP:
        raise ExportError(
            f"Unsupported tensor dtype {spec.dtype!r} for feature {spec.name!r}.",
            details={"feature": spec.name, "dtype": spec.dtype},
        )
    dtype = _TORCH_DTYPE_MAP[spec.dtype]
    shape = [batch_size if dim <= 0 else dim for dim in spec.shape]
    if dtype.is_floating_point:
        return torch.randn(shape, dtype=dtype)
    if dtype == torch.bool:
        return torch.randint(0, 2, shape, dtype=torch.bool)
    return torch.randint(0, 10, shape, dtype=dtype)


def _derive_dynamic_axes(model_meta: ModelMetadata) -> dict[str, dict[int, str]]:
    axes: dict[str, dict[int, str]] = {}
    for spec in [*model_meta.io_spec.inputs, *model_meta.io_spec.outputs]:
        dim_map: dict[int, str] = {}
        for idx, dim in enumerate(spec.shape):
            if dim <= 0:
                dim_map[idx] = "batch" if idx == 0 else f"dim_{idx}"
        if dim_map:
            axes[spec.name] = dim_map
    return axes


def _build_dynamic_shapes_tuple(
    model_meta: ModelMetadata,
) -> tuple[dict[int, Any], ...] | None:
    specs = model_meta.io_spec.inputs
    named_dims: dict[str, Any] = {}
    per_input: list[dict[int, Any]] = []
    any_dynamic = False

    for spec in specs:
        dim_map: dict[int, Any] = {}
        for idx, dim in enumerate(spec.shape):
            if dim <= 0:
                any_dynamic = True
                sym_name = "batch" if idx == 0 else f"{spec.name}_dim_{idx}"
                if sym_name not in named_dims:
                    named_dims[sym_name] = torch.export.Dim(sym_name, min=1)
                dim_map[idx] = named_dims[sym_name]
        per_input.append(dim_map)

    return tuple(per_input) if any_dynamic else None


def _reconstruct_pytorch_model(
    *,
    cand_record: CandidateRecord,
    model_meta: ModelMetadata,
    ckpt_path: Path,
    expected_ckpt_sha256: str,
    model: nn.Module | None,
    model_adapter: ModelExportAdapter | None,
) -> nn.Module:
    if model_meta.framework != "pytorch":
        raise ExportError(
            f"ONNXExporter requires framework='pytorch', got {model_meta.framework!r}.",
            details={"framework": model_meta.framework},
        )

    instance = model
    if instance is None and model_adapter is not None:
        instance = model_adapter(cand_record, model_meta)

    if instance is None:
        arch = cand_record.architecture
        if arch not in SUPPORTED_ARCHITECTURES:
            raise ExportError(
                f"Architecture {arch!r} is not a built-in ModelShip architecture; supply an "
                "explicit 'model' or 'model_adapter' to export custom modules safely.",
                details={"architecture": arch},
            )
        tc = cand_record.training_config
        first_in = model_meta.io_spec.inputs[0].shape
        first_out = model_meta.io_spec.outputs[0].shape
        default_in_ch = first_in[1] if len(first_in) == 4 and first_in[1] > 0 else 3
        default_classes = (
            len(cand_record.class_to_idx)
            if cand_record.class_to_idx
            else (first_out[-1] if first_out and first_out[-1] > 0 else 2)
        )
        instance = build_architecture(
            arch,  # type: ignore[arg-type]
            num_classes=int(tc.get("num_classes", default_classes)),
            in_channels=int(tc.get("in_channels", default_in_ch)),
            pretrained=False,
            base_channels=int(tc.get("base_channels", 32)),
            num_blocks=int(tc.get("num_blocks", 3)),
            stage_channels=tc.get("stage_channels"),
            blocks_per_stage=int(tc.get("blocks_per_stage", 2)),
            norm=tc.get("norm", "batchnorm"),
            activation=tc.get("activation", "relu"),
            pool_type=tc.get("pool_type", "max"),
            dropout=float(tc.get("dropout", 0.2)),
        )

    if not isinstance(instance, nn.Module):
        raise ExportError("Reconstructed model must be a torch.nn.Module instance.")

    load_checkpoint_safetensors(
        instance,
        ckpt_path,
        expected_sha256=expected_ckpt_sha256,
        device="cpu",
    )
    instance.to("cpu")
    instance.eval()
    return instance


def _run_torch_outputs(
    model: nn.Module, sample_tensors: tuple[torch.Tensor, ...]
) -> list[np.ndarray]:
    with torch.no_grad():
        raw = model(*sample_tensors)
    if isinstance(raw, torch.Tensor):
        raw_list = [raw]
    elif isinstance(raw, (tuple, list)):
        raw_list = [t for t in raw]
    else:
        raise ExportError(
            "Exported model forward() must return Tensor or tuple/list of Tensors, "
            f"got {type(raw)}."
        )
    return [t.detach().cpu().numpy() for t in raw_list]


def _validate_onnx_artifact(
    *,
    onnx_path: Path,
    expected_sha256: str,
    expected_size_bytes: int,
    model_meta: ModelMetadata,
    source_model: nn.Module | None,
    atol: float,
    rtol: float,
    seed: int = 42,
) -> ExportValidationResult:
    now = datetime.now(tz=UTC).isoformat()
    checks: list[ExportValidationCheck] = []
    structural_ok = False
    ort_ok = False
    io_ok = False
    digest_ok = False
    parity_ok = False
    max_abs = 0.0
    max_rel = 0.0
    sample_shapes: dict[str, list[int]] = {}
    error_msg: str | None = None

    # 1. File digest & byte size verification
    if not onnx_path.is_file():
        checks.append(
            ExportValidationCheck(
                check_id="onnx_digest",
                status="INVALID",
                message=f"ONNX file missing: {onnx_path}",
            )
        )
        return ExportValidationResult(
            status="INVALID",
            structural_check_passed=False,
            ort_load_passed=False,
            io_contract_passed=False,
            digest_verified=False,
            parity_passed=False,
            atol=atol,
            rtol=rtol,
            max_abs_error=0.0,
            max_rel_error=0.0,
            sample_shapes={},
            verified_at=now,
            checks=checks,
            error=f"ONNX file missing: {onnx_path}",
        )

    actual_sha = hash_file(onnx_path)
    actual_size = onnx_path.stat().st_size
    if actual_sha != expected_sha256 or actual_size != expected_size_bytes:
        msg = (
            f"ONNX artifact digest/size mismatch: expected {expected_sha256} "
            f"({expected_size_bytes}B), got {actual_sha} ({actual_size}B)."
        )
        checks.append(ExportValidationCheck(check_id="onnx_digest", status="INVALID", message=msg))
        error_msg = msg
    else:
        digest_ok = True
        checks.append(
            ExportValidationCheck(
                check_id="onnx_digest",
                status="VALID",
                message="ONNX artifact SHA-256 and byte size verified.",
            )
        )

    # 2. Structural ONNX validation
    try:
        onnx_model = onnx.load(str(onnx_path))
        onnx.checker.check_model(onnx_model)
        structural_ok = True
        checks.append(
            ExportValidationCheck(
                check_id="onnx_checker",
                status="VALID",
                message="ONNX structural check passed.",
            )
        )
    except Exception as exc:
        msg = f"ONNX structural validation failed: {exc}"
        checks.append(ExportValidationCheck(check_id="onnx_checker", status="INVALID", message=msg))
        error_msg = error_msg or msg

    # 3. ONNX Runtime CPU load and I/O contract check
    session: ort.InferenceSession | None = None
    try:
        sess_opts = ort.SessionOptions()
        session = ort.InferenceSession(
            str(onnx_path),
            sess_options=sess_opts,
            providers=["CPUExecutionProvider"],
        )
        ort_ok = True
        checks.append(
            ExportValidationCheck(
                check_id="ort_load",
                status="VALID",
                message="ONNX Runtime CPUExecutionProvider initialized successfully.",
            )
        )
    except Exception as exc:
        msg = f"ONNX Runtime failed to load ONNX artifact: {exc}"
        checks.append(ExportValidationCheck(check_id="ort_load", status="INVALID", message=msg))
        error_msg = error_msg or msg

    if session is not None:
        io_errors: list[str] = []
        ort_inputs = {node.name: node for node in session.get_inputs()}
        ort_outputs = {node.name: node for node in session.get_outputs()}
        expected_in_names = [s.name for s in model_meta.io_spec.inputs]
        expected_out_names = [s.name for s in model_meta.io_spec.outputs]

        if list(ort_inputs.keys()) != expected_in_names:
            io_errors.append(
                f"Input names mismatch: expected {expected_in_names}, got {list(ort_inputs.keys())}"
            )
        if list(ort_outputs.keys()) != expected_out_names:
            io_errors.append(
                f"Output names mismatch: expected {expected_out_names}, "
                f"got {list(ort_outputs.keys())}"
            )

        for spec in model_meta.io_spec.inputs:
            node = ort_inputs.get(spec.name)
            if node is None:
                continue
            allowed_types = _ORT_TYPE_COMPAT.get(spec.dtype, set())
            if allowed_types and node.type not in allowed_types:
                io_errors.append(
                    f"Input {spec.name!r} dtype mismatch: expected {spec.dtype} ({allowed_types}), "
                    f"got {node.type}"
                )
            if len(node.shape) != len(spec.shape):
                io_errors.append(
                    f"Input {spec.name!r} rank mismatch: expected {spec.shape}, got {node.shape}"
                )
            else:
                for exp_d, act_d in zip(spec.shape, node.shape, strict=True):
                    if exp_d > 0 and isinstance(act_d, int) and act_d != exp_d:
                        io_errors.append(
                            f"Input {spec.name!r} static dim mismatch: expected {spec.shape}, "
                            f"got {node.shape}"
                        )
                        break

        for spec in model_meta.io_spec.outputs:
            node = ort_outputs.get(spec.name)
            if node is None:
                continue
            allowed_types = _ORT_TYPE_COMPAT.get(spec.dtype, set())
            if allowed_types and node.type not in allowed_types:
                io_errors.append(
                    f"Output {spec.name!r} dtype mismatch: expected {spec.dtype}, got {node.type}"
                )
            if len(node.shape) != len(spec.shape):
                io_errors.append(
                    f"Output {spec.name!r} rank mismatch: expected {spec.shape}, got {node.shape}"
                )

        if io_errors:
            msg = "; ".join(io_errors)
            checks.append(
                ExportValidationCheck(check_id="io_contract", status="INVALID", message=msg)
            )
            error_msg = error_msg or msg
        else:
            io_ok = True
            checks.append(
                ExportValidationCheck(
                    check_id="io_contract",
                    status="VALID",
                    message="ONNX input/output names, ranks, shapes, and dtypes match ModelIOSpec.",
                )
            )

    # 4. Synthetic inference + numerical parity
    if session is not None and io_ok:
        try:
            has_dynamic_batch = any(s.shape[0] <= 0 for s in model_meta.io_spec.inputs)
            test_batches = (1, 3) if has_dynamic_batch else (1,)
            torch.manual_seed(seed)
            out_names = [s.name for s in model_meta.io_spec.outputs]

            for b in test_batches:
                sample_tuple = tuple(
                    _make_sample_tensor(spec, batch_size=b) for spec in model_meta.io_spec.inputs
                )
                sample_shapes = {
                    spec.name: list(t.shape)
                    for spec, t in zip(model_meta.io_spec.inputs, sample_tuple, strict=True)
                }
                feed = {
                    spec.name: t.detach().cpu().numpy()
                    for spec, t in zip(model_meta.io_spec.inputs, sample_tuple, strict=True)
                }
                ort_outs = session.run(out_names, feed)
                for idx, arr in enumerate(ort_outs):
                    if not np.all(np.isfinite(arr)):
                        raise ExportError(
                            f"ONNX Runtime produced non-finite output for {out_names[idx]!r}."
                        )

                if source_model is not None:
                    ref_outs = _run_torch_outputs(source_model, sample_tuple)
                    if len(ref_outs) != len(ort_outs):
                        raise ExportError(
                            f"Output count mismatch: PyTorch returned {len(ref_outs)}, "
                            f"ONNX returned {len(ort_outs)}."
                        )
                    for ref, got in zip(ref_outs, ort_outs, strict=True):
                        if ref.shape != got.shape:
                            raise ExportError(
                                f"Output shape mismatch: PyTorch {ref.shape} vs ONNX {got.shape}."
                            )
                        abs_diff = np.abs(ref.astype(np.float64) - got.astype(np.float64))
                        cur_abs = float(np.max(abs_diff))
                        denom = np.maximum(np.abs(ref.astype(np.float64)), 1e-8)
                        cur_rel = float(np.max(abs_diff / denom))
                        max_abs = max(max_abs, cur_abs)
                        max_rel = max(max_rel, cur_rel)
                        if not np.allclose(ref, got, atol=atol, rtol=rtol):
                            raise ExportError(
                                f"Numerical parity failed: max_abs={cur_abs:.3e} (atol={atol}), "
                                f"max_rel={cur_rel:.3e} (rtol={rtol})."
                            )

            parity_ok = True
            parity_msg = (
                f"Parity check passed (max_abs={max_abs:.2e}, max_rel={max_rel:.2e})."
                if source_model is not None
                else "ONNX synthetic inference passed (no source model provided for parity diff)."
            )
            checks.append(
                ExportValidationCheck(
                    check_id="numerical_parity",
                    status="VALID",
                    message=parity_msg,
                )
            )
        except Exception as exc:
            msg = f"Inference/parity check failed: {exc}"
            checks.append(
                ExportValidationCheck(check_id="numerical_parity", status="INVALID", message=msg)
            )
            error_msg = error_msg or msg
    else:
        checks.append(
            ExportValidationCheck(
                check_id="numerical_parity",
                status="INVALID",
                message="Skipped numerical parity because ONNX Runtime / I/O contract failed.",
            )
        )

    overall_valid = digest_ok and structural_ok and ort_ok and io_ok and parity_ok
    return ExportValidationResult(
        status="VALID" if overall_valid else "INVALID",
        structural_check_passed=structural_ok,
        ort_load_passed=ort_ok,
        io_contract_passed=io_ok,
        digest_verified=digest_ok,
        parity_passed=parity_ok,
        atol=atol,
        rtol=rtol,
        max_abs_error=max_abs,
        max_rel_error=max_rel,
        sample_shapes=sample_shapes,
        verified_at=now,
        checks=checks,
        error=error_msg if not overall_valid else None,
    )


class ONNXExporter:
    """Export verified PyTorch safetensors releases to validated ONNX inference artifacts."""

    format_name: str = "onnx"
    exporter_name: str = "modelship.onnx_exporter"

    def export(
        self,
        release_id: str,
        *,
        output_dir: Path | str | None = None,
        releases_dir: Path | str | None = None,
        keys_dir: Path | str | None = None,
        trust_policy: TrustPolicy | None = None,
        export_id: str | None = None,
        model: nn.Module | None = None,
        model_adapter: ModelExportAdapter | None = None,
        opset_version: int = 18,
        atol: float = 1e-4,
        rtol: float = 1e-4,
        seed: int = 42,
    ) -> ExportRecord:
        """Export an existing verified release checkpoint into a validated ONNX package."""
        safe_rel_id = _validate_identifier(release_id, field_name="release_id")
        rel_record: ReleaseRecord = load_release(safe_rel_id, output_dir=releases_dir)
        if rel_record.status == "CREATED":
            raise ExportError(
                f"Release '{safe_rel_id}' has status CREATED and must be verified before export.",
                details={"release_id": safe_rel_id, "status": rel_record.status},
            )
        if rel_record.status == "REVOKED":
            raise ExportError(
                f"Revoked release '{safe_rel_id}' cannot be exported.",
                details={"release_id": safe_rel_id},
            )

        ver_res = verify_release_receipt(
            safe_rel_id,
            output_dir=releases_dir,
            keys_dir=keys_dir,
            trust_policy=trust_policy,
        )
        if ver_res.status != "VALID":
            raise ExportError(
                f"Release '{safe_rel_id}' failed verification ({ver_res.status}); export denied.",
                details={"release_id": safe_rel_id, "verification_status": ver_res.status},
            )

        receipt = load_release_receipt(safe_rel_id, output_dir=releases_dir)
        cand_root = Path(rel_record.candidate_dir).resolve()
        manifest = load_manifest(safe_resolve_under(cand_root, "manifest.json"))
        cand_record = CandidateRecord.model_validate_json(
            safe_resolve_under(cand_root, "candidate.json").read_text(encoding="utf-8")
        )
        preprocess_spec = PreprocessSpec.from_json(
            safe_resolve_under(cand_root, "artifacts/preprocess_spec.json").read_bytes()
        )
        _ = preprocess_spec  # schema validated
        ckpt_path = safe_resolve_under(cand_root, manifest.checkpoint.relative_path)

        source_model = _reconstruct_pytorch_model(
            cand_record=cand_record,
            model_meta=manifest.model,
            ckpt_path=ckpt_path,
            expected_ckpt_sha256=receipt.artifact_sha256,
            model=model,
            model_adapter=model_adapter,
        )

        resolved_export_id = _validate_identifier(
            export_id or f"exp-{safe_rel_id}-onnx-opset{opset_version}",
            field_name="export_id",
        )
        root = exports_root(output_dir)
        export_dir = root / resolved_export_id

        with exclusive_file_lock(root / ".exports.lock"):
            if export_dir.exists():
                raise ExportError(
                    f"Export '{resolved_export_id}' already exists at {export_dir}.",
                    details={"export_id": resolved_export_id},
                )

            export_dir.mkdir(parents=True, exist_ok=False)
            onnx_path = export_dir / "model.onnx"
            try:
                torch.manual_seed(seed)
                sample_inputs = tuple(
                    _make_sample_tensor(spec, batch_size=2 if spec.shape[0] <= 0 else spec.shape[0])
                    for spec in manifest.model.io_spec.inputs
                )
                in_names = [s.name for s in manifest.model.io_spec.inputs]
                out_names = [s.name for s in manifest.model.io_spec.outputs]
                dyn_shapes = _build_dynamic_shapes_tuple(manifest.model)

                with redirect_stdout(io.StringIO()):
                    torch.onnx.export(
                        source_model,
                        sample_inputs,
                        str(onnx_path),
                        input_names=in_names,
                        output_names=out_names,
                        opset_version=opset_version,
                        dynamo=True,
                        external_data=False,
                        dynamic_shapes=dyn_shapes,
                        verbose=False,
                    )

                onnx_sha256 = hash_file(onnx_path)
                onnx_size = onnx_path.stat().st_size

                validation = _validate_onnx_artifact(
                    onnx_path=onnx_path,
                    expected_sha256=onnx_sha256,
                    expected_size_bytes=onnx_size,
                    model_meta=manifest.model,
                    source_model=source_model,
                    atol=atol,
                    rtol=rtol,
                    seed=seed,
                )
                if validation.status != "VALID":
                    raise ExportError(
                        f"Exported ONNX failed validation: {validation.error}",
                        details={"export_id": resolved_export_id},
                    )

                export_rec = ExportRecord(
                    export_id=resolved_export_id,
                    release_id=safe_rel_id,
                    release_receipt_sha256=rel_record.receipt_sha256,
                    source_artifact_relative_path=rel_record.artifact_relative_path,
                    source_artifact_sha256=receipt.artifact_sha256,
                    source_framework=manifest.model.framework,
                    source_architecture=cand_record.architecture,
                    exported_format="onnx",
                    exported_relative_path="model.onnx",
                    exported_sha256=onnx_sha256,
                    exported_size_bytes=onnx_size,
                    model_metadata=manifest.model,
                    dynamic_axes=_derive_dynamic_axes(manifest.model),
                    input_shapes={s.name: list(s.shape) for s in manifest.model.io_spec.inputs},
                    output_shapes={s.name: list(s.shape) for s in manifest.model.io_spec.outputs},
                    preprocess_spec_sha256=receipt.preprocess_spec_sha256,
                    export_config={
                        "dynamo": True,
                        "external_data": False,
                        "opset_version": opset_version,
                        "atol": atol,
                        "rtol": rtol,
                        "seed": seed,
                    },
                    exporter_name=self.exporter_name,
                    exporter_version=__version__,
                    framework_version=torch.__version__,
                    onnx_opset_version=opset_version,
                    exported_at=datetime.now(tz=UTC).isoformat(),
                    validation=validation,
                )
                atomic_write_text(
                    export_dir / "export_record.json",
                    json.dumps(export_rec.model_dump(mode="python"), indent=2, sort_keys=True),
                )
                atomic_write_text(export_dir / "model.onnx.sha256", f"{onnx_sha256}\n")
                return export_rec
            except Exception as exc:
                for leftover in sorted(export_dir.rglob("*"), reverse=True):
                    if leftover.is_file():
                        leftover.unlink(missing_ok=True)
                    elif leftover.is_dir():
                        leftover.rmdir()
                export_dir.rmdir()
                if isinstance(exc, ModelShipError):
                    raise
                raise ExportError(
                    f"ONNX export failed for release '{safe_rel_id}': {exc}",
                    details={"release_id": safe_rel_id},
                ) from exc


def load_export_record(
    export_id: str,
    *,
    output_dir: Path | str | None = None,
) -> ExportRecord:
    """Load an ``ExportRecord`` by ``export_id``."""
    safe_id = _validate_identifier(export_id, field_name="export_id")
    path = exports_root(output_dir) / safe_id / "export_record.json"
    if not path.is_file():
        raise ExportError(f"Export record not found: {safe_id}", details={"export_id": safe_id})
    try:
        return ExportRecord.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ExportError(f"Corrupted export_record.json for '{safe_id}': {exc}") from exc


def list_exports(*, output_dir: Path | str | None = None) -> list[ExportRecord]:
    """List all export records sorted by timestamp."""
    root = exports_root(output_dir)
    if not root.is_dir():
        return []
    records = [
        ExportRecord.model_validate_json(p.read_text(encoding="utf-8"))
        for p in sorted(root.glob("*/export_record.json"))
    ]
    records.sort(key=lambda r: (r.exported_at, r.export_id))
    return records


def verify_onnx_export(
    export_id: str,
    *,
    output_dir: Path | str | None = None,
    releases_dir: Path | str | None = None,
    model: nn.Module | None = None,
    model_adapter: ModelExportAdapter | None = None,
    atol: float | None = None,
    rtol: float | None = None,
) -> ExportValidationResult:
    """Verify an existing ONNX export directory (digest, structure, I/O contract, and parity)."""
    safe_id = _validate_identifier(export_id, field_name="export_id")
    export_dir = exports_root(output_dir) / safe_id
    record = load_export_record(safe_id, output_dir=output_dir)

    onnx_path = safe_resolve_under(export_dir, record.exported_relative_path)

    resolved_atol = atol if atol is not None else float(record.export_config.get("atol", 1e-4))
    resolved_rtol = rtol if rtol is not None else float(record.export_config.get("rtol", 1e-4))
    seed = int(record.export_config.get("seed", 42))

    source_model: nn.Module | None = None
    if (
        model is not None
        or model_adapter is not None
        or (record.source_architecture in SUPPORTED_ARCHITECTURES)
    ):
        try:
            rel_rec = load_release(record.release_id, output_dir=releases_dir)
            cand_root = Path(rel_rec.candidate_dir).resolve()
            cand_rec = CandidateRecord.model_validate_json(
                safe_resolve_under(cand_root, "candidate.json").read_text(encoding="utf-8")
            )
            ckpt_path = safe_resolve_under(cand_root, rel_rec.artifact_relative_path)
            source_model = _reconstruct_pytorch_model(
                cand_record=cand_rec,
                model_meta=record.model_metadata,
                ckpt_path=ckpt_path,
                expected_ckpt_sha256=record.source_artifact_sha256,
                model=model,
                model_adapter=model_adapter,
            )
        except Exception as exc:
            if model is not None or model_adapter is not None:
                raise ExportError(
                    f"Failed to load source model for parity verification: {exc}"
                ) from exc

    return _validate_onnx_artifact(
        onnx_path=onnx_path,
        expected_sha256=record.exported_sha256,
        expected_size_bytes=record.exported_size_bytes,
        model_meta=record.model_metadata,
        source_model=source_model,
        atol=resolved_atol,
        rtol=resolved_rtol,
        seed=seed,
    )
