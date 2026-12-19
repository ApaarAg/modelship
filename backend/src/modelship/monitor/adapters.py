"""Extensible, PyTorch-free input, output, and evaluation monitoring adapters."""

import hashlib
import math
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any, Literal, Protocol

import numpy as np

from modelship.contracts.models import ModelIOSpec
from modelship.exceptions import MonitoringError
from modelship.monitor.models import (
    CategoricalFeatureSummary,
    InputBatchSummary,
    NumericFeatureSummary,
    PredictionBatchSummary,
    PredictionOutcomeItem,
)

_QUANTILE_LEVELS: tuple[tuple[str, float], ...] = (
    ("p10", 0.10),
    ("p25", 0.25),
    ("p50", 0.50),
    ("p75", 0.75),
    ("p90", 0.90),
)


def _split_numeric_sequence(
    raw_values: Any,
    *,
    nan_as_missing: bool,
) -> tuple[np.ndarray, int, int, int]:
    """Classify numeric-like 1D sequence elements into finite, missing, and non-finite."""
    if isinstance(raw_values, np.ndarray):
        flat = raw_values.reshape(-1)
        total = int(flat.size)
        if total == 0:
            return np.empty(0, dtype=np.float64), 0, 0, 0
        if np.issubdtype(flat.dtype, np.bool_):
            raise MonitoringError("Boolean array cannot be summarized as continuous numeric data.")
        if np.issubdtype(flat.dtype, np.number):
            as_float = flat.astype(np.float64, copy=False)
            nan_mask = np.isnan(as_float)
            inf_mask = np.isinf(as_float)
            missing_count = int(np.sum(nan_mask)) if nan_as_missing else 0
            non_finite_count = int(np.sum(inf_mask)) + (
                0 if nan_as_missing else int(np.sum(nan_mask))
            )
            finite_mask = np.isfinite(as_float)
            return as_float[finite_mask], total, missing_count, non_finite_count
        items = flat.tolist()
    elif isinstance(raw_values, Sequence) and not isinstance(raw_values, (str, bytes)):
        items = list(raw_values)
    else:
        raise MonitoringError(
            f"Unsupported numeric values container type: {type(raw_values).__name__}"
        )

    total = len(items)
    finite_vals: list[float] = []
    missing_count = 0
    non_finite_count = 0

    for item in items:
        if item is None or (isinstance(item, str) and not item.strip()):
            missing_count += 1
            continue
        if isinstance(item, bool):
            raise MonitoringError("Boolean scalar cannot be summarized as continuous numeric data.")
        try:
            num = float(item)
        except (TypeError, ValueError) as exc:
            raise MonitoringError(f"Non-numeric element in numeric feature: {item!r}") from exc
        if np.isnan(num):
            if nan_as_missing:
                missing_count += 1
            else:
                non_finite_count += 1
        elif np.isinf(num):
            non_finite_count += 1
        else:
            finite_vals.append(num)

    return np.asarray(finite_vals, dtype=np.float64), total, missing_count, non_finite_count


def _build_bin_edges(finite: np.ndarray, *, num_bins: int) -> list[float]:
    if finite.size == 0:
        return []
    raw_edges = np.quantile(finite, np.linspace(0.0, 1.0, num_bins + 1))
    unique_edges = np.unique(raw_edges.astype(np.float64))
    if unique_edges.size < 2:
        val = float(unique_edges[0])
        span = max(abs(val) * 0.05, 0.5)
        tol = max(abs(val) * 1e-9, 1e-12)
        return [val - span, val - tol, val + tol, val + span]
    return [float(x) for x in unique_edges]


def summarize_numeric_values(
    feature_name: str,
    raw_values: Any,
    *,
    bin_edges: Sequence[float] | None = None,
    num_bins: int = 10,
    nan_as_missing: bool = True,
) -> NumericFeatureSummary:
    """Create a privacy-safe ``NumericFeatureSummary`` preserving missing & non-finite counts."""
    finite, total, missing_count, non_finite_count = _split_numeric_sequence(
        raw_values, nan_as_missing=nan_as_missing
    )
    valid_count = int(finite.size)

    if valid_count == 0:
        edges = [float(x) for x in bin_edges] if bin_edges else []
        counts = [0] * (len(edges) - 1) if len(edges) >= 2 else []
        return NumericFeatureSummary(
            feature_name=feature_name,
            sample_count=total,
            valid_count=0,
            missing_count=missing_count,
            non_finite_count=non_finite_count,
            bin_edges=edges,
            bin_counts=counts,
        )

    edges_list = (
        [float(x) for x in bin_edges]
        if bin_edges is not None and len(bin_edges) >= 2
        else _build_bin_edges(finite, num_bins=num_bins)
    )
    clipped = np.clip(finite, edges_list[0], edges_list[-1])
    hist_counts, _ = np.histogram(clipped, bins=np.asarray(edges_list, dtype=np.float64))

    quantiles = {label: float(np.quantile(finite, q)) for label, q in _QUANTILE_LEVELS}
    return NumericFeatureSummary(
        feature_name=feature_name,
        sample_count=total,
        valid_count=valid_count,
        missing_count=missing_count,
        non_finite_count=non_finite_count,
        min_value=float(np.min(finite)),
        max_value=float(np.max(finite)),
        mean=float(np.mean(finite)),
        std=float(np.std(finite, ddof=0)),
        quantiles=quantiles,
        bin_edges=edges_list,
        bin_counts=[int(c) for c in hist_counts.tolist()],
    )


def summarize_categorical_values(
    feature_name: str,
    raw_values: Sequence[Any] | np.ndarray,
    *,
    max_categories: int = 64,
    reference_categories: Sequence[str] | None = None,
    allowed_values: Sequence[str] | None = None,
    redact_unapproved: bool = False,
) -> CategoricalFeatureSummary:
    """Create a bounded ``CategoricalFeatureSummary`` with PII-safe hashing & stable buckets."""
    items = raw_values.tolist() if isinstance(raw_values, np.ndarray) else list(raw_values)
    total = len(items)
    missing = 0
    counter: Counter[str] = Counter()
    allowed_set = set(allowed_values) if allowed_values is not None else None

    for val in items:
        if (
            val is None
            or (isinstance(val, str) and not val.strip())
            or (isinstance(val, float) and np.isnan(val))
        ):
            missing += 1
        else:
            raw_str = str(val)
            if redact_unapproved and (allowed_set is None or raw_str not in allowed_set):
                key = f"tok_{hashlib.sha256(raw_str.encode('utf-8')).hexdigest()[:12]}"
            else:
                key = raw_str
            counter[key] += 1

    valid = total - missing
    overflow_count = 0
    if reference_categories is not None:
        ref_keys = sorted(set(reference_categories))
        counts = {k: int(counter.get(k, 0)) for k in ref_keys}
        overflow_count = sum(cnt for k, cnt in counter.items() if k not in counts)
    elif allowed_set is not None:
        kept_keys = sorted(allowed_set)
        counts = {k: int(counter.get(k, 0)) for k in kept_keys}
        overflow_count = sum(cnt for k, cnt in counter.items() if k not in counts)
    elif len(counter) > max_categories:
        if "__other__" in counter:
            # Keep literal "__other__" separate from genuine overflow tail
            kept = dict(counter.most_common(max_categories))
            overflow_count = sum(counter.values()) - sum(kept.values())
            counts = dict(sorted(kept.items()))
        else:
            top_items = counter.most_common(max(1, max_categories - 1))
            kept = dict(top_items)
            kept["__other__"] = sum(counter.values()) - sum(kept.values())
            counts = dict(sorted(kept.items()))
    else:
        counts = dict(sorted(counter.items()))

    return CategoricalFeatureSummary(
        feature_name=feature_name,
        sample_count=total,
        valid_count=valid,
        missing_count=missing,
        counts=counts,
        overflow_count=overflow_count,
    )


class InputSummaryAdapter(Protocol):
    """Extensible protocol for summarizing model inputs without storing raw payloads."""

    adapter_name: str

    def summarize_inputs(
        self,
        inputs: Mapping[str, Any],
        *,
        io_spec: ModelIOSpec | None = None,
        reference_summary: InputBatchSummary | None = None,
    ) -> InputBatchSummary:
        """Compute bounded privacy-safe numeric/categorical summaries per feature."""


class TabularNumericInputAdapter:
    """Adapter summarizing 1D/2D numeric or categorical named tabular/vector inputs."""

    adapter_name: str = "tabular_numeric"

    def __init__(
        self,
        *,
        max_features: int = 128,
        num_bins: int = 10,
        allow_raw_categorical_keys: bool = False,
        allowed_categorical_features: Sequence[str] | Mapping[str, Sequence[str]] | None = None,
    ) -> None:
        self.max_features = max_features
        self.num_bins = num_bins
        self.allow_raw_categorical_keys = allow_raw_categorical_keys
        self.allowed_categorical_features = allowed_categorical_features

    def _categorical_policy(
        self,
        feature_name: str,
        ref_feat: NumericFeatureSummary | CategoricalFeatureSummary | None,
    ) -> tuple[list[str] | None, list[str] | None, bool]:
        ref_cats = (
            list(ref_feat.counts.keys())
            if isinstance(ref_feat, CategoricalFeatureSummary)
            else None
        )
        allowed_vals: list[str] | None = None
        redact = not self.allow_raw_categorical_keys
        if isinstance(self.allowed_categorical_features, Mapping):
            if feature_name in self.allowed_categorical_features:
                allowed_vals = [str(v) for v in self.allowed_categorical_features[feature_name]]
                redact = False
        elif self.allowed_categorical_features is not None and feature_name in set(
            self.allowed_categorical_features
        ):
            redact = False
        return ref_cats, allowed_vals, redact

    def summarize_inputs(
        self,
        inputs: Mapping[str, Any],
        *,
        io_spec: ModelIOSpec | None = None,
        reference_summary: InputBatchSummary | None = None,
    ) -> InputBatchSummary:
        _ = io_spec
        if not inputs:
            return InputBatchSummary(adapter_name=self.adapter_name, sample_count=0, features={})

        features: dict[str, NumericFeatureSummary | CategoricalFeatureSummary] = {}
        ref_feats = reference_summary.features if reference_summary is not None else {}
        sample_counts: list[int] = []
        shapes_meta: dict[str, list[int]] = {}

        for input_name in sorted(inputs.keys()):
            raw = inputs[input_name]
            if isinstance(raw, np.ndarray):
                shapes_meta[input_name] = list(raw.shape)
                n_rows = int(raw.shape[0]) if raw.ndim >= 1 else (1 if raw.size > 0 else 0)
                sample_counts.append(n_rows)
                if raw.ndim <= 1:
                    ref = ref_feats.get(input_name)
                    edges = ref.bin_edges if isinstance(ref, NumericFeatureSummary) else None
                    if np.issubdtype(raw.dtype, np.str_) or raw.dtype == np.object_:
                        ref_cats, allowed_vals, redact = self._categorical_policy(input_name, ref)
                        features[input_name] = summarize_categorical_values(
                            input_name,
                            raw,
                            reference_categories=ref_cats,
                            allowed_values=allowed_vals,
                            redact_unapproved=redact,
                        )
                    else:
                        features[input_name] = summarize_numeric_values(
                            input_name,
                            raw.reshape(-1),
                            bin_edges=edges,
                            num_bins=self.num_bins,
                        )
                elif raw.ndim == 2:
                    cols = min(int(raw.shape[1]), max(1, self.max_features - len(features)))
                    for col_idx in range(cols):
                        col_name = f"{input_name}[{col_idx}]"
                        ref = ref_feats.get(col_name)
                        edges = ref.bin_edges if isinstance(ref, NumericFeatureSummary) else None
                        features[col_name] = summarize_numeric_values(
                            col_name,
                            raw[:, col_idx],
                            bin_edges=edges,
                            num_bins=self.num_bins,
                        )
                else:
                    # High-rank tensor fallback: summarize per-sample mean & norm
                    flat_samples = raw.reshape(n_rows, -1) if n_rows > 0 else np.empty((0, 0))
                    mean_key = f"{input_name}_mean"
                    norm_key = f"{input_name}_l2_norm"
                    means = (
                        np.mean(flat_samples.astype(np.float64), axis=1)
                        if flat_samples.size > 0
                        else np.empty(0, dtype=np.float64)
                    )
                    norms = (
                        np.linalg.norm(flat_samples.astype(np.float64), axis=1)
                        if flat_samples.size > 0
                        else np.empty(0, dtype=np.float64)
                    )
                    features[mean_key] = summarize_numeric_values(
                        mean_key,
                        means,
                        bin_edges=(
                            ref_feats[mean_key].bin_edges
                            if isinstance(ref_feats.get(mean_key), NumericFeatureSummary)
                            else None
                        ),
                        num_bins=self.num_bins,
                    )
                    features[norm_key] = summarize_numeric_values(
                        norm_key,
                        norms,
                        bin_edges=(
                            ref_feats[norm_key].bin_edges
                            if isinstance(ref_feats.get(norm_key), NumericFeatureSummary)
                            else None
                        ),
                        num_bins=self.num_bins,
                    )
                if len(features) >= self.max_features:
                    break
            elif isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)):
                sample_counts.append(len(raw))
                first_non_null = next((x for x in raw if x is not None), None)
                if isinstance(first_non_null, (str, bool)):
                    ref = ref_feats.get(input_name)
                    ref_cats, allowed_vals, redact = self._categorical_policy(input_name, ref)
                    features[input_name] = summarize_categorical_values(
                        input_name,
                        raw,
                        reference_categories=ref_cats,
                        allowed_values=allowed_vals,
                        redact_unapproved=redact,
                    )
                elif isinstance(first_non_null, Sequence):
                    arr = np.asarray(raw, dtype=np.float64)
                    shapes_meta[input_name] = list(arr.shape)
                    if arr.ndim == 2:
                        cols = min(int(arr.shape[1]), max(1, self.max_features - len(features)))
                        for col_idx in range(cols):
                            col_name = f"{input_name}[{col_idx}]"
                            ref = ref_feats.get(col_name)
                            edges = (
                                ref.bin_edges if isinstance(ref, NumericFeatureSummary) else None
                            )
                            features[col_name] = summarize_numeric_values(
                                col_name,
                                arr[:, col_idx],
                                bin_edges=edges,
                                num_bins=self.num_bins,
                            )
                else:
                    ref = ref_feats.get(input_name)
                    edges = ref.bin_edges if isinstance(ref, NumericFeatureSummary) else None
                    features[input_name] = summarize_numeric_values(
                        input_name,
                        raw,
                        bin_edges=edges,
                        num_bins=self.num_bins,
                    )
                if len(features) >= self.max_features:
                    break

        return InputBatchSummary(
            adapter_name=self.adapter_name,
            sample_count=max(sample_counts) if sample_counts else 0,
            features=features,
            metadata={"input_shapes": shapes_meta},
        )


class ImageStatsInputAdapter:
    """Privacy-safe adapter deriving per-channel pixel/spatial statistics from 4D image tensors."""

    adapter_name: str = "image_stats"

    def __init__(self, *, num_bins: int = 10) -> None:
        self.num_bins = num_bins

    def summarize_inputs(
        self,
        inputs: Mapping[str, Any],
        *,
        io_spec: ModelIOSpec | None = None,
        reference_summary: InputBatchSummary | None = None,
    ) -> InputBatchSummary:
        _ = io_spec
        if not inputs:
            return InputBatchSummary(adapter_name=self.adapter_name, sample_count=0, features={})

        ref_feats = reference_summary.features if reference_summary is not None else {}
        features: dict[str, NumericFeatureSummary | CategoricalFeatureSummary] = {}
        total_samples = 0
        image_shapes: dict[str, list[int]] = {}

        for name in sorted(inputs.keys()):
            raw = inputs[name]
            arr = np.asarray(raw)
            if arr.ndim != 4:
                # Non-image auxiliary input handled generically
                sub = TabularNumericInputAdapter(num_bins=self.num_bins).summarize_inputs(
                    {name: arr}, reference_summary=reference_summary
                )
                features.update(sub.features)
                total_samples = max(total_samples, sub.sample_count)
                continue

            image_shapes[name] = list(arr.shape)
            n, channels, height, width = arr.shape
            total_samples = max(total_samples, int(n))
            arr_f = arr.astype(np.float64, copy=False)

            if n == 0:
                for ch in range(channels):
                    for stat_suffix in ("mean", "std"):
                        key = f"{name}_ch{ch}_{stat_suffix}"
                        features[key] = NumericFeatureSummary(
                            feature_name=key,
                            sample_count=0,
                            valid_count=0,
                            missing_count=0,
                            non_finite_count=0,
                        )
                continue

            # Detect per-sample non-finite slices cleanly across NCHW
            flat_spatial = arr_f.reshape(n, channels, -1)
            for ch in range(channels):
                ch_vals = flat_spatial[:, ch, :]  # [N, H*W]
                finite_rows = np.all(np.isfinite(ch_vals), axis=1)
                ch_means = np.where(
                    finite_rows,
                    np.mean(np.where(finite_rows[:, None], ch_vals, 0.0), axis=1),
                    np.nan,
                )
                ch_stds = np.where(
                    finite_rows,
                    np.std(np.where(finite_rows[:, None], ch_vals, 0.0), axis=1),
                    np.nan,
                )
                for suffix, vec in (("mean", ch_means), ("std", ch_stds)):
                    key = f"{name}_ch{ch}_{suffix}"
                    ref = ref_feats.get(key)
                    edges = ref.bin_edges if isinstance(ref, NumericFeatureSummary) else None
                    features[key] = summarize_numeric_values(
                        key,
                        vec,
                        bin_edges=edges,
                        num_bins=self.num_bins,
                        nan_as_missing=False,
                    )

            height_key = f"{name}_height"
            width_key = f"{name}_width"
            features[height_key] = summarize_numeric_values(
                height_key,
                np.full(n, float(height)),
                bin_edges=(
                    ref_feats[height_key].bin_edges
                    if isinstance(ref_feats.get(height_key), NumericFeatureSummary)
                    else None
                ),
                num_bins=min(4, self.num_bins),
            )
            features[width_key] = summarize_numeric_values(
                width_key,
                np.full(n, float(width)),
                bin_edges=(
                    ref_feats[width_key].bin_edges
                    if isinstance(ref_feats.get(width_key), NumericFeatureSummary)
                    else None
                ),
                num_bins=min(4, self.num_bins),
            )

        return InputBatchSummary(
            adapter_name=self.adapter_name,
            sample_count=total_samples,
            features=features,
            metadata={"image_shapes": image_shapes, "raw_images_stored": False},
        )


def _infer_sequence_rank(value: Any) -> int:
    if isinstance(value, np.ndarray):
        return int(value.ndim)
    rank = 0
    cur = value
    while isinstance(cur, Sequence) and not isinstance(cur, (str, bytes, bytearray)):
        rank += 1
        if not cur or rank >= 5:
            break
        cur = cur[0]
    return rank


class AutoInputSummaryAdapter:
    """Automatic dispatcher delegating 4D tensors to ImageStatsInputAdapter and <=2D to Tabular."""

    adapter_name: str = "auto_input"

    def __init__(
        self,
        *,
        num_bins: int = 10,
        max_features: int = 128,
        allow_raw_categorical_keys: bool = False,
        allowed_categorical_features: Sequence[str] | Mapping[str, Sequence[str]] | None = None,
    ) -> None:
        self._image = ImageStatsInputAdapter(num_bins=num_bins)
        self._tabular = TabularNumericInputAdapter(
            max_features=max_features,
            num_bins=num_bins,
            allow_raw_categorical_keys=allow_raw_categorical_keys,
            allowed_categorical_features=allowed_categorical_features,
        )

    def summarize_inputs(
        self,
        inputs: Mapping[str, Any],
        *,
        io_spec: ModelIOSpec | None = None,
        reference_summary: InputBatchSummary | None = None,
    ) -> InputBatchSummary:
        has_4d = False
        if reference_summary is not None and reference_summary.adapter_name == "image_stats":
            has_4d = True
        if not has_4d:
            for val in inputs.values():
                if _infer_sequence_rank(val) == 4:
                    has_4d = True
                    break
        if not has_4d and io_spec is not None and any(len(s.shape) == 4 for s in io_spec.inputs):
            has_4d = True

        if has_4d:
            return self._image.summarize_inputs(
                inputs, io_spec=io_spec, reference_summary=reference_summary
            )
        return self._tabular.summarize_inputs(
            inputs, io_spec=io_spec, reference_summary=reference_summary
        )


def _partition_output_rows(
    outputs: Mapping[str, Any],
    *,
    flatten_extra_dims: bool = False,
) -> tuple[np.ndarray, int, int, int]:
    """Partition primary model output batch into finite matrix, total, missing, non-finite."""
    if not outputs:
        return np.empty((0, 0), dtype=np.float64), 0, 0, 0
    primary = next(iter(outputs.values()))
    if primary is None:
        return np.empty((0, 0), dtype=np.float64), 1, 1, 0

    if isinstance(primary, Sequence) and not isinstance(primary, (str, bytes)):
        seq = list(primary)
        if not seq:
            return np.empty((0, 0), dtype=np.float64), 0, 0, 0
        if any(item is None for item in seq):
            total = len(seq)
            missing_rows = sum(1 for item in seq if item is None)
            present = [item for item in seq if item is not None]
            if not present:
                return np.empty((0, 0), dtype=np.float64), total, missing_rows, 0
            arr = np.asarray(present, dtype=np.float64)
            if arr.ndim == 1:
                arr = arr.reshape(-1, 1)
            elif flatten_extra_dims and arr.ndim > 2:
                arr = arr.reshape(arr.shape[0], -1)
            finite_mask = np.all(np.isfinite(arr), axis=1)
            return (
                arr[finite_mask],
                total,
                missing_rows,
                int(np.sum(~finite_mask)),
            )

    arr = np.asarray(primary, dtype=np.float64)
    if arr.ndim == 0:
        arr = arr.reshape(1, 1)
    elif arr.ndim == 1:
        arr = arr.reshape(-1, 1)
    elif flatten_extra_dims and arr.ndim > 2:
        arr = arr.reshape(arr.shape[0], -1)

    total = int(arr.shape[0])
    if total == 0:
        return np.empty((0, arr.shape[1] if arr.ndim > 1 else 0), dtype=np.float64), 0, 0, 0

    finite_mask = np.all(np.isfinite(arr), axis=1)
    non_finite_count = int(np.sum(~finite_mask))
    return arr[finite_mask], total, 0, non_finite_count


def _stable_softmax(logits: np.ndarray) -> np.ndarray:
    shifted = logits - np.max(logits, axis=-1, keepdims=True)
    exp = np.exp(shifted)
    return exp / np.sum(exp, axis=-1, keepdims=True)


def _looks_like_probabilities(arr: np.ndarray) -> bool:
    if arr.size == 0 or arr.ndim != 2:
        return False
    if np.any(arr < -1e-6) or np.any(arr > 1.0 + 1e-6):
        return False
    if arr.shape[1] == 1:
        return True
    row_sums = np.sum(arr, axis=1)
    return bool(np.allclose(row_sums, 1.0, atol=1e-3, rtol=1e-3))


class OutputSummaryAdapter(Protocol):
    """Extensible protocol for summarizing model outputs and extracting prediction outcomes."""

    adapter_name: str

    def summarize_outputs(
        self,
        outputs: Mapping[str, Any],
        *,
        task: str = "classification",
        class_labels: Sequence[str] | None = None,
        reference_summary: PredictionBatchSummary | None = None,
        num_bins: int = 10,
    ) -> PredictionBatchSummary:
        """Compute bounded summary statistics across prediction batches."""

    def extract_prediction_outcomes(
        self,
        outputs: Mapping[str, Any],
        *,
        task: str = "classification",
        class_labels: Sequence[str] | None = None,
    ) -> list[PredictionOutcomeItem]:
        """Extract compact privacy-safe predicted labels/scalars for delayed label joining."""


def _extract_finite_rows_with_indices(
    outputs: Mapping[str, Any],
    *,
    flatten_extra_dims: bool = False,
) -> tuple[list[int], np.ndarray]:
    """Return original sample indices paired with finite 2D rows (handles scalars & None items)."""
    if not outputs:
        return [], np.empty((0, 0), dtype=np.float64)
    primary = next(iter(outputs.values()))
    if primary is None:
        return [], np.empty((0, 0), dtype=np.float64)

    if isinstance(primary, Sequence) and not isinstance(primary, (str, bytes)):
        seq = list(primary)
        if not seq:
            return [], np.empty((0, 0), dtype=np.float64)
        valid_rows: list[np.ndarray] = []
        indices: list[int] = []
        for idx, item in enumerate(seq):
            if item is None:
                continue
            row_arr = np.asarray(item, dtype=np.float64).reshape(-1)
            if row_arr.size == 0 or not np.all(np.isfinite(row_arr)):
                continue
            valid_rows.append(row_arr)
            indices.append(idx)
        if not valid_rows:
            return [], np.empty((0, 0), dtype=np.float64)
        return indices, np.stack(valid_rows, axis=0)

    arr = np.asarray(primary, dtype=np.float64)
    if arr.ndim == 0:
        arr = arr.reshape(1, 1)
    elif arr.ndim == 1:
        arr = arr.reshape(-1, 1)
    elif flatten_extra_dims and arr.ndim > 2:
        arr = arr.reshape(arr.shape[0], -1)
    if arr.shape[0] == 0:
        return [], np.empty((0, arr.shape[1] if arr.ndim > 1 else 0), dtype=np.float64)

    indices = []
    valid_rows = []
    for idx in range(arr.shape[0]):
        row = arr[idx].reshape(-1) if flatten_extra_dims else arr[idx]
        if row.size == 0 or not np.all(np.isfinite(row)):
            continue
        indices.append(idx)
        valid_rows.append(row)
    if not valid_rows:
        return [], np.empty((0, arr.shape[1] if arr.ndim > 1 else 0), dtype=np.float64)
    return indices, np.stack(valid_rows, axis=0)


def _resolve_classification_probs(
    matrix: np.ndarray,
    *,
    output_format: Literal["auto", "logits", "probabilities"] = "auto",
) -> tuple[np.ndarray, bool]:
    """Decode finite classification matrix uniformly across summaries and delayed outcomes."""
    if output_format == "probabilities":
        is_prob = True
    elif output_format == "logits":
        is_prob = False
    else:
        is_prob = _looks_like_probabilities(matrix)

    if matrix.shape[1] == 1:
        col0 = np.clip(matrix[:, 0], -60.0, 60.0) if not is_prob else matrix[:, 0]
        p1 = matrix[:, 0] if is_prob else (1.0 / (1.0 + np.exp(-col0)))
        probs = np.stack([1.0 - p1, p1], axis=1)
    else:
        probs = matrix if is_prob else _stable_softmax(matrix)
    return probs, is_prob


def _resolve_multilabel_probs(
    matrix: np.ndarray,
    *,
    output_format: Literal["auto", "logits", "probabilities"] = "auto",
) -> tuple[np.ndarray, bool]:
    """Decode finite multilabel matrix uniformly across summaries and delayed outcomes."""
    if output_format == "probabilities":
        is_prob = True
    elif output_format == "logits":
        is_prob = False
    else:
        is_prob = bool(np.all(matrix >= -1e-6) and np.all(matrix <= 1.0 + 1e-6))
    probs = matrix if is_prob else (1.0 / (1.0 + np.exp(-np.clip(matrix, -60.0, 60.0))))
    return probs, is_prob


class ClassificationOutputAdapter:
    """Output summary adapter for binary and multiclass classification (logits or probabilities)."""

    adapter_name: str = "classification"

    def __init__(
        self, *, output_format: Literal["auto", "logits", "probabilities"] = "auto"
    ) -> None:
        self.output_format: Literal["auto", "logits", "probabilities"] = output_format

    def summarize_outputs(
        self,
        outputs: Mapping[str, Any],
        *,
        task: str = "classification",
        class_labels: Sequence[str] | None = None,
        reference_summary: PredictionBatchSummary | None = None,
        num_bins: int = 10,
    ) -> PredictionBatchSummary:
        valid_arr, total, missing_count, non_finite_count = _partition_output_rows(outputs)
        valid_count = int(valid_arr.shape[0])

        if total == 0 or valid_count == 0:
            return PredictionBatchSummary(
                adapter_name=self.adapter_name,
                task=task,
                sample_count=total,
                valid_count=0,
                missing_count=missing_count,
                non_finite_count=non_finite_count,
            )

        probs, is_prob = _resolve_classification_probs(valid_arr, output_format=self.output_format)

        pred_indices = np.argmax(probs, axis=1)
        max_probs = np.max(probs, axis=1)
        clipped = np.clip(probs, 1e-12, 1.0)
        entropies = -np.sum(clipped * np.log(clipped), axis=1)

        counts: Counter[str] = Counter()
        for idx in pred_indices.tolist():
            label = (
                str(class_labels[idx])
                if class_labels is not None and 0 <= idx < len(class_labels)
                else str(idx)
            )
            counts[label] += 1

        ref_prob = reference_summary.probability_summary if reference_summary else None
        ref_ent = reference_summary.entropy_summary if reference_summary else None
        prob_summary = summarize_numeric_values(
            "max_probability",
            max_probs,
            bin_edges=ref_prob.bin_edges
            if ref_prob is not None
            else np.linspace(0.0, 1.0, num_bins + 1).tolist(),
            num_bins=num_bins,
            nan_as_missing=False,
        )
        ent_summary = summarize_numeric_values(
            "predictive_entropy",
            entropies,
            bin_edges=ref_ent.bin_edges if ref_ent is not None else None,
            num_bins=num_bins,
            nan_as_missing=False,
        )

        return PredictionBatchSummary(
            adapter_name=self.adapter_name,
            task=task,
            sample_count=total,
            valid_count=valid_count,
            missing_count=missing_count,
            non_finite_count=non_finite_count,
            predicted_class_counts=dict(sorted(counts.items())),
            probability_summary=prob_summary,
            entropy_summary=ent_summary,
            output_is_probabilities=is_prob,
        )

    def extract_prediction_outcomes(
        self,
        outputs: Mapping[str, Any],
        *,
        task: str = "classification",
        class_labels: Sequence[str] | None = None,
    ) -> list[PredictionOutcomeItem]:
        indices, matrix = _extract_finite_rows_with_indices(outputs)
        if not indices:
            return []
        probs, _ = _resolve_classification_probs(matrix, output_format=self.output_format)

        items: list[PredictionOutcomeItem] = []
        for idx, prob_row in zip(indices, probs, strict=True):
            cls_idx = int(np.argmax(prob_row))
            pred_val: int | str = (
                str(class_labels[cls_idx])
                if class_labels is not None and 0 <= cls_idx < len(class_labels)
                else cls_idx
            )
            conf = float(np.clip(prob_row[cls_idx], 0.0, 1.0))
            items.append(
                PredictionOutcomeItem(
                    sample_index=idx,
                    task=task,
                    predicted_value=pred_val,
                    confidence=conf,
                )
            )
        return items


class MultilabelOutputAdapter:
    """Output summary adapter for independent multi-label classification outputs."""

    adapter_name: str = "multilabel"

    def __init__(
        self,
        *,
        threshold: float = 0.5,
        output_format: Literal["auto", "logits", "probabilities"] = "auto",
    ) -> None:
        self.threshold = threshold
        self.output_format: Literal["auto", "logits", "probabilities"] = output_format

    def summarize_outputs(
        self,
        outputs: Mapping[str, Any],
        *,
        task: str = "multilabel",
        class_labels: Sequence[str] | None = None,
        reference_summary: PredictionBatchSummary | None = None,
        num_bins: int = 10,
    ) -> PredictionBatchSummary:
        valid_arr, total, missing_count, non_finite_count = _partition_output_rows(outputs)
        valid_count = int(valid_arr.shape[0])

        if total == 0 or valid_count == 0:
            return PredictionBatchSummary(
                adapter_name=self.adapter_name,
                task=task,
                sample_count=total,
                valid_count=0,
                missing_count=missing_count,
                non_finite_count=non_finite_count,
            )

        probs, is_prob = _resolve_multilabel_probs(valid_arr, output_format=self.output_format)
        binary_preds = (probs >= self.threshold).astype(int)

        pos_counts: dict[str, int] = {}
        num_summaries: dict[str, NumericFeatureSummary] = {}
        ref_nums = reference_summary.numeric_outputs if reference_summary else {}
        for col in range(probs.shape[1]):
            label_name = (
                str(class_labels[col])
                if class_labels is not None and col < len(class_labels)
                else f"label_{col}"
            )
            pos_counts[label_name] = int(np.sum(binary_preds[:, col]))
            ref_s = ref_nums.get(label_name)
            num_summaries[label_name] = summarize_numeric_values(
                label_name,
                probs[:, col],
                bin_edges=ref_s.bin_edges
                if ref_s is not None
                else np.linspace(0.0, 1.0, num_bins + 1).tolist(),
                num_bins=num_bins,
                nan_as_missing=False,
            )

        ref_prob = reference_summary.probability_summary if reference_summary else None
        prob_summary = summarize_numeric_values(
            "mean_positive_probability",
            np.mean(probs, axis=1),
            bin_edges=ref_prob.bin_edges
            if ref_prob is not None
            else np.linspace(0.0, 1.0, num_bins + 1).tolist(),
            num_bins=num_bins,
            nan_as_missing=False,
        )

        return PredictionBatchSummary(
            adapter_name=self.adapter_name,
            task=task,
            sample_count=total,
            valid_count=valid_count,
            missing_count=missing_count,
            non_finite_count=non_finite_count,
            probability_summary=prob_summary,
            numeric_outputs=num_summaries,
            positive_label_counts=pos_counts,
            output_is_probabilities=is_prob,
        )

    def extract_prediction_outcomes(
        self,
        outputs: Mapping[str, Any],
        *,
        task: str = "multilabel",
        class_labels: Sequence[str] | None = None,
    ) -> list[PredictionOutcomeItem]:
        _ = class_labels
        indices, matrix = _extract_finite_rows_with_indices(outputs)
        if not indices:
            return []
        probs, _ = _resolve_multilabel_probs(matrix, output_format=self.output_format)
        items: list[PredictionOutcomeItem] = []
        for idx, prob_row in zip(indices, probs, strict=True):
            flags = [int(p >= self.threshold) for p in prob_row.tolist()]
            items.append(
                PredictionOutcomeItem(
                    sample_index=idx,
                    task=task,
                    predicted_value=flags,
                    confidence=float(np.clip(np.mean(prob_row), 0.0, 1.0)),
                )
            )
        return items


class RegressionOutputAdapter:
    """Output summary adapter for continuous scalar or multi-target regression outputs."""

    adapter_name: str = "regression"

    def summarize_outputs(
        self,
        outputs: Mapping[str, Any],
        *,
        task: str = "regression",
        class_labels: Sequence[str] | None = None,
        reference_summary: PredictionBatchSummary | None = None,
        num_bins: int = 10,
    ) -> PredictionBatchSummary:
        valid_arr, total, missing_count, non_finite_count = _partition_output_rows(outputs)
        valid_count = int(valid_arr.shape[0])

        num_summaries: dict[str, NumericFeatureSummary] = {}
        ref_nums = reference_summary.numeric_outputs if reference_summary else {}
        if valid_count > 0:
            for col in range(valid_arr.shape[1]):
                t_name = f"target_{col}"
                ref_s = ref_nums.get(t_name)
                num_summaries[t_name] = summarize_numeric_values(
                    t_name,
                    valid_arr[:, col],
                    bin_edges=ref_s.bin_edges if ref_s is not None else None,
                    num_bins=num_bins,
                    nan_as_missing=False,
                )

        return PredictionBatchSummary(
            adapter_name=self.adapter_name,
            task=task,
            sample_count=total,
            valid_count=valid_count,
            missing_count=missing_count,
            non_finite_count=non_finite_count,
            numeric_outputs=num_summaries,
            output_is_probabilities=False,
        )

    def extract_prediction_outcomes(
        self,
        outputs: Mapping[str, Any],
        *,
        task: str = "regression",
        class_labels: Sequence[str] | None = None,
    ) -> list[PredictionOutcomeItem]:
        _ = class_labels
        indices, matrix = _extract_finite_rows_with_indices(outputs)
        items: list[PredictionOutcomeItem] = []
        for idx, row in zip(indices, matrix, strict=True):
            pred_val: float | list[float] = (
                float(row[0]) if row.shape[0] == 1 else [float(x) for x in row.tolist()]
            )
            items.append(
                PredictionOutcomeItem(
                    sample_index=idx,
                    task=task,
                    predicted_value=pred_val,
                    confidence=None,
                )
            )
        return items


class GenericTensorOutputAdapter:
    """Fallback model-agnostic output summary adapter for non-standard/embedding tasks."""

    adapter_name: str = "generic_tensor"

    def summarize_outputs(
        self,
        outputs: Mapping[str, Any],
        *,
        task: str = "custom",
        class_labels: Sequence[str] | None = None,
        reference_summary: PredictionBatchSummary | None = None,
        num_bins: int = 10,
    ) -> PredictionBatchSummary:
        _ = class_labels
        valid, total, missing_count, non_finite_count = _partition_output_rows(
            outputs, flatten_extra_dims=True
        )
        ref_nums = reference_summary.numeric_outputs if reference_summary else {}
        num_summaries: dict[str, NumericFeatureSummary] = {}
        if valid.shape[0] > 0:
            norms = np.linalg.norm(valid, axis=1)
            ref_s = ref_nums.get("output_l2_norm")
            num_summaries["output_l2_norm"] = summarize_numeric_values(
                "output_l2_norm",
                norms,
                bin_edges=ref_s.bin_edges if ref_s is not None else None,
                num_bins=num_bins,
                nan_as_missing=False,
            )
        return PredictionBatchSummary(
            adapter_name=self.adapter_name,
            task=task,
            sample_count=total,
            valid_count=int(valid.shape[0]),
            missing_count=missing_count,
            non_finite_count=non_finite_count,
            numeric_outputs=num_summaries,
            output_is_probabilities=False,
        )

    def extract_prediction_outcomes(
        self,
        outputs: Mapping[str, Any],
        *,
        task: str = "custom",
        class_labels: Sequence[str] | None = None,
    ) -> list[PredictionOutcomeItem]:
        _ = class_labels
        indices, matrix = _extract_finite_rows_with_indices(outputs, flatten_extra_dims=True)
        items: list[PredictionOutcomeItem] = []
        for idx, flat_row in zip(indices, matrix, strict=True):
            val = float(flat_row[0]) if flat_row.size == 1 else float(np.linalg.norm(flat_row))
            items.append(PredictionOutcomeItem(sample_index=idx, task=task, predicted_value=val))
        return items


class PerformanceEvaluationAdapter(Protocol):
    """Extensible delayed ground-truth evaluation protocol."""

    task_name: str

    def evaluate(
        self,
        y_true: Sequence[Any],
        y_pred: Sequence[Any],
        *,
        class_labels: Sequence[str] | None = None,
    ) -> tuple[dict[str, float | int | bool | None], list[str]]:
        """Return computed performance metrics and any statistical/data warnings."""


class ClassificationPerformanceAdapter:
    """Computes accuracy, macro/weighted precision, recall, and F1 without PyTorch."""

    task_name: str = "classification"

    def evaluate(
        self,
        y_true: Sequence[Any],
        y_pred: Sequence[Any],
        *,
        class_labels: Sequence[str] | None = None,
    ) -> tuple[dict[str, float | int | bool | None], list[str]]:
        if len(y_true) != len(y_pred) or not y_true:
            raise MonitoringError("Matched non-empty y_true and y_pred are required.")

        t_str = [str(v) for v in y_true]
        p_str = [str(v) for v in y_pred]
        ordered_labels = (
            [str(lbl) for lbl in class_labels]
            if class_labels is not None and len(class_labels) > 0
            else sorted(set(t_str) | set(p_str))
        )
        # Include any labels observed outside declared list safely
        extra_labels = sorted((set(t_str) | set(p_str)) - set(ordered_labels))
        labels = [*ordered_labels, *extra_labels]
        warnings: list[str] = []
        if extra_labels:
            warnings.append(
                f"Observed unexpected label values outside class_labels: {extra_labels}"
            )

        n = len(t_str)
        correct = sum(1 for t, p in zip(t_str, p_str, strict=True) if t == p)
        accuracy = correct / n

        precisions: list[float] = []
        recalls: list[float] = []
        f1s: list[float] = []
        supports: list[int] = []
        present_mask: list[bool] = []

        for lbl in labels:
            tp = sum(1 for t, p in zip(t_str, p_str, strict=True) if t == lbl and p == lbl)
            fp = sum(1 for t, p in zip(t_str, p_str, strict=True) if t != lbl and p == lbl)
            fn = sum(1 for t, p in zip(t_str, p_str, strict=True) if t == lbl and p != lbl)
            support = tp + fn
            present_mask.append((tp + fp + fn) > 0)
            prec = tp / (tp + fp) if (tp + fp) > 0 else 0.0
            rec = tp / support if support > 0 else 0.0
            f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
            precisions.append(prec)
            recalls.append(rec)
            f1s.append(f1)
            supports.append(support)

        active_indices = [i for i, present in enumerate(present_mask) if present]
        denom_classes = len(active_indices) if active_indices else len(labels)
        macro_precision = sum(precisions[i] for i in active_indices) / denom_classes
        macro_recall = sum(recalls[i] for i in active_indices) / denom_classes
        macro_f1 = sum(f1s[i] for i in active_indices) / denom_classes

        weighted_precision = sum(p * s for p, s in zip(precisions, supports, strict=True)) / n
        weighted_recall = sum(r * s for r, s in zip(recalls, supports, strict=True)) / n
        weighted_f1 = sum(f * s for f, s in zip(f1s, supports, strict=True)) / n

        return (
            {
                "accuracy": round(accuracy, 6),
                "macro_precision": round(macro_precision, 6),
                "macro_recall": round(macro_recall, 6),
                "macro_f1": round(macro_f1, 6),
                "weighted_precision": round(weighted_precision, 6),
                "weighted_recall": round(weighted_recall, 6),
                "weighted_f1": round(weighted_f1, 6),
                "total_samples": n,
                "num_classes_total": len(labels),
                "num_classes_observed": len(active_indices),
            },
            warnings,
        )


def _parse_binary_matrix(rows: Sequence[Any], *, name: str) -> np.ndarray:
    """Validate non-empty uniform 2D binary 0/1 integer rows prior to NumPy casting."""
    if isinstance(rows, np.ndarray):
        if rows.ndim != 2 or rows.shape[0] == 0 or rows.shape[1] == 0:
            raise MonitoringError(f"Multilabel {name} must be a non-empty 2D binary matrix.")
        if np.issubdtype(rows.dtype, np.bool_) or not np.issubdtype(rows.dtype, np.integer):
            raise MonitoringError(
                f"Multilabel {name} entries must be integer 0/1 values, got dtype {rows.dtype}."
            )
        if not np.all((rows == 0) | (rows == 1)):
            raise MonitoringError(f"Multilabel {name} entries must be binary (0 or 1).")
        return rows.astype(int)

    parsed_rows: list[list[int]] = []
    width: int | None = None
    for row in rows:
        if isinstance(row, (str, bytes)) or not isinstance(row, Sequence):
            raise MonitoringError(f"Multilabel {name} rows must be sequences of 0/1.")
        row_list = list(row)
        if not row_list:
            raise MonitoringError(f"Multilabel {name} rows cannot be empty.")
        if width is None:
            width = len(row_list)
        elif len(row_list) != width:
            raise MonitoringError(f"Multilabel {name} contains ragged row widths.")
        clean_row: list[int] = []
        for entry in row_list:
            if isinstance(entry, bool) or not isinstance(entry, (int, np.integer)):
                raise MonitoringError(
                    f"Multilabel {name} entries must be binary integers (0 or 1), got {entry!r}."
                )
            val = int(entry)
            if val not in (0, 1):
                raise MonitoringError(f"Multilabel {name} entries must be 0 or 1, got {val}.")
            clean_row.append(val)
        parsed_rows.append(clean_row)

    if not parsed_rows:
        raise MonitoringError(f"Multilabel {name} cannot be empty.")
    return np.asarray(parsed_rows, dtype=int)


class MultilabelPerformanceAdapter:
    """Computes subset accuracy, Hamming accuracy, and micro/macro F1 for multilabel tasks."""

    task_name: str = "multilabel"

    def evaluate(
        self,
        y_true: Sequence[Any],
        y_pred: Sequence[Any],
        *,
        class_labels: Sequence[str] | None = None,
    ) -> tuple[dict[str, float | int | bool | None], list[str]]:
        _ = class_labels
        if len(y_true) != len(y_pred) or not y_true:
            raise MonitoringError("Matched non-empty y_true and y_pred are required.")
        yt = _parse_binary_matrix(y_true, name="y_true")
        yp = _parse_binary_matrix(y_pred, name="y_pred")
        if yt.shape != yp.shape:
            raise MonitoringError(
                f"Multilabel y_true {yt.shape} and y_pred {yp.shape} must have matching shapes."
            )

        exact_match = float(np.mean(np.all(yt == yp, axis=1)))
        hamming_acc = float(np.mean(yt == yp))

        tp = float(np.sum((yt == 1) & (yp == 1)))
        fp = float(np.sum((yt == 0) & (yp == 1)))
        fn = float(np.sum((yt == 1) & (yp == 0)))
        micro_p = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        micro_r = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        micro_f1 = (2 * micro_p * micro_r / (micro_p + micro_r)) if (micro_p + micro_r) > 0 else 0.0

        f1_per_label: list[float] = []
        for col in range(yt.shape[1]):
            c_tp = float(np.sum((yt[:, col] == 1) & (yp[:, col] == 1)))
            c_fp = float(np.sum((yt[:, col] == 0) & (yp[:, col] == 1)))
            c_fn = float(np.sum((yt[:, col] == 1) & (yp[:, col] == 0)))
            c_p = c_tp / (c_tp + c_fp) if (c_tp + c_fp) > 0 else 0.0
            c_r = c_tp / (c_tp + c_fn) if (c_tp + c_fn) > 0 else 0.0
            f1_per_label.append((2 * c_p * c_r / (c_p + c_r)) if (c_p + c_r) > 0 else 0.0)

        return (
            {
                "exact_match_accuracy": round(exact_match, 6),
                "hamming_accuracy": round(hamming_acc, 6),
                "micro_precision": round(micro_p, 6),
                "micro_recall": round(micro_r, 6),
                "micro_f1": round(micro_f1, 6),
                "macro_f1": round(float(np.mean(f1_per_label)), 6),
                "num_labels": int(yt.shape[1]),
                "total_samples": int(yt.shape[0]),
            },
            [],
        )


class RegressionPerformanceAdapter:
    """Computes MAE, RMSE, MSE, and statistically valid R2 for regression targets."""

    task_name: str = "regression"

    def evaluate(
        self,
        y_true: Sequence[Any],
        y_pred: Sequence[Any],
        *,
        class_labels: Sequence[str] | None = None,
    ) -> tuple[dict[str, float | int | bool | None], list[str]]:
        _ = class_labels
        if len(y_true) != len(y_pred) or not y_true:
            raise MonitoringError("Matched non-empty y_true and y_pred are required.")
        try:
            yt = np.asarray(y_true, dtype=np.float64)
            yp = np.asarray(y_pred, dtype=np.float64)
        except (TypeError, ValueError) as exc:
            raise MonitoringError(f"Non-numeric regression labels or predictions: {exc}") from exc

        if yt.shape != yp.shape:
            raise MonitoringError(
                f"Regression ground-truth shape {yt.shape} disagrees with predictions {yp.shape}."
            )
        if not np.all(np.isfinite(yt)) or not np.all(np.isfinite(yp)):
            raise MonitoringError("Regression labels or predictions contain non-finite values.")

        diff = yt - yp
        if not np.all(np.isfinite(diff)):
            raise MonitoringError("Residual difference overflowed float64 range.")

        warnings: list[str] = []
        abs_diff = np.abs(diff)
        mae = float(np.mean(abs_diff))
        max_abs_diff = float(np.max(abs_diff)) if abs_diff.size > 0 else 0.0
        scale = max(max_abs_diff, 1.0)
        rmse = float(scale * np.sqrt(np.mean((diff / scale) ** 2)))
        with np.errstate(over="ignore", invalid="ignore"):
            raw_mse = float(np.mean(diff**2))
        mse: float | None = raw_mse if math.isfinite(raw_mse) else None
        if mse is None:
            warnings.append("MSE exceeded float64 range and was recorded as None.")

        yt_mat = yt.reshape(yt.shape[0], -1) if yt.ndim >= 2 else yt.reshape(-1, 1)
        yp_mat = yp.reshape(yp.shape[0], -1) if yp.ndim >= 2 else yp.reshape(-1, 1)
        col_means = np.mean(yt_mat, axis=0, keepdims=True)
        centered_yt = yt_mat - col_means
        col_max = max(float(np.max(np.abs(centered_yt))) if centered_yt.size else 0.0, 1.0)
        target_std = float(col_max * np.sqrt(np.mean((centered_yt / col_max) ** 2)))
        if not (math.isfinite(mae) and math.isfinite(rmse) and math.isfinite(target_std)):
            raise MonitoringError("Regression metrics overflowed float64 representation.")

        r2_val: float | None = None
        r2_computable = False
        n = int(yt_mat.shape[0])
        if n < 2:
            warnings.append("R2 requires at least 2 samples; marked None.")
        else:
            col_r2s: list[float] = []
            const_cols = 0
            for j in range(yt_mat.shape[1]):
                y_col = yt_mat[:, j]
                p_col = yp_mat[:, j]
                centered_col = y_col - np.mean(y_col)
                res_col = y_col - p_col
                col_scale = max(
                    float(np.max(np.abs(centered_col))),
                    float(np.max(np.abs(res_col))),
                    1.0,
                )
                norm_tot = float(np.sum((centered_col / col_scale) ** 2))
                raw_tot_check = float(np.sum(np.abs(centered_col)))
                if raw_tot_check <= 1e-12 or norm_tot <= 0.0:
                    const_cols += 1
                    continue
                norm_res = float(np.sum((res_col / col_scale) ** 2))
                col_r2s.append(1.0 - (norm_res / norm_tot))

            if not col_r2s:
                warnings.append("Ground-truth target variance is zero; R2 is undefined (None).")
            else:
                if const_cols > 0:
                    warnings.append(
                        f"Excluded {const_cols} zero-variance target(s) from R2 aggregation."
                    )
                r2_mean = float(np.mean(col_r2s))
                if math.isfinite(r2_mean):
                    r2_val = round(r2_mean, 6)
                    r2_computable = True
                else:
                    warnings.append("R2 overflowed float64 representation; marked None.")

        return (
            {
                "mae": round(mae, 6),
                "mse": round(mse, 6) if mse is not None else None,
                "rmse": round(rmse, 6),
                "r2": r2_val,
                "r2_computable": r2_computable,
                "target_std": round(target_std, 6),
                "total_samples": n,
            },
            warnings,
        )


class MonitoringAdapterRegistry:
    """Thread-safe registry mapping task names to extensible monitoring adapters."""

    def __init__(self) -> None:
        self._input_adapters: dict[str, InputSummaryAdapter] = {}
        self._output_adapters: dict[str, OutputSummaryAdapter] = {}
        self._eval_adapters: dict[str, PerformanceEvaluationAdapter] = {}

    def register_input_adapter(self, key: str, adapter: InputSummaryAdapter) -> None:
        self._input_adapters[key.strip().lower()] = adapter

    def register_output_adapter(self, key: str, adapter: OutputSummaryAdapter) -> None:
        self._output_adapters[key.strip().lower()] = adapter

    def register_evaluation_adapter(self, key: str, adapter: PerformanceEvaluationAdapter) -> None:
        self._eval_adapters[key.strip().lower()] = adapter

    def resolve_input_adapter(
        self, task: str, *, io_spec: ModelIOSpec | None = None
    ) -> InputSummaryAdapter:
        norm = task.strip().lower()
        if norm in self._input_adapters:
            return self._input_adapters[norm]
        if "image" in norm:
            return ImageStatsInputAdapter()
        if io_spec is not None and any(len(s.shape) == 4 for s in io_spec.inputs):
            return ImageStatsInputAdapter()
        return AutoInputSummaryAdapter()

    def resolve_output_adapter(self, task: str) -> OutputSummaryAdapter:
        norm = task.strip().lower()
        if norm in self._output_adapters:
            return self._output_adapters[norm]
        if "multilabel" in norm or "multi_label" in norm:
            return MultilabelOutputAdapter()
        if "regress" in norm:
            return RegressionOutputAdapter()
        if "class" in norm:
            return ClassificationOutputAdapter()
        return GenericTensorOutputAdapter()

    def resolve_evaluation_adapter(self, task: str) -> PerformanceEvaluationAdapter:
        norm = task.strip().lower()
        if norm in self._eval_adapters:
            return self._eval_adapters[norm]
        if "multilabel" in norm or "multi_label" in norm:
            return MultilabelPerformanceAdapter()
        if "regress" in norm:
            return RegressionPerformanceAdapter()
        if "class" in norm:
            return ClassificationPerformanceAdapter()
        raise MonitoringError(
            f"No performance evaluation adapter registered for task {task!r}; "
            "register a custom PerformanceEvaluationAdapter explicitly."
        )


def build_default_registry() -> MonitoringAdapterRegistry:
    """Create a default ``MonitoringAdapterRegistry`` preloaded with model-agnostic adapters."""
    reg = MonitoringAdapterRegistry()
    reg.register_input_adapter("image_classification", ImageStatsInputAdapter())
    reg.register_input_adapter("tabular_classification", TabularNumericInputAdapter())
    reg.register_input_adapter("tabular_regression", TabularNumericInputAdapter())
    reg.register_input_adapter("regression", TabularNumericInputAdapter())
    reg.register_output_adapter("classification", ClassificationOutputAdapter())
    reg.register_output_adapter("image_classification", ClassificationOutputAdapter())
    reg.register_output_adapter("tabular_classification", ClassificationOutputAdapter())
    reg.register_output_adapter("binary_classification", ClassificationOutputAdapter())
    reg.register_output_adapter("multilabel", MultilabelOutputAdapter())
    reg.register_output_adapter("multilabel_classification", MultilabelOutputAdapter())
    reg.register_output_adapter("regression", RegressionOutputAdapter())
    reg.register_output_adapter("tabular_regression", RegressionOutputAdapter())
    reg.register_evaluation_adapter("classification", ClassificationPerformanceAdapter())
    reg.register_evaluation_adapter("image_classification", ClassificationPerformanceAdapter())
    reg.register_evaluation_adapter("tabular_classification", ClassificationPerformanceAdapter())
    reg.register_evaluation_adapter("binary_classification", ClassificationPerformanceAdapter())
    reg.register_evaluation_adapter("multilabel", MultilabelPerformanceAdapter())
    reg.register_evaluation_adapter("multilabel_classification", MultilabelPerformanceAdapter())
    reg.register_evaluation_adapter("regression", RegressionPerformanceAdapter())
    reg.register_evaluation_adapter("tabular_regression", RegressionPerformanceAdapter())
    return reg
