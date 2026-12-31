"""Thread-safe production metrics registry, bounded online summaries, and Prometheus output."""

import math
import threading
import time
from collections import Counter, deque
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

import numpy as np

from modelship.monitor.models import (
    CategoricalFeatureSummary,
    DeploymentMetricsSummary,
    InputBatchSummary,
    LatencyPercentiles,
    NumericFeatureSummary,
    PredictionBatchSummary,
    ReferenceProfile,
)

PROMETHEUS_CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"

DEFAULT_LATENCY_BUCKETS_SECONDS: tuple[float, ...] = (
    0.001,
    0.0025,
    0.005,
    0.01,
    0.025,
    0.05,
    0.1,
    0.25,
    0.5,
    1.0,
    2.5,
    5.0,
    10.0,
)

_QUANTILES: tuple[tuple[str, float], ...] = (
    ("p10", 0.10),
    ("p25", 0.25),
    ("p50", 0.50),
    ("p75", 0.75),
    ("p90", 0.90),
)

KNOWN_HTTP_METHODS: frozenset[str] = frozenset(
    {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}
)

ALLOWED_PATH_TEMPLATES: frozenset[str] = frozenset(
    {
        "/health/live",
        "/health/ready",
        "/v1/model",
        "/v1/predict",
        "/metrics",
        "/v1/monitoring/status",
        "/_unmatched",
    }
)


def _sanitize_label(value: str | None, *, default: str = "unknown", max_len: int = 128) -> str:
    if value is None:
        return default
    cleaned = str(value).replace("\r", " ").replace("\n", " ").strip()
    if not cleaned:
        return default
    return cleaned[:max_len]


def normalize_path_template(path_template: str | None) -> str:
    """Restrict HTTP route labels to known bounded templates to prevent cardinality explosion."""
    if not path_template:
        return "/_unmatched"
    if path_template in ALLOWED_PATH_TEMPLATES:
        return path_template
    return "/_unmatched"


def _prom_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _format_labels(labels: dict[str, str]) -> str:
    if not labels:
        return ""
    pairs = [f'{k}="{_prom_escape(v)}"' for k, v in sorted(labels.items())]
    return "{" + ",".join(pairs) + "}"


def _format_float(val: float) -> str:
    if not math.isfinite(val):
        return "0"
    if val == 0.0:
        return "0"
    return f"{val:.6g}"


@dataclass(frozen=True, slots=True)
class DeploymentIdentity:
    """Bounded identity label set for one active serving deployment."""

    deployment_id: str = "unassigned"
    release_id: str = "unloaded"
    environment: str = "unknown"
    model_name: str = "unknown"
    model_version: str = "unknown"
    task: str = "unknown"
    runtime_backend: str = "unknown"

    def sanitized(self) -> "DeploymentIdentity":
        return DeploymentIdentity(
            deployment_id=_sanitize_label(self.deployment_id, default="unassigned"),
            release_id=_sanitize_label(self.release_id, default="unloaded"),
            environment=_sanitize_label(self.environment, default="unknown"),
            model_name=_sanitize_label(self.model_name, default="unknown"),
            model_version=_sanitize_label(self.model_version, default="unknown"),
            task=_sanitize_label(self.task, default="unknown"),
            runtime_backend=_sanitize_label(self.runtime_backend, default="unknown"),
        )

    def core_labels(self) -> dict[str, str]:
        return {
            "deployment_id": self.deployment_id,
            "release_id": self.release_id,
            "environment": self.environment,
            "model_version": self.model_version,
            "task": self.task,
        }


class _DeploymentCounters:
    """Mutable per-deployment metric container guarded by the parent registry lock."""

    def __init__(
        self,
        identity: DeploymentIdentity,
        *,
        window_size: int,
        throughput_window_seconds: float,
    ) -> None:
        self.identity = identity
        self.window_size = window_size
        self.throughput_window_seconds = throughput_window_seconds

        self.total_requests: int = 0
        self.successful_predictions: int = 0
        self.failed_predictions: int = 0
        self.total_items_success: int = 0
        self.total_items_error: int = 0
        self.persistence_failures: dict[str, int] = {}
        self.http_errors: dict[tuple[str, str, str], int] = {}

        self.latency_bucket_counts: list[int] = [0] * (len(DEFAULT_LATENCY_BUCKETS_SECONDS) + 1)
        self.latency_sum_seconds: float = 0.0
        self.latency_count: int = 0

        self.latency_window_ms: deque[float] = deque(maxlen=window_size)
        # Bounded sub-second/second time buckets hold exact counts across arbitrary RPS without
        # dropping completions inside the sliding window.
        self.throughput_bucket_sec: float = max(0.1, throughput_window_seconds / 600.0)
        self.throughput_buckets: deque[list[int]] = deque()
        self.deployment_available: bool = False
        self.created_monotonic: float = time.monotonic()

        # Optional telemetry gauges populated from drift/eval/alerting cycles
        self.drift_scores: dict[str, float] = {}
        self.performance_gauges: dict[str, float] = {}
        self.active_alerts_by_severity: dict[str, int] = {"WARNING": 0, "CRITICAL": 0}


class _OnlineNumericAccumulator:
    """Bounded O(1)-memory running Welford + fixed-bin histogram accumulator (zero raw inputs)."""

    def __init__(
        self,
        feature_name: str,
        *,
        fixed_bin_edges: Sequence[float] | None = None,
        default_bins: int = 16,
    ) -> None:
        self.feature_name = feature_name
        self.default_bins = max(2, default_bins)
        self.edges_fixed = fixed_bin_edges is not None and len(fixed_bin_edges) >= 2
        self.bin_edges: list[float] = (
            [float(x) for x in fixed_bin_edges] if self.edges_fixed and fixed_bin_edges else []
        )
        self.bin_counts: list[int] = [0] * (len(self.bin_edges) - 1) if self.bin_edges else []
        self.sample_count: int = 0
        self.valid_count: int = 0
        self.missing_count: int = 0
        self.non_finite_count: int = 0
        self.mean: float = 0.0
        self.m2: float = 0.0
        self.min_value: float | None = None
        self.max_value: float | None = None

    def _rebin_to_span(self, new_min: float, new_max: float) -> None:
        if new_max <= new_min:
            span = abs(new_min) * 0.05 or 0.5
            new_edges = [new_min - span, new_min + span]
        else:
            new_edges = np.linspace(new_min, new_max, self.default_bins + 1).tolist()

        new_counts = [0] * (len(new_edges) - 1)
        if self.bin_edges and self.bin_counts and sum(self.bin_counts) > 0:
            # Redistribute previous counts proportionally by bin midpoints to avoid storing samples
            old_arr = np.asarray(self.bin_edges, dtype=np.float64)
            mids = 0.5 * (old_arr[:-1] + old_arr[1:])
            clipped = np.clip(mids, new_edges[0], new_edges[-1])
            dest_idx = np.searchsorted(new_edges, clipped, side="right") - 1
            dest_idx = np.clip(dest_idx, 0, len(new_counts) - 1)
            for idx_pos, cnt in zip(dest_idx.tolist(), self.bin_counts, strict=True):
                new_counts[int(idx_pos)] += int(cnt)

        self.bin_edges = [float(x) for x in new_edges]
        self.bin_counts = new_counts

    def observe_summary(self, summary: NumericFeatureSummary) -> None:
        if summary.valid_count > 0 and (
            summary.min_value is None or summary.max_value is None or summary.mean is None
        ):
            return
        self.sample_count += summary.sample_count
        self.missing_count += summary.missing_count
        self.non_finite_count += summary.non_finite_count
        if summary.valid_count == 0:
            return
        assert (
            summary.min_value is not None
            and summary.max_value is not None
            and summary.mean is not None
        )

        # Combine Welford mean & M2 via Chan's parallel variance update
        n_a = self.valid_count
        n_b = summary.valid_count
        n_total = n_a + n_b
        std_b = summary.std or 0.0
        m2_b = (std_b**2) * n_b
        if n_a == 0:
            self.mean = summary.mean
            self.m2 = m2_b
            self.min_value = summary.min_value
            self.max_value = summary.max_value
        else:
            delta = summary.mean - self.mean
            self.mean = self.mean + delta * (n_b / n_total)
            self.m2 = self.m2 + m2_b + (delta**2) * (n_a * n_b / n_total)
            self.min_value = (
                summary.min_value
                if self.min_value is None
                else min(self.min_value, summary.min_value)
            )
            self.max_value = (
                summary.max_value
                if self.max_value is None
                else max(self.max_value, summary.max_value)
            )
        self.valid_count = n_total

        if not self.bin_edges:
            if self.edges_fixed:
                return
            lo = self.min_value
            hi = self.max_value
            assert lo is not None and hi is not None
            self._rebin_to_span(lo, hi)

        # If reference bins are NOT fixed and new range outgrows current span, expand smoothly
        assert self.min_value is not None and self.max_value is not None
        if not self.edges_fixed and (
            self.min_value < self.bin_edges[0] or self.max_value > self.bin_edges[-1]
        ):
            self._rebin_to_span(self.min_value, self.max_value)

        # Assign incoming summary counts into our active histogram bins
        if summary.bin_edges and summary.bin_counts and sum(summary.bin_counts) > 0:
            if len(summary.bin_edges) == len(self.bin_edges) and np.allclose(
                summary.bin_edges, self.bin_edges, atol=1e-9, rtol=1e-9
            ):
                self.bin_counts = [
                    a + b for a, b in zip(self.bin_counts, summary.bin_counts, strict=True)
                ]
                return
            old_arr = np.asarray(summary.bin_edges, dtype=np.float64)
            mids = 0.5 * (old_arr[:-1] + old_arr[1:])
            clipped = np.clip(mids, self.bin_edges[0], self.bin_edges[-1])
            dest_idx = np.searchsorted(self.bin_edges, clipped, side="right") - 1
            dest_idx = np.clip(dest_idx, 0, len(self.bin_counts) - 1)
            for idx_pos, cnt in zip(dest_idx.tolist(), summary.bin_counts, strict=True):
                self.bin_counts[int(idx_pos)] += int(cnt)
        else:
            # Fallback if batch had no bins: allocate all valid_count at batch mean
            clipped = float(np.clip(summary.mean, self.bin_edges[0], self.bin_edges[-1]))
            pos = int(np.searchsorted(self.bin_edges, clipped, side="right") - 1)
            pos = max(0, min(pos, len(self.bin_counts) - 1))
            self.bin_counts[pos] += summary.valid_count

    def _approx_quantile(self, q: float) -> float:
        if (
            self.min_value is not None
            and self.max_value is not None
            and self.max_value <= self.min_value
        ):
            return float(self.min_value)
        total = sum(self.bin_counts)
        if total <= 0 or not self.bin_edges:
            return self.mean
        target = q * total
        cum = 0
        est = float(self.bin_edges[-1])
        for i, cnt in enumerate(self.bin_counts):
            if cum + cnt >= target and cnt > 0:
                frac = (target - cum) / cnt
                lo = self.bin_edges[i]
                hi = self.bin_edges[i + 1]
                est = float(lo + frac * (hi - lo))
                break
            cum += cnt
        if self.min_value is not None and self.max_value is not None:
            est = max(float(self.min_value), min(float(self.max_value), est))
        return est

    def to_summary(self) -> NumericFeatureSummary:
        if self.valid_count == 0:
            return NumericFeatureSummary(
                feature_name=self.feature_name,
                sample_count=self.sample_count,
                valid_count=0,
                missing_count=self.missing_count,
                non_finite_count=self.non_finite_count,
                bin_edges=list(self.bin_edges),
                bin_counts=list(self.bin_counts),
            )
        std = math.sqrt(max(0.0, self.m2 / self.valid_count))
        quantiles = {label: round(self._approx_quantile(q), 6) for label, q in _QUANTILES}
        return NumericFeatureSummary(
            feature_name=self.feature_name,
            sample_count=self.sample_count,
            valid_count=self.valid_count,
            missing_count=self.missing_count,
            non_finite_count=self.non_finite_count,
            min_value=self.min_value,
            max_value=self.max_value,
            mean=self.mean,
            std=std,
            quantiles=quantiles,
            bin_edges=list(self.bin_edges),
            bin_counts=list(self.bin_counts),
        )


class _OnlineCategoricalAccumulator:
    """Bounded category counter preserving literal keys vs separate overflow tail."""

    def __init__(self, feature_name: str, *, max_categories: int = 64) -> None:
        self.feature_name = feature_name
        self.max_categories = max_categories
        self.sample_count: int = 0
        self.valid_count: int = 0
        self.missing_count: int = 0
        self.counts: Counter[str] = Counter()
        self.overflow_count: int = 0

    def observe_summary(self, summary: CategoricalFeatureSummary) -> None:
        self.sample_count += summary.sample_count
        self.valid_count += summary.valid_count
        self.missing_count += summary.missing_count
        self.overflow_count += summary.overflow_count
        self.counts.update(summary.counts)
        if len(self.counts) > self.max_categories:
            top = dict(self.counts.most_common(self.max_categories))
            overflow = sum(self.counts.values()) - sum(top.values())
            if overflow > 0:
                self.overflow_count += overflow
            self.counts = Counter(top)

    def to_summary(self) -> CategoricalFeatureSummary:
        return CategoricalFeatureSummary(
            feature_name=self.feature_name,
            sample_count=self.sample_count,
            valid_count=self.valid_count,
            missing_count=self.missing_count,
            counts=dict(sorted(self.counts.items())),
            overflow_count=self.overflow_count,
        )


class StreamingTelemetryAccumulator:
    """Thread-safe bounded streaming summary accumulator for live serving requests."""

    def __init__(
        self,
        *,
        task: str,
        reference_profile: ReferenceProfile | None = None,
        max_features: int = 128,
        max_categories: int = 64,
    ) -> None:
        self._lock = threading.Lock()
        self._task = task
        self._reference = reference_profile
        self._max_features = max_features
        self._max_categories = max_categories

        self._input_adapter_name: str = "auto_input"
        self._input_sample_count: int = 0
        self._input_num: dict[str, _OnlineNumericAccumulator] = {}
        self._input_cat: dict[str, _OnlineCategoricalAccumulator] = {}

        self._pred_adapter_name: str = "generic_tensor"
        self._pred_sample_count: int = 0
        self._pred_valid_count: int = 0
        self._pred_missing_count: int = 0
        self._pred_non_finite_count: int = 0
        self._class_counts: Counter[str] = Counter()
        self._pos_label_counts: Counter[str] = Counter()
        self._prob_acc: _OnlineNumericAccumulator | None = None
        self._ent_acc: _OnlineNumericAccumulator | None = None
        self._pred_num: dict[str, _OnlineNumericAccumulator] = {}
        self._output_is_prob: bool | None = None

    def set_reference_profile(self, profile: ReferenceProfile | None) -> None:
        with self._lock:
            self._reference = profile

    def observe_batches(
        self,
        *,
        input_summary: InputBatchSummary | None,
        prediction_summary: PredictionBatchSummary | None,
    ) -> None:
        with self._lock:
            if input_summary is not None:
                self._input_adapter_name = input_summary.adapter_name
                self._input_sample_count += input_summary.sample_count
                ref_feats = (
                    self._reference.input_summary.features
                    if self._reference and self._reference.input_summary
                    else {}
                )
                for fname, feat in input_summary.features.items():
                    if (
                        fname not in self._input_num
                        and fname not in self._input_cat
                        and (len(self._input_num) + len(self._input_cat)) >= self._max_features
                    ):
                        continue
                    if isinstance(feat, NumericFeatureSummary):
                        if fname not in self._input_num:
                            ref_f = ref_feats.get(fname)
                            fixed_edges = (
                                ref_f.bin_edges
                                if isinstance(ref_f, NumericFeatureSummary) and ref_f.bin_edges
                                else None
                            )
                            self._input_num[fname] = _OnlineNumericAccumulator(
                                fname, fixed_bin_edges=fixed_edges
                            )
                        self._input_num[fname].observe_summary(feat)
                    else:
                        if fname not in self._input_cat:
                            self._input_cat[fname] = _OnlineCategoricalAccumulator(
                                fname, max_categories=self._max_categories
                            )
                        self._input_cat[fname].observe_summary(feat)

            if prediction_summary is not None:
                self._pred_adapter_name = prediction_summary.adapter_name
                self._task = prediction_summary.task
                self._pred_sample_count += prediction_summary.sample_count
                self._pred_valid_count += prediction_summary.valid_count
                self._pred_missing_count += prediction_summary.missing_count
                self._pred_non_finite_count += prediction_summary.non_finite_count
                self._class_counts.update(prediction_summary.predicted_class_counts)
                self._pos_label_counts.update(prediction_summary.positive_label_counts)
                if prediction_summary.output_is_probabilities is not None:
                    self._output_is_prob = prediction_summary.output_is_probabilities

                ref_pred = self._reference.prediction_summary if self._reference else None
                if prediction_summary.probability_summary is not None:
                    if self._prob_acc is None:
                        ref_p = ref_pred.probability_summary if ref_pred else None
                        edges = (
                            ref_p.bin_edges
                            if ref_p and ref_p.bin_edges
                            else np.linspace(0.0, 1.0, 11).tolist()
                        )
                        self._prob_acc = _OnlineNumericAccumulator(
                            "max_probability", fixed_bin_edges=edges
                        )
                    self._prob_acc.observe_summary(prediction_summary.probability_summary)

                if prediction_summary.entropy_summary is not None:
                    if self._ent_acc is None:
                        ref_e = ref_pred.entropy_summary if ref_pred else None
                        edges = ref_e.bin_edges if ref_e and ref_e.bin_edges else None
                        self._ent_acc = _OnlineNumericAccumulator(
                            "predictive_entropy", fixed_bin_edges=edges
                        )
                    self._ent_acc.observe_summary(prediction_summary.entropy_summary)

                ref_nums = ref_pred.numeric_outputs if ref_pred else {}
                for out_name, out_sum in prediction_summary.numeric_outputs.items():
                    if out_name not in self._pred_num and len(self._pred_num) < self._max_features:
                        ref_o = ref_nums.get(out_name)
                        edges = ref_o.bin_edges if ref_o and ref_o.bin_edges else None
                        self._pred_num[out_name] = _OnlineNumericAccumulator(
                            out_name, fixed_bin_edges=edges
                        )
                    if out_name in self._pred_num:
                        self._pred_num[out_name].observe_summary(out_sum)

    def snapshot_summaries(self) -> tuple[InputBatchSummary | None, PredictionBatchSummary | None]:
        with self._lock:
            in_sum: InputBatchSummary | None = None
            if self._input_sample_count > 0 or self._input_num or self._input_cat:
                features: dict[str, NumericFeatureSummary | CategoricalFeatureSummary] = {}
                for k in sorted(self._input_num.keys()):
                    features[k] = self._input_num[k].to_summary()
                for k in sorted(self._input_cat.keys()):
                    features[k] = self._input_cat[k].to_summary()
                in_sum = InputBatchSummary(
                    adapter_name=self._input_adapter_name,
                    sample_count=self._input_sample_count,
                    features=features,
                    metadata={"streaming": True, "raw_inputs_stored": False},
                )

            pred_sum: PredictionBatchSummary | None = None
            if self._pred_sample_count > 0 or self._pred_num or self._class_counts:
                pred_sum = PredictionBatchSummary(
                    adapter_name=self._pred_adapter_name,
                    task=self._task,
                    sample_count=self._pred_sample_count,
                    valid_count=self._pred_valid_count,
                    missing_count=self._pred_missing_count,
                    non_finite_count=self._pred_non_finite_count,
                    predicted_class_counts=dict(sorted(self._class_counts.items())),
                    probability_summary=(
                        self._prob_acc.to_summary() if self._prob_acc is not None else None
                    ),
                    entropy_summary=(
                        self._ent_acc.to_summary() if self._ent_acc is not None else None
                    ),
                    numeric_outputs={
                        k: self._pred_num[k].to_summary() for k in sorted(self._pred_num.keys())
                    },
                    positive_label_counts=dict(sorted(self._pos_label_counts.items())),
                    output_is_probabilities=self._output_is_prob,
                )
            return in_sum, pred_sum


class MetricsRegistry:
    """Thread-safe multi-deployment production metrics registry and Prometheus exporter."""

    def __init__(
        self,
        *,
        window_size: int = 1024,
        throughput_window_seconds: float = 60.0,
    ) -> None:
        self._lock = threading.Lock()
        self._window_size = max(64, window_size)
        self._throughput_window_seconds = max(1.0, throughput_window_seconds)
        self._deployments: dict[str, _DeploymentCounters] = {}
        self._default_deployment_id: str | None = None

    def _get_or_create(self, identity: DeploymentIdentity) -> _DeploymentCounters:
        clean = identity.sanitized()
        bucket = self._deployments.get(clean.deployment_id)
        if bucket is None:
            bucket = _DeploymentCounters(
                clean,
                window_size=self._window_size,
                throughput_window_seconds=self._throughput_window_seconds,
            )
            self._deployments[clean.deployment_id] = bucket
        else:
            bucket.identity = clean
        if self._default_deployment_id is None or clean.deployment_id != "unassigned":
            self._default_deployment_id = clean.deployment_id
        return bucket

    def register_deployment(
        self,
        identity: DeploymentIdentity,
        *,
        available: bool = False,
    ) -> None:
        """Register or update active deployment identity and availability state."""
        with self._lock:
            bucket = self._get_or_create(identity)
            bucket.deployment_available = available

    def set_availability(self, deployment_id: str, available: bool) -> None:
        with self._lock:
            bucket = self._deployments.get(_sanitize_label(deployment_id, default="unassigned"))
            if bucket is not None:
                bucket.deployment_available = available

    def record_prediction(
        self,
        identity: DeploymentIdentity,
        *,
        success: bool,
        latency_ms: float,
        batch_size: int = 1,
        persistence_failed: bool = False,
        persistence_mode: str = "serve_unrecorded",
    ) -> None:
        """Record a completed inference call with bounded O(1) synchronization cost."""
        safe_latency_ms = max(0.0, float(latency_ms)) if math.isfinite(latency_ms) else 0.0
        safe_batch = max(1, int(batch_size))
        latency_sec = safe_latency_ms / 1000.0
        now_mono = time.monotonic()

        with self._lock:
            bucket = self._get_or_create(identity)
            bucket.total_requests += 1
            if success:
                bucket.successful_predictions += 1
                bucket.total_items_success += safe_batch
            else:
                bucket.failed_predictions += 1
                bucket.total_items_error += safe_batch

            if persistence_failed:
                mode_lbl = _sanitize_label(persistence_mode, default="unknown", max_len=32)
                bucket.persistence_failures[mode_lbl] = (
                    bucket.persistence_failures.get(mode_lbl, 0) + 1
                )

            bucket.latency_sum_seconds += latency_sec
            bucket.latency_count += 1
            for idx, upper in enumerate(DEFAULT_LATENCY_BUCKETS_SECONDS):
                if latency_sec <= upper:
                    bucket.latency_bucket_counts[idx] += 1
            bucket.latency_bucket_counts[-1] += 1  # +Inf cumulative bucket

            bucket.latency_window_ms.append(safe_latency_ms)
            tick = int(now_mono / bucket.throughput_bucket_sec)
            cutoff_tick = int(
                (now_mono - bucket.throughput_window_seconds) / bucket.throughput_bucket_sec
            )
            while bucket.throughput_buckets and bucket.throughput_buckets[0][0] < cutoff_tick:
                bucket.throughput_buckets.popleft()
            if bucket.throughput_buckets and bucket.throughput_buckets[-1][0] == tick:
                bucket.throughput_buckets[-1][1] += 1
            else:
                bucket.throughput_buckets.append([tick, 1])

    def record_persistence_failure(
        self, identity: DeploymentIdentity, *, mode: str = "serve_unrecorded"
    ) -> None:
        with self._lock:
            bucket = self._get_or_create(identity)
            mode_lbl = _sanitize_label(mode, default="unknown", max_len=32)
            bucket.persistence_failures[mode_lbl] = bucket.persistence_failures.get(mode_lbl, 0) + 1

    def record_http_error(
        self,
        *,
        deployment_id: str | None = None,
        method: str,
        path_template: str,
        status_code: int,
    ) -> None:
        """Record a bounded-label HTTP 4xx/5xx response against the active deployment."""
        upper_method = (method or "").strip().upper() or "GET"
        safe_method = upper_method if upper_method in KNOWN_HTTP_METHODS else "OTHER"
        safe_path = normalize_path_template(path_template)
        safe_code = str(int(status_code)) if 100 <= status_code <= 599 else "other"

        with self._lock:
            target_id = (
                _sanitize_label(deployment_id, default="unassigned")
                if deployment_id is not None
                else (self._default_deployment_id or "unassigned")
            )
            bucket = self._deployments.get(target_id)
            if bucket is None:
                bucket = self._get_or_create(DeploymentIdentity(deployment_id=target_id))
            key = (safe_method, safe_path, safe_code)
            bucket.http_errors[key] = bucket.http_errors.get(key, 0) + 1

    def set_monitoring_gauges(
        self,
        deployment_id: str,
        *,
        drift_scores: dict[str, float] | None = None,
        performance_metrics: dict[str, float] | None = None,
        open_alerts_by_severity: dict[str, int] | None = None,
    ) -> None:
        """Update exported drift, delayed performance, and open-alert gauges."""
        with self._lock:
            bucket = self._deployments.get(_sanitize_label(deployment_id, default="unassigned"))
            if bucket is None:
                return
            if drift_scores is not None:
                bucket.drift_scores = {
                    _sanitize_label(k, max_len=48): float(v)
                    for k, v in drift_scores.items()
                    if math.isfinite(v)
                }
            if performance_metrics is not None:
                bucket.performance_gauges = {
                    _sanitize_label(k, max_len=48): float(v)
                    for k, v in performance_metrics.items()
                    if math.isfinite(v)
                }
            if open_alerts_by_severity is not None:
                bucket.active_alerts_by_severity = {
                    "WARNING": max(0, int(open_alerts_by_severity.get("WARNING", 0))),
                    "CRITICAL": max(0, int(open_alerts_by_severity.get("CRITICAL", 0))),
                }

    @staticmethod
    def _compute_latency_percentiles(samples: deque[float]) -> LatencyPercentiles:
        if not samples:
            return LatencyPercentiles(sample_count=0)
        arr = np.asarray(list(samples), dtype=np.float64)
        return LatencyPercentiles(
            sample_count=int(arr.size),
            p50_ms=round(float(np.percentile(arr, 50.0)), 4),
            p95_ms=round(float(np.percentile(arr, 95.0)), 4),
            p99_ms=round(float(np.percentile(arr, 99.0)), 4),
            mean_ms=round(float(np.mean(arr)), 4),
            min_ms=round(float(np.min(arr)), 4),
            max_ms=round(float(np.max(arr)), 4),
        )

    @staticmethod
    def _compute_throughput_rps(
        buckets: deque[list[int]],
        *,
        bucket_sec: float,
        window_seconds: float,
        created_mono: float,
    ) -> float:
        if not buckets:
            return 0.0
        now_mono = time.monotonic()
        cutoff_tick = int((now_mono - window_seconds) / bucket_sec)
        while buckets and buckets[0][0] < cutoff_tick:
            buckets.popleft()
        recent_count = sum(cnt for tick, cnt in buckets if tick >= cutoff_tick)
        elapsed = max(min(now_mono - created_mono, window_seconds), 1.0)
        return round(recent_count / elapsed, 4)

    def _summarize_bucket_unlocked(
        self,
        bucket: _DeploymentCounters,
        *,
        available_override: bool | None,
        now_iso: str,
        include_http_errors: bool = True,
    ) -> DeploymentMetricsSummary:
        lat = self._compute_latency_percentiles(bucket.latency_window_ms)
        rps = self._compute_throughput_rps(
            bucket.throughput_buckets,
            bucket_sec=bucket.throughput_bucket_sec,
            window_seconds=bucket.throughput_window_seconds,
            created_mono=bucket.created_monotonic,
        )
        err_by_code: dict[str, int] = {}
        if include_http_errors:
            for (_, _, code), cnt in bucket.http_errors.items():
                err_by_code[code] = err_by_code.get(code, 0) + cnt
        err_rate = (
            round(bucket.failed_predictions / bucket.total_requests, 6)
            if bucket.total_requests > 0
            else 0.0
        )
        avail = (
            available_override if available_override is not None else bucket.deployment_available
        )
        return DeploymentMetricsSummary(
            deployment_id=bucket.identity.deployment_id,
            release_id=bucket.identity.release_id,
            environment=bucket.identity.environment,
            model_version=bucket.identity.model_version,
            task=bucket.identity.task,
            total_requests=bucket.total_requests,
            successful_predictions=bucket.successful_predictions,
            failed_predictions=bucket.failed_predictions,
            total_items=bucket.total_items_success + bucket.total_items_error,
            persistence_failures=sum(bucket.persistence_failures.values()),
            http_errors_by_code=dict(sorted(err_by_code.items())),
            error_rate=err_rate,
            throughput_rps=rps,
            latency=lat,
            deployment_available=avail,
            captured_at=now_iso,
        )

    def get_summary(
        self,
        *,
        deployment_id: str | None = None,
        available_override: bool | None = None,
    ) -> DeploymentMetricsSummary:
        """Return a thread-safe ``DeploymentMetricsSummary`` for ``deployment_id``."""
        now_iso = datetime.now(tz=UTC).isoformat()
        with self._lock:
            target_id = (
                _sanitize_label(deployment_id, default="unassigned")
                if deployment_id is not None
                else (self._default_deployment_id or "unassigned")
            )
            bucket = self._deployments.get(target_id)
            if bucket is None:
                ident = DeploymentIdentity(deployment_id=target_id).sanitized()
                return DeploymentMetricsSummary(
                    deployment_id=ident.deployment_id,
                    release_id=ident.release_id,
                    environment=ident.environment,
                    model_version=ident.model_version,
                    task=ident.task,
                    total_requests=0,
                    successful_predictions=0,
                    failed_predictions=0,
                    total_items=0,
                    persistence_failures=0,
                    http_errors_by_code={},
                    error_rate=0.0,
                    throughput_rps=0.0,
                    latency=LatencyPercentiles(sample_count=0),
                    deployment_available=bool(available_override)
                    if available_override is not None
                    else False,
                    captured_at=now_iso,
                )

            return self._summarize_bucket_unlocked(
                bucket,
                available_override=available_override,
                now_iso=now_iso,
                include_http_errors=True,
            )

    def render_prometheus(self, *, available_override: dict[str, bool] | None = None) -> str:
        """Render all registered deployments in Prometheus 0.0.4 text exposition format."""
        lines: list[str] = []
        now_iso = datetime.now(tz=UTC).isoformat()
        with self._lock:
            buckets = [self._deployments[k] for k in sorted(self._deployments.keys())]
            snapshots: list[tuple[dict[str, object], DeploymentMetricsSummary]] = []
            for b in buckets:
                avail = (
                    available_override.get(b.identity.deployment_id, b.deployment_available)
                    if available_override is not None
                    else b.deployment_available
                )
                summary = self._summarize_bucket_unlocked(
                    b,
                    available_override=avail,
                    now_iso=now_iso,
                    include_http_errors=False,
                )
                snap = {
                    "core_labels": b.identity.core_labels(),
                    "model_name": b.identity.model_name,
                    "runtime_backend": b.identity.runtime_backend,
                    "successful_predictions": b.successful_predictions,
                    "failed_predictions": b.failed_predictions,
                    "total_items_success": b.total_items_success,
                    "total_items_error": b.total_items_error,
                    "latency_bucket_counts": tuple(b.latency_bucket_counts),
                    "latency_sum_seconds": b.latency_sum_seconds,
                    "latency_count": b.latency_count,
                    "persistence_failures": dict(b.persistence_failures),
                    "http_errors": dict(b.http_errors),
                    "drift_scores": dict(b.drift_scores),
                    "performance_gauges": dict(b.performance_gauges),
                    "active_alerts_by_severity": dict(b.active_alerts_by_severity),
                }
                snapshots.append((snap, summary))

        if not snapshots:
            return "# No ModelShip deployments registered yet.\n"

        lines.extend(
            [
                "# HELP modelship_deployment_info Active deployment identity metadata.",
                "# TYPE modelship_deployment_info gauge",
            ]
        )
        for snap, _ in snapshots:
            lbl = {
                **snap["core_labels"],
                "model_name": snap["model_name"],
                "runtime_backend": snap["runtime_backend"],
            }
            lines.append(f"modelship_deployment_info{_format_labels(lbl)} 1")

        lines.extend(
            [
                "# HELP modelship_deployment_available Deployment readiness status (1=ready, 0=not ready).",  # noqa: E501
                "# TYPE modelship_deployment_available gauge",
            ]
        )
        for snap, s in snapshots:
            val = "1" if s.deployment_available else "0"
            lines.append(
                f"modelship_deployment_available{_format_labels(snap['core_labels'])} {val}"
            )

        lines.extend(
            [
                "# HELP modelship_predictions_total Total prediction requests partitioned by outcome status.",  # noqa: E501
                "# TYPE modelship_predictions_total counter",
            ]
        )
        for snap, _ in snapshots:
            base = snap["core_labels"]
            lines.append(
                f"modelship_predictions_total{_format_labels({**base, 'status': 'success'})} "
                f"{snap['successful_predictions']}"
            )
            lines.append(
                f"modelship_predictions_total{_format_labels({**base, 'status': 'error'})} "
                f"{snap['failed_predictions']}"
            )

        lines.extend(
            [
                "# HELP modelship_prediction_items_total Total batch items processed by outcome status.",  # noqa: E501
                "# TYPE modelship_prediction_items_total counter",
            ]
        )
        for snap, _ in snapshots:
            base = snap["core_labels"]
            lines.append(
                f"modelship_prediction_items_total{_format_labels({**base, 'status': 'success'})} "
                f"{snap['total_items_success']}"
            )
            lines.append(
                f"modelship_prediction_items_total{_format_labels({**base, 'status': 'error'})} "
                f"{snap['total_items_error']}"
            )

        lines.extend(
            [
                "# HELP modelship_prediction_throughput_rps Recent inference requests per second.",
                "# TYPE modelship_prediction_throughput_rps gauge",
            ]
        )
        for snap, s in snapshots:
            lines.append(
                f"modelship_prediction_throughput_rps{_format_labels(snap['core_labels'])} "
                f"{_format_float(s.throughput_rps)}"
            )

        lines.extend(
            [
                "# HELP modelship_prediction_error_rate Failed prediction request fraction.",
                "# TYPE modelship_prediction_error_rate gauge",
            ]
        )
        for snap, s in snapshots:
            lines.append(
                f"modelship_prediction_error_rate{_format_labels(snap['core_labels'])} "
                f"{_format_float(s.error_rate)}"
            )

        for metric_name, help_text, attr_name in (
            (
                "modelship_prediction_latency_p50_ms",
                "Sliding-window p50 prediction latency in milliseconds.",
                "p50_ms",
            ),
            (
                "modelship_prediction_latency_p95_ms",
                "Sliding-window p95 prediction latency in milliseconds.",
                "p95_ms",
            ),
            (
                "modelship_prediction_latency_p99_ms",
                "Sliding-window p99 prediction latency in milliseconds.",
                "p99_ms",
            ),
        ):
            lines.extend([f"# HELP {metric_name} {help_text}", f"# TYPE {metric_name} gauge"])
            for snap, s in snapshots:
                val_f = getattr(s.latency, attr_name)
                val_s = _format_float(val_f if val_f is not None else 0.0)
                lines.append(f"{metric_name}{_format_labels(snap['core_labels'])} {val_s}")

        lines.extend(
            [
                "# HELP modelship_prediction_latency_seconds Inference request latency distribution in seconds.",  # noqa: E501
                "# TYPE modelship_prediction_latency_seconds histogram",
            ]
        )
        for snap, _ in snapshots:
            base = snap["core_labels"]
            lat_buckets = snap["latency_bucket_counts"]
            for idx, le in enumerate(DEFAULT_LATENCY_BUCKETS_SECONDS):
                lbl = _format_labels({**base, "le": f"{le:g}"})
                lines.append(f"modelship_prediction_latency_seconds_bucket{lbl} {lat_buckets[idx]}")
            lines.append(
                "modelship_prediction_latency_seconds_bucket"
                f"{_format_labels({**base, 'le': '+Inf'})} {lat_buckets[-1]}"
            )
            lines.append(
                f"modelship_prediction_latency_seconds_sum{_format_labels(base)} "
                f"{_format_float(snap['latency_sum_seconds'])}"
            )
            lines.append(
                f"modelship_prediction_latency_seconds_count{_format_labels(base)} "
                f"{snap['latency_count']}"
            )

        lines.extend(
            [
                "# HELP modelship_prediction_persistence_failures_total Prediction DB write failures.",  # noqa: E501
                "# TYPE modelship_prediction_persistence_failures_total counter",
            ]
        )
        for snap, _ in snapshots:
            base = snap["core_labels"]
            pers_fail = snap["persistence_failures"]
            if not pers_fail:
                lines.append(
                    "modelship_prediction_persistence_failures_total"
                    f"{_format_labels({**base, 'mode': 'none'})} 0"
                )
            else:
                for mode, cnt in sorted(pers_fail.items()):
                    lines.append(
                        "modelship_prediction_persistence_failures_total"
                        f"{_format_labels({**base, 'mode': mode})} {cnt}"
                    )

        lines.extend(
            [
                "# HELP modelship_http_errors_total Bounded-label HTTP 4xx/5xx responses.",
                "# TYPE modelship_http_errors_total counter",
            ]
        )
        for snap, _ in snapshots:
            base = snap["core_labels"]
            for (method, path_tmpl, code), cnt in sorted(snap["http_errors"].items()):
                lbl = _format_labels(
                    {**base, "method": method, "path_template": path_tmpl, "status_code": code}
                )
                lines.append(f"modelship_http_errors_total{lbl} {cnt}")

        lines.extend(
            [
                "# HELP modelship_drift_score Latest evaluated drift score by scope.",
                "# TYPE modelship_drift_score gauge",
            ]
        )
        for snap, _ in snapshots:
            base = snap["core_labels"]
            for scope, score in sorted(snap["drift_scores"].items()):
                lines.append(
                    f"modelship_drift_score{_format_labels({**base, 'scope': scope})} "
                    f"{_format_float(score)}"
                )

        lines.extend(
            [
                "# HELP modelship_performance_metric Latest evaluated delayed performance metric.",
                "# TYPE modelship_performance_metric gauge",
            ]
        )
        for snap, _ in snapshots:
            base = snap["core_labels"]
            for metric_key, val in sorted(snap["performance_gauges"].items()):
                lines.append(
                    f"modelship_performance_metric{_format_labels({**base, 'metric': metric_key})} "
                    f"{_format_float(val)}"
                )

        lines.extend(
            [
                "# HELP modelship_active_alerts Active open monitoring alerts by severity.",
                "# TYPE modelship_active_alerts gauge",
            ]
        )
        for snap, _ in snapshots:
            base = snap["core_labels"]
            alert_map = snap["active_alerts_by_severity"]
            for sev in ("WARNING", "CRITICAL"):
                cnt = alert_map.get(sev, 0)
                lines.append(
                    f"modelship_active_alerts{_format_labels({**base, 'severity': sev})} {cnt}"
                )

        return "\n".join(lines) + "\n"
