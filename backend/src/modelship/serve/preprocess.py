"""Framework-independent preprocessing adapters for ModelShip serving."""

import base64
import io
import threading
import warnings
from typing import Any, Protocol

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

from modelship.contracts.models import FeatureSpec, ModelIOSpec, PreprocessSpec
from modelship.exceptions import DeploymentPackageError, ServingError

DEFAULT_MAX_IMAGE_PIXELS = 25_000_000
_PIL_LIMIT_LOCK = threading.Lock()
if Image.MAX_IMAGE_PIXELS is None:
    Image.MAX_IMAGE_PIXELS = DEFAULT_MAX_IMAGE_PIXELS

IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32).reshape(3, 1, 1)
IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32).reshape(3, 1, 1)

_NUMPY_DTYPE_MAP: dict[str, np.dtype[Any]] = {
    "float32": np.dtype(np.float32),
    "float64": np.dtype(np.float64),
    "float16": np.dtype(np.float16),
    "int64": np.dtype(np.int64),
    "int32": np.dtype(np.int32),
    "int16": np.dtype(np.int16),
    "int8": np.dtype(np.int8),
    "uint8": np.dtype(np.uint8),
    "bool": np.dtype(np.bool_),
}


def coerce_and_validate_tensor(
    raw_value: Any,
    spec: FeatureSpec,
) -> np.ndarray:
    """Validate and coerce raw JSON/Python nested lists or ndarray into expected ``FeatureSpec``."""
    if spec.dtype not in _NUMPY_DTYPE_MAP:
        raise ServingError(
            f"Unsupported input tensor dtype contract {spec.dtype!r} for {spec.name!r}.",
            details={"input": spec.name, "dtype": spec.dtype},
        )
    target_dtype = _NUMPY_DTYPE_MAP[spec.dtype]

    if isinstance(raw_value, np.ndarray):
        arr = raw_value
    else:
        if not isinstance(raw_value, list):
            raise ServingError(
                f"Input {spec.name!r} must be a multi-dimensional list or array matching "
                f"shape {spec.shape}.",
                details={"input": spec.name},
            )
        try:
            arr = np.asarray(raw_value)
        except ValueError as exc:
            raise ServingError(
                f"Input {spec.name!r} has inconsistent (jagged) dimensions: {exc}",
                details={"input": spec.name},
            ) from exc

    if arr.dtype == np.object_:
        raise ServingError(
            f"Input {spec.name!r} contains mixed/unsupported element types.",
            details={"input": spec.name},
        )

    # Disallow converting strings or booleans silently into floating point tensors
    if arr.dtype.kind in ("U", "S") or (
        np.issubdtype(target_dtype, np.floating) and arr.dtype == np.bool_
    ):
        raise ServingError(
            f"Input {spec.name!r} element type {arr.dtype} is incompatible with {spec.dtype}.",
            details={"input": spec.name, "got_dtype": str(arr.dtype), "expected_dtype": spec.dtype},
        )

    if np.issubdtype(target_dtype, np.integer) and arr.dtype.kind == "f":
        raise ServingError(
            f"Input {spec.name!r} cannot coerce floating-point values to integer {spec.dtype}.",
            details={"input": spec.name},
        )

    try:
        typed = arr.astype(target_dtype, copy=False)
    except (TypeError, ValueError) as exc:
        raise ServingError(
            f"Input {spec.name!r} could not be converted to {spec.dtype}: {exc}",
            details={"input": spec.name},
        ) from exc

    if np.issubdtype(target_dtype, np.floating) and not np.all(np.isfinite(typed)):
        raise ServingError(
            f"Input {spec.name!r} contains non-finite values (NaN or Inf).",
            details={"input": spec.name},
        )

    if typed.ndim != len(spec.shape):
        raise ServingError(
            f"Input {spec.name!r} rank mismatch: expected {len(spec.shape)}D ({spec.shape}), "
            f"got {typed.ndim}D ({list(typed.shape)}).",
            details={"input": spec.name, "expected": spec.shape, "actual": list(typed.shape)},
        )

    for axis, (exp_dim, act_dim) in enumerate(zip(spec.shape, typed.shape, strict=True)):
        if exp_dim <= 0:
            if act_dim < 1:
                raise ServingError(
                    f"Input {spec.name!r} dynamic axis {axis} must be >= 1, got {act_dim}.",
                    details={"input": spec.name},
                )
        elif act_dim != exp_dim:
            raise ServingError(
                f"Input {spec.name!r} shape mismatch on axis {axis}: "
                f"expected {spec.shape}, got {list(typed.shape)}.",
                details={"input": spec.name, "expected": spec.shape, "actual": list(typed.shape)},
            )

    return np.ascontiguousarray(typed)


class InputPreprocessor(Protocol):
    """Protocol for framework-independent input preprocessors aligned with PreprocessSpec."""

    adapter_name: str

    def prepare_inputs(self, raw_inputs: dict[str, Any]) -> dict[str, np.ndarray]:
        """Convert and validate raw request inputs into contiguous NumPy arrays."""


class TensorPreprocessor:
    """Preprocessor validating generic tensor inputs matching declared ``ModelIOSpec``."""

    adapter_name: str = "tensor"

    def __init__(self, spec: PreprocessSpec, io_spec: ModelIOSpec) -> None:
        for step in spec.steps:
            if step.kind not in ("identity", "augmentation"):
                raise DeploymentPackageError(
                    f"Unsupported tensor preprocessing step kind {step.kind!r} "
                    f"(pipeline={spec.pipeline_name!r}).",
                    details={"step": step.name, "kind": step.kind},
                )
        self._io_spec = io_spec

    def prepare_inputs(self, raw_inputs: dict[str, Any]) -> dict[str, np.ndarray]:
        expected_names = {s.name for s in self._io_spec.inputs}
        unexpected = sorted(set(raw_inputs.keys()) - expected_names)
        if unexpected:
            raise ServingError(
                f"Unexpected input keys {unexpected}; expected {sorted(expected_names)}.",
                details={"unexpected_inputs": unexpected},
            )

        prepared: dict[str, np.ndarray] = {}
        for spec in self._io_spec.inputs:
            if spec.name not in raw_inputs:
                raise ServingError(
                    f"Missing required model input {spec.name!r}.",
                    details={"missing_input": spec.name},
                )
            prepared[spec.name] = coerce_and_validate_tensor(raw_inputs[spec.name], spec)
        return prepared


class ImageClassificationPreprocessor:
    """PIL + NumPy image preprocessor matching ``modelship.preprocess.transforms``."""

    adapter_name: str = "image_classification"

    def __init__(
        self,
        spec: PreprocessSpec,
        io_spec: ModelIOSpec,
        *,
        max_image_pixels: int = DEFAULT_MAX_IMAGE_PIXELS,
    ) -> None:
        if len(io_spec.inputs) != 1:
            raise DeploymentPackageError(
                "ImageClassificationPreprocessor supports single image-tensor input only."
            )
        if max_image_pixels < 1:
            raise DeploymentPackageError("max_image_pixels must be positive.")
        in_spec = io_spec.inputs[0]
        if len(in_spec.shape) != 4 or in_spec.shape[1] != 3:
            raise DeploymentPackageError(
                f"Declared image input shape {in_spec.shape} is incompatible with RGB CHW image "
                "preprocessing."
            )

        self._in_spec = in_spec
        self._max_image_pixels = int(max_image_pixels)
        self._exif_transpose = True
        self._shorter_side: int | None = None
        self._crop_width: int | None = None
        self._crop_height: int | None = None
        self._seen_norm = False

        for step in spec.steps:
            if step.kind == "augmentation":
                continue
            if step.kind == "image_decode":
                if step.params.get("color_mode") != "RGB":
                    raise DeploymentPackageError(
                        f"Unsupported image color_mode: {step.params.get('color_mode')!r}."
                    )
                self._exif_transpose = bool(step.params.get("exif_transpose", True))
            elif step.kind == "resize":
                ss = step.params.get("shorter_side")
                if not isinstance(ss, int) or ss < 1:
                    raise DeploymentPackageError(f"Invalid resize shorter_side: {ss!r}")
                self._shorter_side = ss
            elif step.kind == "crop":
                w = step.params.get("width")
                h = step.params.get("height")
                if not isinstance(w, int) or not isinstance(h, int) or w < 1 or h < 1:
                    raise DeploymentPackageError(
                        f"Invalid crop dimensions: width={w!r}, height={h!r}"
                    )
                self._crop_width = w
                self._crop_height = h
            elif step.kind == "normalize":
                if (
                    step.params.get("preset") != "IMAGENET1K_V1"
                    or step.params.get("rescale_0_1") is not True
                ):
                    raise DeploymentPackageError(f"Unsupported normalize parameters: {step.params}")
                self._seen_norm = True
            else:
                raise DeploymentPackageError(
                    f"Unsupported image preprocessing step kind {step.kind!r}.",
                    details={"step": step.name, "kind": step.kind},
                )

        if self._shorter_side is None or self._crop_width is None or self._crop_height is None:
            raise DeploymentPackageError(
                "Image preprocessing specification is missing required resize/crop parameters."
            )
        if not self._seen_norm:
            raise DeploymentPackageError(
                "Image preprocessing specification is missing declared normalization step."
            )
        if in_spec.shape[2] > 0 and in_spec.shape[2] != self._crop_height:
            raise DeploymentPackageError(
                f"Preprocess crop height {self._crop_height} disagrees with model input shape "
                f"{in_spec.shape}."
            )
        if in_spec.shape[3] > 0 and in_spec.shape[3] != self._crop_width:
            raise DeploymentPackageError(
                f"Preprocess crop width {self._crop_width} disagrees with model input shape "
                f"{in_spec.shape}."
            )

    def _decode_bounded_image(self, b64_payload: str) -> tuple[np.ndarray, int]:
        try:
            raw_bytes = base64.b64decode(b64_payload, validate=True)
        except (ValueError, SyntaxError) as exc:
            raise ServingError(f"Invalid base64 image payload: {type(exc).__name__}") from exc

        try:
            img: Image.Image | None = None
            oriented: Image.Image | None = None
            try:
                # Hold _PIL_LIMIT_LOCK only for shared Image.MAX_IMAGE_PIXELS & header checks
                # so EXIF transposition and RGB decoding run concurrently across threads.
                with _PIL_LIMIT_LOCK:
                    prev_limit = Image.MAX_IMAGE_PIXELS
                    effective_limit = (
                        self._max_image_pixels
                        if prev_limit is None
                        else min(prev_limit, self._max_image_pixels)
                    )
                    Image.MAX_IMAGE_PIXELS = effective_limit
                    try:
                        with warnings.catch_warnings():
                            warnings.simplefilter("error", Image.DecompressionBombWarning)
                            img = Image.open(io.BytesIO(raw_bytes))
                            w, h = img.size
                    finally:
                        Image.MAX_IMAGE_PIXELS = prev_limit

                if w <= 0 or h <= 0:
                    raise ServingError("Image has non-positive dimensions.")
                pixel_count = w * h
                if pixel_count > self._max_image_pixels:
                    raise ServingError(
                        f"Image pixel count ({pixel_count}) exceeds maximum allowed "
                        f"limit ({self._max_image_pixels})."
                    )

                with warnings.catch_warnings():
                    warnings.simplefilter("error", Image.DecompressionBombWarning)
                    oriented = ImageOps.exif_transpose(img) if self._exif_transpose else img
                    rgb = oriented.convert("RGB")
            finally:
                if oriented is not None and oriented is not img:
                    oriented.close()
                if img is not None:
                    img.close()
        except ServingError:
            raise
        except (
            Image.DecompressionBombError,
            Image.DecompressionBombWarning,
            ValueError,
            UnidentifiedImageError,
            OSError,
            SyntaxError,
        ) as exc:
            raise ServingError(f"Invalid or unsafe image payload: {type(exc).__name__}") from exc

        assert self._shorter_side is not None
        assert self._crop_width is not None
        assert self._crop_height is not None

        rw_in, rh_in = rgb.size
        if rw_in <= 0 or rh_in <= 0:
            raise ServingError("Image has non-positive dimensions.")
        # Match torchvision.transforms.Resize(shorter_side) aspect-preserving scaling
        if rw_in < rh_in:
            new_w = self._shorter_side
            new_h = int(self._shorter_side * rh_in / rw_in)
        else:
            new_h = self._shorter_side
            new_w = int(self._shorter_side * rw_in / rh_in)
        resized = rgb.resize((new_w, new_h), Image.Resampling.BILINEAR)

        # Match torchvision.transforms.CenterCrop((crop_height, crop_width))
        rw, rh = resized.size
        left = int(round((rw - self._crop_width) / 2.0))
        top = int(round((rh - self._crop_height) / 2.0))
        cropped = resized.crop((left, top, left + self._crop_width, top + self._crop_height))

        arr = np.asarray(cropped, dtype=np.float32) / 255.0  # HWC in [0, 1]
        chw = np.transpose(arr, (2, 0, 1))
        return (chw - IMAGENET_MEAN) / IMAGENET_STD, pixel_count

    def _transform_single_b64(self, b64_payload: str) -> np.ndarray:
        tensor, _ = self._decode_bounded_image(b64_payload)
        return tensor

    def prepare_inputs(self, raw_inputs: dict[str, Any]) -> dict[str, np.ndarray]:
        feat_name = self._in_spec.name
        if "images_base64" in raw_inputs:
            if set(raw_inputs.keys()) != {"images_base64"}:
                raise ServingError("Do not mix 'images_base64' with other input keys.")
            items = raw_inputs["images_base64"]
            if (
                not isinstance(items, list)
                or not items
                or not all(isinstance(x, str) for x in items)
            ):
                raise ServingError("'images_base64' must be a non-empty list of base64 strings.")
            batch_pixel_budget = self._max_image_pixels * 4
            cumulative_pixels = 0
            tensors: list[np.ndarray] = []
            for item in items:
                tensor, px = self._decode_bounded_image(item)
                cumulative_pixels += px
                if cumulative_pixels > batch_pixel_budget:
                    raise ServingError(
                        f"Batch image pixel total ({cumulative_pixels}) exceeds maximum allowed "
                        f"budget ({batch_pixel_budget})."
                    )
                tensors.append(tensor)
            batch = np.stack(tensors, axis=0)
            return {feat_name: np.ascontiguousarray(batch.astype(np.float32, copy=False))}

        if set(raw_inputs.keys()) != {feat_name}:
            raise ServingError(
                f"Expected input key {feat_name!r} or 'images_base64', "
                f"got {sorted(raw_inputs.keys())}."
            )
        return {feat_name: coerce_and_validate_tensor(raw_inputs[feat_name], self._in_spec)}


def build_preprocessor(
    spec: PreprocessSpec,
    io_spec: ModelIOSpec,
    *,
    max_image_pixels: int = DEFAULT_MAX_IMAGE_PIXELS,
) -> InputPreprocessor:
    """Build a strict, fail-closed ``InputPreprocessor`` matching ``spec`` and ``io_spec``."""
    kinds = {step.kind for step in spec.steps}
    if kinds & {"image_decode", "resize", "crop", "normalize"}:
        return ImageClassificationPreprocessor(spec, io_spec, max_image_pixels=max_image_pixels)
    return TensorPreprocessor(spec, io_spec)
