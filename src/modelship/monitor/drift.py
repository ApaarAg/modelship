"""Model-agnostic statistical input & prediction drift detection (PSI, KS, Chi-square).

Statistical Assumptions & Edge-Case Behavior:
    1. **Population Stability Index (PSI):** Bins continuous values on reference quantiles
       (with outer tails clamped cleanly so production out-of-range mass shifts extreme bins)
       and uses ``eps=1e-6`` probability smoothing to keep ``ln(q_i / p_i)`` finite.
       Constant reference features split values around exact reference level so mean shifts
       never go unnoticed.
    2. **Two-Sample Kolmogorov–Smirnov (KS):** Assumes continuous independent draws.
       When raw vectors are passed, exact step-function CDF supremum ``D`` is computed;
       when only bounded privacy-safe ``NumericFeatureSummary`` histograms exist, ``D`` is
       computed across aligned empirical histogram CDFs (noted in ``warnings``).
    3. **Pearson Chi-Square:** Evaluated on a symmetric ``2 x K`` contingency table of
       ``[reference_counts, current_counts]`` over shared categories. When expected cell counts
       fall below 5 across >20% of categories (or min expected < 1), ``assumptions_met=False``
       is flagged with an explicit warning.
    4. **Invalid / Small Inputs:** Empty batches, zero valid values, schema mismatches, and
       excess non-finite outputs yield ``INVALID``; sample counts below ``min_samples`` yield
       ``INSUFFICIENT_DATA`` — never silently reporting ``NORMAL``.
"""

import math
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

import numpy as np

from modelship.contracts.models import ModelMetadata
from modelship.exceptions import MonitoringError
from modelship.monitor.adapters import (
    AutoInputSummaryAdapter,
    ImageStatsInputAdapter,
    InputSummaryAdapter,
    MonitoringAdapterRegistry,
    OutputSummaryAdapter,
    TabularNumericInputAdapter,
    build_default_registry,
    summarize_numeric_values,
)
from modelship.monitor.models import (
    CategoricalFeatureSummary,
    DriftEvaluationResult,
    DriftStatus,
    DriftThresholdConfig,
    FeatureDriftResult,
    InputBatchSummary,
    NumericFeatureSummary,
    PredictionBatchSummary,
    ReferenceProfile,
)

_STATUS_RANK: dict[DriftStatus, int] = {
    "NORMAL": 0,
    "INSUFFICIENT_DATA": 1,
    "WARNING": 2,
    "CRITICAL": 3,
    "INVALID": 4,
}


def _worse_status(a: DriftStatus, b: DriftStatus) -> DriftStatus:
    return a if _STATUS_RANK[a] >= _STATUS_RANK[b] else b


def _gammaincc(a: float, x: float) -> float:
    """Compute regularized upper incomplete gamma Q(a, x) without SciPy."""
    if x <= 0.0:
        return 1.0
    if a <= 0.0:
        return 0.0

    log_pref = -x + a * math.log(x) - math.lgamma(a)
    if x < a + 1.0:
        # Series representation for lower incomplete gamma P(a, x)
        ap = a
        term = 1.0 / a
        summ = term
        for _ in range(2000):
            ap += 1.0
            term *= x / ap
            summ += term
            if abs(term) <= abs(summ) * 1e-14:
                break
        p_val = summ * math.exp(log_pref)
        return max(0.0, min(1.0, 1.0 - p_val))

    # Modified Lentz continued fraction for upper incomplete gamma Q(a, x)
    tiny = 1e-30
    b = x + 1.0 - a
    c = 1.0 / tiny
    d = 1.0 / b if abs(b) >= tiny else 1.0 / tiny
    h = d
    for i in range(1, 2001):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        if abs(d) < tiny:
            d = tiny
        c = b + an / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) <= 1e-14:
            break
    q_val = math.exp(log_pref) * h
    return max(0.0, min(1.0, q_val))


def _ks_asymptotic_pvalue(d_stat: float, n1: int, n2: int) -> float:
    """Two-sided asymptotic Kolmogorov–Smirnov p-value with Stephens correction."""
    if n1 <= 0 or n2 <= 0 or d_stat <= 0.0:
        return 1.0
    en = math.sqrt((n1 * n2) / (n1 + n2))
    lam = (en + 0.12 + 0.11 / en) * d_stat
    if lam <= 0.0:
        return 1.0
    # Use Jacobi-theta small-argument CDF expansion for small lambda where the
    # alternating survival series converges slowly (e.g. tiny D at huge N).
    if lam < 1.0:
        inv_lam2 = (math.pi * math.pi) / (8.0 * lam * lam)
        cdf_sum = 0.0
        for k in range(1, 200):
            odd = 2 * k - 1
            term = math.exp(-(odd * odd) * inv_lam2)
            cdf_sum += term
            if term <= 1e-16 * max(cdf_sum, 1.0):
                break
        cdf = (math.sqrt(2.0 * math.pi) / lam) * cdf_sum
        return max(0.0, min(1.0, 1.0 - cdf))

    total = 0.0
    sign = 1.0
    for j in range(1, 101):
        term = math.exp(-2.0 * (j * j) * (lam * lam))
        total += sign * term
        if term < 1e-15:
            break
        sign = -sign
    return max(0.0, min(1.0, 2.0 * total))


def compute_psi_from_counts(
    ref_counts: Sequence[int | float],
    cur_counts: Sequence[int | float],
    *,
    eps: float = 1e-6,
) -> float:
    """Compute Population Stability Index (PSI) from aligned reference and current bin counts."""
    if len(ref_counts) != len(cur_counts) or not ref_counts:
        raise MonitoringError("Reference and current histogram bin counts must have equal length.")
    ref_arr = np.asarray(ref_counts, dtype=np.float64)
    cur_arr = np.asarray(cur_counts, dtype=np.float64)
    ref_total = float(np.sum(ref_arr))
    cur_total = float(np.sum(cur_arr))
    if ref_total <= 0.0 or cur_total <= 0.0:
        raise MonitoringError(
            "Both reference and current counts must have positive totals for PSI."
        )

    p = ref_arr / ref_total
    q = cur_arr / cur_total
    p_smooth = np.clip(p, eps, None)
    q_smooth = np.clip(q, eps, None)
    p_smooth = p_smooth / np.sum(p_smooth)
    q_smooth = q_smooth / np.sum(q_smooth)

    psi = float(np.sum((q_smooth - p_smooth) * np.log(q_smooth / p_smooth)))
    return max(0.0, round(psi, 6))


def compute_ks_2samp(
    ref_values: Sequence[float] | np.ndarray,
    cur_values: Sequence[float] | np.ndarray,
) -> tuple[float, float]:
    """Compute exact two-sample KS statistic ``D`` and two-sided asymptotic p-value."""
    x = np.asarray(ref_values, dtype=np.float64).reshape(-1)
    y = np.asarray(cur_values, dtype=np.float64).reshape(-1)
    x = x[np.isfinite(x)]
    y = y[np.isfinite(y)]
    if x.size == 0 or y.size == 0:
        raise MonitoringError("Both reference and current samples must contain finite values.")

    x_sorted = np.sort(x)
    y_sorted = np.sort(y)
    combined = np.sort(np.concatenate([x_sorted, y_sorted]))
    cdf_x = np.searchsorted(x_sorted, combined, side="right") / float(x_sorted.size)
    cdf_y = np.searchsorted(y_sorted, combined, side="right") / float(y_sorted.size)
    d_stat = float(np.max(np.abs(cdf_x - cdf_y)))
    p_val = _ks_asymptotic_pvalue(d_stat, int(x_sorted.size), int(y_sorted.size))
    return round(d_stat, 6), round(p_val, 8)


def _rebin_strict_into_target(
    source_edges: Sequence[float],
    source_counts: Sequence[int],
    target_edges: Sequence[float],
) -> list[int] | None:
    """Place each non-empty source bin strictly inside one target bin without splitting."""
    out = [0] * (len(target_edges) - 1)
    for idx, cnt in enumerate(source_counts):
        if cnt <= 0:
            continue
        s_lo = float(source_edges[idx])
        s_hi = float(source_edges[idx + 1])
        placed = False
        # Check if an entire non-empty source bin fits inside one target bin without straddling
        # any interior cutpoint.
        for t_idx in range(len(out)):
            t_lo = float(target_edges[t_idx])
            t_hi = float(target_edges[t_idx + 1])
            left_ok = t_idx == 0 or s_lo >= t_lo - 1e-9
            right_ok = t_idx == len(out) - 1 or s_hi <= t_hi + 1e-9
            if left_ok and right_ok:
                out[t_idx] += int(cnt)
                placed = True
                break
        if not placed:
            return None
    return out


def _align_histograms_compatible(
    ref_summary: NumericFeatureSummary,
    cur_summary: NumericFeatureSummary,
) -> tuple[list[int], list[int], list[float], list[str]] | None:
    """Align ref/cur histograms cleanly onto compatible grids, or return None if incompatible."""
    ref_edges = [float(x) for x in ref_summary.bin_edges]
    ref_counts = [int(c) for c in ref_summary.bin_counts]
    cur_edges = [float(x) for x in cur_summary.bin_edges]
    cur_counts = [int(c) for c in cur_summary.bin_counts]

    if not cur_edges or not cur_counts:
        # Constant point-mass fallback when min == max without explicit bin edges
        if (
            cur_summary.min_value is not None
            and cur_summary.max_value is not None
            and math.isclose(cur_summary.min_value, cur_summary.max_value, abs_tol=1e-12)
        ):
            val = float(cur_summary.min_value)
            clipped = float(np.clip(val, ref_edges[0], ref_edges[-1]))
            pos = int(np.searchsorted(np.asarray(ref_edges), clipped, side="right") - 1)
            pos = max(0, min(pos, len(ref_counts) - 1))
            out = [0] * len(ref_counts)
            out[pos] = cur_summary.valid_count
            return ref_counts, out, ref_edges, []
        return None

    if len(ref_edges) == len(cur_edges) and np.allclose(ref_edges, cur_edges, atol=1e-9, rtol=1e-9):
        return ref_counts, cur_counts, ref_edges, []

    # Place constant-batch valid samples strictly at its scalar value
    if (
        cur_summary.min_value is not None
        and cur_summary.max_value is not None
        and math.isclose(cur_summary.min_value, cur_summary.max_value, abs_tol=1e-12)
    ):
        val = float(cur_summary.min_value)
        clipped = float(np.clip(val, ref_edges[0], ref_edges[-1]))
        pos = int(np.searchsorted(np.asarray(ref_edges), clipped, side="right") - 1)
        pos = max(0, min(pos, len(ref_counts) - 1))
        out = [0] * len(ref_counts)
        out[pos] = cur_summary.valid_count
        return ref_counts, out, ref_edges, []

    # 1. Exact containment of finer current bins inside ref bins (zero distortion)
    cur_in_ref = _rebin_strict_into_target(cur_edges, cur_counts, ref_edges)
    if cur_in_ref is not None:
        return ref_counts, cur_in_ref, ref_edges, []

    # 2. Exact containment of finer ref bins inside current bins (requires >= 2 target bins)
    if len(cur_counts) >= 2:
        ref_in_cur = _rebin_strict_into_target(ref_edges, ref_counts, cur_edges)
        if ref_in_cur is not None:
            return (
                ref_in_cur,
                cur_counts,
                cur_edges,
                ["Evaluated histograms on coarser current bin boundaries."],
            )

    # 3. Shared intersection cutpoints spanning at least 2 comparable bins
    shared_inner = [
        r
        for r in ref_edges[1:-1]
        if any(math.isclose(r, c, abs_tol=1e-9, rel_tol=1e-9) for c in cur_edges[1:-1])
    ]
    if shared_inner:
        common_edges = [
            min(ref_edges[0], cur_edges[0]),
            *shared_inner,
            max(ref_edges[-1], cur_edges[-1]),
        ]
        r_comm = _rebin_strict_into_target(ref_edges, ref_counts, common_edges)
        c_comm = _rebin_strict_into_target(cur_edges, cur_counts, common_edges)
        if r_comm is not None and c_comm is not None:
            return (
                r_comm,
                c_comm,
                common_edges,
                ["Evaluated histograms on shared common bin boundaries."],
            )

    return None


def _align_histogram_counts(
    source_edges: Sequence[float],
    source_counts: Sequence[int],
    target_edges: Sequence[float],
) -> list[int]:
    """Re-allocate ``source_counts`` onto ``target_edges`` via strict containment."""
    if len(source_edges) == len(target_edges) and np.allclose(
        source_edges, target_edges, atol=1e-9, rtol=1e-9
    ):
        return [int(c) for c in source_counts]
    strict = _rebin_strict_into_target(source_edges, source_counts, target_edges)
    if strict is not None:
        return strict
    raise MonitoringError(
        "Incompatible histogram bin_edges cannot be aligned without distorting counts."
    )


def _constant_ref_counts(
    ref_sum: NumericFeatureSummary, cur_sum: NumericFeatureSummary
) -> tuple[list[int], list[int], list[str]] | None:
    """Resolve [below, at, above] counts around a constant reference scalar value."""
    assert ref_sum.min_value is not None
    ref_val = float(ref_sum.min_value)
    tol = max(abs(ref_val) * 1e-9, 1e-12)
    ref_vec = [0, ref_sum.valid_count, 0]

    c_min = cur_sum.min_value
    c_max = cur_sum.max_value
    if c_min is None or c_max is None:
        return None
    if c_max < ref_val - tol:
        return (
            ref_vec,
            [cur_sum.valid_count, 0, 0],
            ["All current values fell below constant reference."],
        )
    if c_min > ref_val + tol:
        return (
            ref_vec,
            [0, 0, cur_sum.valid_count],
            ["All current values exceeded constant reference."],
        )
    if math.isclose(c_min, ref_val, abs_tol=tol) and math.isclose(c_max, ref_val, abs_tol=tol):
        return ref_vec, [0, cur_sum.valid_count, 0], []

    # Check if cur_sum has 3-bin edges matching ref's [below, at, above] split cleanly
    if (
        len(cur_sum.bin_counts) == 3
        and len(cur_sum.bin_edges) == 4
        and cur_sum.bin_edges[1] <= ref_val <= cur_sum.bin_edges[2]
        and math.isclose(
            cur_sum.bin_edges[2] - cur_sum.bin_edges[1], 2 * tol, rel_tol=1e-4, abs_tol=1e-9
        )
    ):
        return (
            ref_vec,
            [int(c) for c in cur_sum.bin_counts],
            ["Constant reference evaluated over [below, exact, above] buckets."],
        )

    # Check if ref itself was summarized with 3-bin edges and cur shares them
    if (
        len(ref_sum.bin_counts) == 3
        and len(cur_sum.bin_counts) == 3
        and np.allclose(ref_sum.bin_edges, cur_sum.bin_edges, atol=1e-9, rtol=1e-9)
    ):
        return (
            ref_vec,
            [int(c) for c in cur_sum.bin_counts],
            ["Constant reference evaluated over [below, exact, above] buckets."],
        )

    return None


def compute_ks_from_summaries(
    ref_summary: NumericFeatureSummary,
    cur_summary: NumericFeatureSummary,
) -> tuple[float, float, list[str]]:
    """Compute empirical CDF KS statistic & p-value from compatible bounded histograms."""
    if ref_summary.valid_count == 0 or cur_summary.valid_count == 0:
        raise MonitoringError("Cannot compute KS from empty numeric summary.")
    if not ref_summary.bin_edges or not ref_summary.bin_counts:
        raise MonitoringError(
            f"Reference summary '{ref_summary.feature_name}' is missing histogram bin edges."
        )

    is_const_ref = (
        ref_summary.min_value is not None
        and ref_summary.max_value is not None
        and math.isclose(ref_summary.min_value, ref_summary.max_value, abs_tol=1e-12)
    )
    if is_const_ref:
        const_res = _constant_ref_counts(ref_summary, cur_summary)
        if const_res is None:
            raise MonitoringError(
                f"Summary for '{cur_summary.feature_name}' spans constant reference "
                f"{ref_summary.min_value} without aligned [below, at, above] bins."
            )
        ref_counts_c, cur_counts_c, notes = const_res
        ref_arr = np.asarray(ref_counts_c, dtype=np.float64)
        cur_arr = np.asarray(cur_counts_c, dtype=np.float64)
        ref_cdf = np.cumsum(ref_arr) / float(np.sum(ref_arr))
        cur_cdf = np.cumsum(cur_arr) / float(np.sum(cur_arr))
        d_stat = float(np.max(np.abs(ref_cdf - cur_cdf)))
        p_val = _ks_asymptotic_pvalue(d_stat, ref_summary.valid_count, cur_summary.valid_count)
        return round(d_stat, 6), round(p_val, 8), notes

    aligned = _align_histograms_compatible(ref_summary, cur_summary)
    if aligned is None:
        raise MonitoringError(
            f"Incompatible histogram bin edges for '{cur_summary.feature_name}'; "
            "re-summarize with reference bin_edges."
        )
    ref_counts_a, cur_counts_a, _, align_notes = aligned
    ref_arr = np.asarray(ref_counts_a, dtype=np.float64)
    cur_arr = np.asarray(cur_counts_a, dtype=np.float64)
    if float(np.sum(ref_arr)) <= 0.0 or float(np.sum(cur_arr)) <= 0.0:
        raise MonitoringError("Histogram bin counts sum to 0 despite valid_count > 0.")

    ref_cdf = np.cumsum(ref_arr) / float(np.sum(ref_arr))
    cur_cdf = np.cumsum(cur_arr) / float(np.sum(cur_arr))
    d_stat = float(np.max(np.abs(ref_cdf - cur_cdf))) if ref_cdf.size > 0 else 0.0
    p_val = _ks_asymptotic_pvalue(d_stat, ref_summary.valid_count, cur_summary.valid_count)
    return (
        round(d_stat, 6),
        round(p_val, 8),
        [*align_notes, "KS evaluated over aligned empirical histograms (privacy-safe mode)."],
    )


def compute_chi2_categorical(
    ref_counts: Mapping[str, int],
    cur_counts: Mapping[str, int],
) -> tuple[float, float, bool, list[str]]:
    """Compute symmetric 2xK Pearson Chi-square test between categorical counts."""
    keys = sorted(set(ref_counts.keys()) | set(cur_counts.keys()))
    if not keys:
        raise MonitoringError("Both reference and current category counts are empty.")

    r_vec = np.array([max(0, int(ref_counts.get(k, 0))) for k in keys], dtype=np.float64)
    c_vec = np.array([max(0, int(cur_counts.get(k, 0))) for k in keys], dtype=np.float64)
    mask = (r_vec + c_vec) > 0
    r_vec = r_vec[mask]
    c_vec = c_vec[mask]

    n_ref = float(np.sum(r_vec))
    n_cur = float(np.sum(c_vec))
    if n_ref <= 0.0 or n_cur <= 0.0:
        raise MonitoringError("Categorical counts must sum to > 0 in both reference and current.")

    k = int(r_vec.size)
    if k < 2:
        return 0.0, 1.0, True, ["Single observed category; Chi-square statistic is 0."]

    col_totals = r_vec + c_vec
    grand = n_ref + n_cur
    exp_ref = (n_ref * col_totals) / grand
    exp_cur = (n_cur * col_totals) / grand

    all_exp = np.concatenate([exp_ref, exp_cur])
    low_ratio = float(np.mean(all_exp < 5.0))
    assumptions_met = bool(np.min(all_exp) >= 1.0 and low_ratio <= 0.2)
    warnings: list[str] = []
    if not assumptions_met:
        warnings.append(
            f"Chi-square small-sample warning: {low_ratio:.0%} expected cells < 5 "
            f"(min expected={float(np.min(all_exp)):.2f})."
        )

    chi2 = float(np.sum(((r_vec - exp_ref) ** 2) / exp_ref + ((c_vec - exp_cur) ** 2) / exp_cur))
    df = k - 1
    p_val = _gammaincc(df / 2.0, chi2 / 2.0)
    return round(chi2, 6), round(p_val, 8), assumptions_met, warnings


def _evaluate_numeric_feature_drift(
    *,
    name: str,
    ref_sum: NumericFeatureSummary,
    cur_sum: NumericFeatureSummary,
    thresholds: DriftThresholdConfig,
    feature_kind: str = "numeric",
    raw_ref_values: np.ndarray | Sequence[float] | None = None,
    raw_cur_values: np.ndarray | Sequence[float] | None = None,
) -> FeatureDriftResult:
    warnings: list[str] = []
    if ref_sum.valid_count == 0 or not ref_sum.bin_edges:
        return FeatureDriftResult(
            feature_name=name,
            feature_kind=feature_kind,  # type: ignore[arg-type]
            method="psi+ks",
            status="INVALID",
            sample_count=cur_sum.sample_count,
            reference_count=ref_sum.valid_count,
            assumptions_met=False,
            warnings=["Reference summary has 0 valid values or missing bins."],
            message=f"Feature '{name}' invalid: empty or unbinned reference summary.",
        )

    if cur_sum.sample_count == 0:
        return FeatureDriftResult(
            feature_name=name,
            feature_kind=feature_kind,  # type: ignore[arg-type]
            method="psi+ks",
            status="INVALID",
            sample_count=0,
            reference_count=ref_sum.valid_count,
            assumptions_met=False,
            warnings=["Current batch contains 0 samples."],
            message=f"Feature '{name}' invalid: empty batch (0 samples).",
        )

    raw_missing_rate = cur_sum.missing_count / cur_sum.sample_count
    raw_non_finite_rate = cur_sum.non_finite_count / cur_sum.sample_count
    missing_rate = round(raw_missing_rate, 6)
    non_finite_rate = round(raw_non_finite_rate, 6)

    if raw_non_finite_rate > thresholds.max_non_finite_rate_critical:
        return FeatureDriftResult(
            feature_name=name,
            feature_kind=feature_kind,  # type: ignore[arg-type]
            method="psi+ks",
            status="INVALID",
            sample_count=cur_sum.sample_count,
            reference_count=ref_sum.valid_count,
            missing_rate=missing_rate,
            non_finite_rate=non_finite_rate,
            assumptions_met=False,
            warnings=[
                f"Detected non-finite rate {raw_non_finite_rate:.2%} > "
                f"allowed {thresholds.max_non_finite_rate_critical:.2%}."
            ],
            message=f"Feature '{name}' invalid due to non-finite values ({non_finite_rate:.2%}).",
        )

    if cur_sum.valid_count == 0:
        return FeatureDriftResult(
            feature_name=name,
            feature_kind=feature_kind,  # type: ignore[arg-type]
            method="psi+ks",
            status="INVALID",
            sample_count=cur_sum.sample_count,
            reference_count=ref_sum.valid_count,
            missing_rate=missing_rate,
            non_finite_rate=non_finite_rate,
            assumptions_met=False,
            warnings=["All values in current batch are missing or non-finite."],
            message=f"Feature '{name}' invalid: zero valid observations.",
        )

    if cur_sum.valid_count < thresholds.min_samples or ref_sum.valid_count < thresholds.min_samples:
        return FeatureDriftResult(
            feature_name=name,
            feature_kind=feature_kind,  # type: ignore[arg-type]
            method="psi+ks",
            status="INSUFFICIENT_DATA",
            sample_count=cur_sum.valid_count,
            reference_count=ref_sum.valid_count,
            missing_rate=missing_rate,
            non_finite_rate=non_finite_rate,
            assumptions_met=False,
            warnings=[
                f"Sample count (ref={ref_sum.valid_count}, cur={cur_sum.valid_count}) "
                f"below min_samples={thresholds.min_samples}."
            ],
            message=(
                f"Feature '{name}' has insufficient valid samples "
                f"(cur={cur_sum.valid_count}, min={thresholds.min_samples})."
            ),
        )

    if sum(ref_sum.bin_counts) <= 0 or (cur_sum.bin_counts and sum(cur_sum.bin_counts) <= 0):
        return FeatureDriftResult(
            feature_name=name,
            feature_kind=feature_kind,  # type: ignore[arg-type]
            method="psi+ks",
            status="INVALID",
            sample_count=cur_sum.valid_count,
            reference_count=ref_sum.valid_count,
            missing_rate=missing_rate,
            non_finite_rate=non_finite_rate,
            assumptions_met=False,
            warnings=["Histogram bin_counts sum to 0 despite positive valid_count."],
            message=f"Feature '{name}' invalid: empty histogram counts.",
        )

    # Evaluate PSI & KS safely (constant ref vs general histograms)
    is_const_ref = (
        ref_sum.min_value is not None
        and ref_sum.max_value is not None
        and math.isclose(ref_sum.min_value, ref_sum.max_value, abs_tol=1e-12)
    )
    if is_const_ref:
        const_res = _constant_ref_counts(ref_sum, cur_sum)
        if const_res is None:
            return FeatureDriftResult(
                feature_name=name,
                feature_kind=feature_kind,  # type: ignore[arg-type]
                method="psi+ks",
                status="INVALID",
                sample_count=cur_sum.valid_count,
                reference_count=ref_sum.valid_count,
                missing_rate=missing_rate,
                non_finite_rate=non_finite_rate,
                assumptions_met=False,
                warnings=[
                    f"Cannot split summary across constant reference {ref_sum.min_value}; "
                    "re-summarize with reference bin_edges."
                ],
                message=f"Feature '{name}' invalid: incompatible constant-reference summary.",
            )
        ref_c, cur_c, const_notes = const_res
        warnings.extend(const_notes)
        psi_val = compute_psi_from_counts(ref_c, cur_c)
    else:
        aligned = _align_histograms_compatible(ref_sum, cur_sum)
        if aligned is None:
            return FeatureDriftResult(
                feature_name=name,
                feature_kind=feature_kind,  # type: ignore[arg-type]
                method="psi+ks",
                status="INVALID",
                sample_count=cur_sum.valid_count,
                reference_count=ref_sum.valid_count,
                missing_rate=missing_rate,
                non_finite_rate=non_finite_rate,
                assumptions_met=False,
                warnings=[
                    "Incompatible summary histogram bin_edges cannot be aligned cleanly; "
                    "re-summarize using reference bin_edges."
                ],
                message=f"Feature '{name}' invalid: incompatible histogram bin edges.",
            )
        ref_aligned, cur_aligned, _, align_notes = aligned
        warnings.extend(align_notes)
        psi_val = compute_psi_from_counts(ref_aligned, cur_aligned)

    if raw_ref_values is not None and raw_cur_values is not None:
        ks_stat, p_val = compute_ks_2samp(raw_ref_values, raw_cur_values)
    else:
        try:
            ks_stat, p_val, ks_warn = compute_ks_from_summaries(ref_sum, cur_sum)
        except MonitoringError as exc:
            return FeatureDriftResult(
                feature_name=name,
                feature_kind=feature_kind,  # type: ignore[arg-type]
                method="psi+ks",
                status="INVALID",
                sample_count=cur_sum.valid_count,
                reference_count=ref_sum.valid_count,
                missing_rate=missing_rate,
                non_finite_rate=non_finite_rate,
                assumptions_met=False,
                warnings=[*warnings, exc.message],
                message=f"Feature '{name}' invalid: {exc.message}",
            )
        for w in ks_warn:
            if w not in warnings:
                warnings.append(w)

    status: DriftStatus = "NORMAL"
    if psi_val >= thresholds.psi_critical or p_val <= thresholds.ks_alpha_critical:
        status = _worse_status(status, "CRITICAL")
    elif psi_val >= thresholds.psi_warning or p_val <= thresholds.ks_alpha_warning:
        status = _worse_status(status, "WARNING")

    if raw_missing_rate >= thresholds.max_missing_rate_critical:
        status = _worse_status(status, "CRITICAL")
        warnings.append(f"Missing value rate {missing_rate:.2%} >= critical threshold.")
    elif raw_missing_rate >= thresholds.max_missing_rate_warning:
        status = _worse_status(status, "WARNING")
        warnings.append(f"Missing value rate {missing_rate:.2%} >= warning threshold.")

    return FeatureDriftResult(
        feature_name=name,
        feature_kind=feature_kind,  # type: ignore[arg-type]
        method="psi+ks",
        status=status,
        sample_count=cur_sum.valid_count,
        reference_count=ref_sum.valid_count,
        psi=psi_val,
        statistic=ks_stat,
        p_value=p_val,
        missing_rate=missing_rate,
        non_finite_rate=non_finite_rate,
        assumptions_met=True,
        warnings=warnings,
        message=(
            f"{name}: {status} (PSI={psi_val:.4f}, KS={ks_stat:.4f}, "
            f"p={p_val:.4g}, missing={missing_rate:.1%})"
        ),
    )


def _evaluate_categorical_drift(
    *,
    name: str,
    ref_counts: Mapping[str, int],
    ref_total: int,
    ref_valid: int,
    cur_counts: Mapping[str, int],
    cur_total: int,
    cur_valid: int,
    cur_missing: int,
    thresholds: DriftThresholdConfig,
    feature_kind: str = "categorical",
) -> FeatureDriftResult:
    _ = ref_total
    if ref_valid == 0 or not ref_counts:
        return FeatureDriftResult(
            feature_name=name,
            feature_kind=feature_kind,  # type: ignore[arg-type]
            method="psi+chi2",
            status="INVALID",
            sample_count=cur_total,
            reference_count=ref_valid,
            assumptions_met=False,
            warnings=["Reference category distribution is empty."],
            message=f"{name}: invalid empty reference categories.",
        )

    if cur_total == 0:
        return FeatureDriftResult(
            feature_name=name,
            feature_kind=feature_kind,  # type: ignore[arg-type]
            method="psi+chi2",
            status="INVALID",
            sample_count=0,
            reference_count=ref_valid,
            assumptions_met=False,
            warnings=["Current batch contains 0 samples."],
            message=f"{name}: invalid empty batch (0 samples).",
        )

    missing_rate = round(cur_missing / cur_total, 6)
    if cur_valid == 0:
        return FeatureDriftResult(
            feature_name=name,
            feature_kind=feature_kind,  # type: ignore[arg-type]
            method="psi+chi2",
            status="INVALID",
            sample_count=0,
            reference_count=ref_valid,
            missing_rate=missing_rate,
            assumptions_met=False,
            warnings=["Current batch contains zero non-missing categorical values."],
            message=f"{name}: invalid zero valid values.",
        )

    if cur_valid < thresholds.min_samples or ref_valid < thresholds.min_samples:
        return FeatureDriftResult(
            feature_name=name,
            feature_kind=feature_kind,  # type: ignore[arg-type]
            method="psi+chi2",
            status="INSUFFICIENT_DATA",
            sample_count=cur_valid,
            reference_count=ref_valid,
            missing_rate=missing_rate,
            assumptions_met=False,
            warnings=[
                f"Sample count (ref={ref_valid}, cur={cur_valid}) "
                f"below min_samples={thresholds.min_samples}."
            ],
            message=f"{name}: insufficient data (cur={cur_valid}, min={thresholds.min_samples}).",
        )

    keys = sorted(set(ref_counts.keys()) | set(cur_counts.keys()))
    psi_val = compute_psi_from_counts(
        [ref_counts.get(k, 0) for k in keys],
        [cur_counts.get(k, 0) for k in keys],
    )
    chi2_stat, p_val, assumptions_met, warnings = compute_chi2_categorical(ref_counts, cur_counts)

    status: DriftStatus = "NORMAL"
    if psi_val >= thresholds.psi_critical or p_val <= thresholds.chi2_alpha_critical:
        status = _worse_status(status, "CRITICAL")
    elif psi_val >= thresholds.psi_warning or p_val <= thresholds.chi2_alpha_warning:
        status = _worse_status(status, "WARNING")

    if missing_rate >= thresholds.max_missing_rate_critical:
        status = _worse_status(status, "CRITICAL")
        warnings.append(f"Missing rate {missing_rate:.2%} >= critical threshold.")
    elif missing_rate >= thresholds.max_missing_rate_warning:
        status = _worse_status(status, "WARNING")
        warnings.append(f"Missing rate {missing_rate:.2%} >= warning threshold.")

    return FeatureDriftResult(
        feature_name=name,
        feature_kind=feature_kind,  # type: ignore[arg-type]
        method="psi+chi2",
        status=status,
        sample_count=cur_valid,
        reference_count=ref_valid,
        psi=psi_val,
        statistic=chi2_stat,
        p_value=p_val,
        missing_rate=missing_rate,
        non_finite_rate=0.0,
        assumptions_met=assumptions_met,
        warnings=warnings,
        message=(
            f"{name}: {status} (PSI={psi_val:.4f}, Chi2={chi2_stat:.4f}, "
            f"p={p_val:.4g}, missing={missing_rate:.1%})"
        ),
    )


def build_reference_profile(
    *,
    reference_id: str,
    model_metadata: ModelMetadata,
    release_id: str | None = None,
    preprocess_spec_sha256: str | None = None,
    inputs: Mapping[str, Any] | None = None,
    outputs: Mapping[str, Any] | None = None,
    class_labels: Sequence[str] | None = None,
    input_adapter: InputSummaryAdapter | None = None,
    output_adapter: OutputSummaryAdapter | None = None,
    registry: MonitoringAdapterRegistry | None = None,
    num_bins: int = 10,
    metadata: dict[str, Any] | None = None,
) -> ReferenceProfile:
    """Build a privacy-safe ``ReferenceProfile`` from representative validation/gate batches."""
    if inputs is None and outputs is None:
        raise MonitoringError("Provide at least inputs or outputs to build a ReferenceProfile.")

    reg = registry or build_default_registry()
    in_summary: InputBatchSummary | None = None
    if inputs is not None:
        if input_adapter is not None:
            in_ad = input_adapter
        else:
            resolved_ad = reg.resolve_input_adapter(
                model_metadata.task, io_spec=model_metadata.io_spec
            )
            if isinstance(resolved_ad, ImageStatsInputAdapter):
                in_ad = ImageStatsInputAdapter(num_bins=num_bins)
            elif isinstance(resolved_ad, TabularNumericInputAdapter):
                in_ad = TabularNumericInputAdapter(
                    max_features=resolved_ad.max_features,
                    num_bins=num_bins,
                    allow_raw_categorical_keys=resolved_ad.allow_raw_categorical_keys,
                    allowed_categorical_features=resolved_ad.allowed_categorical_features,
                )
            elif isinstance(resolved_ad, AutoInputSummaryAdapter):
                in_ad = AutoInputSummaryAdapter(
                    num_bins=num_bins,
                    max_features=resolved_ad._tabular.max_features,
                    allow_raw_categorical_keys=resolved_ad._tabular.allow_raw_categorical_keys,
                    allowed_categorical_features=resolved_ad._tabular.allowed_categorical_features,
                )
            else:
                in_ad = resolved_ad
        in_summary = in_ad.summarize_inputs(inputs, io_spec=model_metadata.io_spec)

    pred_summary: PredictionBatchSummary | None = None
    if outputs is not None:
        out_ad = output_adapter or reg.resolve_output_adapter(model_metadata.task)
        pred_summary = out_ad.summarize_outputs(
            outputs,
            task=model_metadata.task,
            class_labels=class_labels,
            num_bins=num_bins,
        )

    return ReferenceProfile(
        reference_id=reference_id,
        release_id=release_id,
        model_name=model_metadata.name,
        model_version=model_metadata.model_version,
        task=model_metadata.task,
        preprocess_spec_sha256=preprocess_spec_sha256,
        input_summary=in_summary,
        prediction_summary=pred_summary,
        class_labels=list(class_labels) if class_labels is not None else None,
        created_at=datetime.now(tz=UTC).isoformat(),
        metadata=dict(metadata or {}),
    )


def evaluate_input_drift(
    reference: ReferenceProfile | InputBatchSummary,
    current: InputBatchSummary | Mapping[str, Any],
    *,
    deployment_id: str = "unassigned",
    release_id: str | None = None,
    thresholds: DriftThresholdConfig | None = None,
    input_adapter: InputSummaryAdapter | None = None,
) -> DriftEvaluationResult:
    """Evaluate feature-by-feature input data drift using PSI, KS, and Chi-square."""
    cfg = thresholds or DriftThresholdConfig()
    if isinstance(reference, ReferenceProfile):
        if reference.input_summary is None:
            raise MonitoringError(
                f"ReferenceProfile '{reference.reference_id}' has no input_summary baseline."
            )
        ref_sum = reference.input_summary
        ref_id = reference.reference_id
        resolved_release_id = release_id or reference.release_id or "unknown"
    else:
        ref_sum = reference
        ref_id = "inline_input_summary"
        resolved_release_id = release_id or "unknown"

    raw_mapping = current if not isinstance(current, InputBatchSummary) else None
    if isinstance(current, InputBatchSummary):
        cur_sum = current
    else:
        if input_adapter is not None:
            adapter = input_adapter
        elif ref_sum.adapter_name == "image_stats":
            adapter = ImageStatsInputAdapter(num_bins=cfg.psi_bins)
        else:
            adapter = AutoInputSummaryAdapter(num_bins=cfg.psi_bins)
        cur_sum = adapter.summarize_inputs(current, reference_summary=ref_sum)

    now_iso = datetime.now(tz=UTC).isoformat()
    eval_id = f"drift_in_{uuid.uuid4().hex[:14]}"
    assumptions_note = (
        f"Numeric: PSI ({cfg.psi_bins} ref-quantile bins, eps=1e-6) + 2-sample KS; "
        f"Categorical: PSI + 2xK Chi-square; min_samples={cfg.min_samples}."
    )

    if cur_sum.sample_count == 0 or ref_sum.sample_count == 0 or not ref_sum.features:
        return DriftEvaluationResult(
            evaluation_id=eval_id,
            scope="INPUT",
            deployment_id=deployment_id,
            release_id=resolved_release_id,
            reference_id=ref_id,
            status="INVALID",
            sample_count=cur_sum.sample_count,
            reference_sample_count=ref_sum.sample_count,
            feature_results=[],
            evaluated_at=now_iso,
            message="Input drift evaluation invalid: empty reference or current batch.",
            assumptions_note=assumptions_note,
        )

    feat_results: list[FeatureDriftResult] = []
    for fname in sorted(ref_sum.features.keys()):
        ref_feat = ref_sum.features[fname]
        cur_feat = cur_sum.features.get(fname)
        if cur_feat is None:
            feat_results.append(
                FeatureDriftResult(
                    feature_name=fname,
                    feature_kind=ref_feat.kind,
                    method="schema_check",
                    status="INVALID",
                    sample_count=0,
                    reference_count=ref_feat.valid_count,
                    assumptions_met=False,
                    warnings=[f"Feature '{fname}' is missing from current input batch."],
                    message=f"{fname}: INVALID (missing feature in production payload).",
                )
            )
            continue

        if ref_feat.kind != cur_feat.kind:
            feat_results.append(
                FeatureDriftResult(
                    feature_name=fname,
                    feature_kind=ref_feat.kind,
                    method="schema_check",
                    status="INVALID",
                    sample_count=cur_feat.sample_count,
                    reference_count=ref_feat.valid_count,
                    assumptions_met=False,
                    warnings=[f"Type mismatch: ref={ref_feat.kind}, cur={cur_feat.kind}."],
                    message=f"{fname}: INVALID (feature kind mismatch).",
                )
            )
            continue

        if isinstance(ref_feat, NumericFeatureSummary) and isinstance(
            cur_feat, NumericFeatureSummary
        ):
            raw_cur_vec: np.ndarray | None = None
            if (
                raw_mapping is not None
                and fname in raw_mapping
                and isinstance(raw_mapping[fname], (Sequence, np.ndarray))
            ):
                arr = np.asarray(raw_mapping[fname])
                if arr.ndim == 1 and np.issubdtype(arr.dtype, np.number):
                    raw_cur_vec = arr
            _ = raw_cur_vec
            feat_results.append(
                _evaluate_numeric_feature_drift(
                    name=fname,
                    ref_sum=ref_feat,
                    cur_sum=cur_feat,
                    thresholds=cfg,
                    feature_kind="numeric",
                )
            )
        elif isinstance(ref_feat, CategoricalFeatureSummary) and isinstance(
            cur_feat, CategoricalFeatureSummary
        ):
            r_cats = dict(ref_feat.counts)
            c_cats = dict(cur_feat.counts)
            if ref_feat.overflow_count > 0 or cur_feat.overflow_count > 0:
                r_cats["__mon_overflow__"] = ref_feat.overflow_count
                c_cats["__mon_overflow__"] = cur_feat.overflow_count
            feat_results.append(
                _evaluate_categorical_drift(
                    name=fname,
                    ref_counts=r_cats,
                    ref_total=ref_feat.sample_count,
                    ref_valid=ref_feat.valid_count,
                    cur_counts=c_cats,
                    cur_total=cur_feat.sample_count,
                    cur_valid=cur_feat.valid_count,
                    cur_missing=cur_feat.missing_count,
                    thresholds=cfg,
                    feature_kind="categorical",
                )
            )

    overall: DriftStatus = "NORMAL"
    for fr in feat_results:
        overall = _worse_status(overall, fr.status)

    psi_vals = [fr.psi for fr in feat_results if fr.psi is not None]
    p_vals = [fr.p_value for fr in feat_results if fr.p_value is not None]
    max_psi = max(psi_vals) if psi_vals else None
    min_p = min(p_vals) if p_vals else None

    flagged = [fr.feature_name for fr in feat_results if fr.status != "NORMAL"]
    msg = (
        f"Input drift {overall}: {len(flagged)}/{len(feat_results)} features flagged "
        f"({', '.join(flagged[:5])})."
        if flagged
        else f"Input drift NORMAL across {len(feat_results)} feature(s)."
    )

    return DriftEvaluationResult(
        evaluation_id=eval_id,
        scope="INPUT",
        deployment_id=deployment_id,
        release_id=resolved_release_id,
        reference_id=ref_id,
        status=overall,
        sample_count=cur_sum.sample_count,
        reference_sample_count=ref_sum.sample_count,
        max_psi=max_psi,
        min_p_value=min_p,
        feature_results=feat_results,
        evaluated_at=now_iso,
        message=msg,
        assumptions_note=assumptions_note,
    )


def evaluate_prediction_drift(
    reference: ReferenceProfile | PredictionBatchSummary,
    current: PredictionBatchSummary | Mapping[str, Any],
    *,
    deployment_id: str = "unassigned",
    release_id: str | None = None,
    thresholds: DriftThresholdConfig | None = None,
    output_adapter: OutputSummaryAdapter | None = None,
    registry: MonitoringAdapterRegistry | None = None,
) -> DriftEvaluationResult:
    """Evaluate output/prediction distribution drift across classification, multilabel & regression."""  # noqa: E501
    cfg = thresholds or DriftThresholdConfig()
    if isinstance(reference, ReferenceProfile):
        if reference.prediction_summary is None:
            raise MonitoringError(
                f"ReferenceProfile '{reference.reference_id}' has no prediction_summary baseline."
            )
        ref_sum = reference.prediction_summary
        ref_id = reference.reference_id
        resolved_release_id = release_id or reference.release_id or "unknown"
        class_labels = reference.class_labels
    else:
        ref_sum = reference
        ref_id = "inline_prediction_summary"
        resolved_release_id = release_id or "unknown"
        class_labels = None

    if isinstance(current, PredictionBatchSummary):
        cur_sum = current
    else:
        reg = registry or build_default_registry()
        adapter = output_adapter or reg.resolve_output_adapter(ref_sum.task)
        cur_sum = adapter.summarize_outputs(
            current,
            task=ref_sum.task,
            class_labels=class_labels,
            reference_summary=ref_sum,
            num_bins=cfg.psi_bins,
        )

    now_iso = datetime.now(tz=UTC).isoformat()
    eval_id = f"drift_pred_{uuid.uuid4().hex[:14]}"
    assumptions_note = (
        f"Classification classes: PSI + 2xK Chi-square; probabilities/regression targets: "
        f"PSI + 2-sample KS; min_samples={cfg.min_samples}."
    )

    # Check empty, missing, and non-finite outputs explicitly
    if ref_sum.sample_count == 0 or ref_sum.valid_count == 0:
        return DriftEvaluationResult(
            evaluation_id=eval_id,
            scope="PREDICTION",
            deployment_id=deployment_id,
            release_id=resolved_release_id,
            reference_id=ref_id,
            status="INVALID",
            sample_count=cur_sum.sample_count,
            reference_sample_count=ref_sum.sample_count,
            feature_results=[],
            evaluated_at=now_iso,
            message="Prediction drift invalid: reference prediction summary has 0 valid samples.",
            assumptions_note=assumptions_note,
        )

    if cur_sum.sample_count == 0:
        return DriftEvaluationResult(
            evaluation_id=eval_id,
            scope="PREDICTION",
            deployment_id=deployment_id,
            release_id=resolved_release_id,
            reference_id=ref_id,
            status="INVALID",
            sample_count=0,
            reference_sample_count=ref_sum.sample_count,
            feature_results=[],
            evaluated_at=now_iso,
            message="Prediction drift invalid: empty prediction batch (0 samples).",
            assumptions_note=assumptions_note,
        )

    raw_non_finite_rate = cur_sum.non_finite_count / cur_sum.sample_count
    raw_missing_rate = cur_sum.missing_count / cur_sum.sample_count
    non_finite_rate = round(raw_non_finite_rate, 6)
    missing_rate = round(raw_missing_rate, 6)

    if raw_non_finite_rate > cfg.max_non_finite_rate_critical or cur_sum.valid_count == 0:
        return DriftEvaluationResult(
            evaluation_id=eval_id,
            scope="PREDICTION",
            deployment_id=deployment_id,
            release_id=resolved_release_id,
            reference_id=ref_id,
            status="INVALID",
            sample_count=cur_sum.sample_count,
            reference_sample_count=ref_sum.sample_count,
            feature_results=[
                FeatureDriftResult(
                    feature_name="prediction_validity",
                    feature_kind="prediction",
                    method="validity_check",
                    status="INVALID",
                    sample_count=cur_sum.valid_count,
                    reference_count=ref_sum.valid_count,
                    missing_rate=missing_rate,
                    non_finite_rate=non_finite_rate,
                    assumptions_met=False,
                    warnings=[
                        f"Missing outputs={missing_rate:.2%}, "
                        f"non-finite outputs={non_finite_rate:.2%}."
                    ],
                    message="Model outputs contain invalid/non-finite or zero valid predictions.",
                )
            ],
            evaluated_at=now_iso,
            message=(
                f"Prediction drift INVALID: valid={cur_sum.valid_count}, "
                f"missing={cur_sum.missing_count}, non_finite={cur_sum.non_finite_count}."
            ),
            assumptions_note=assumptions_note,
        )

    results: list[FeatureDriftResult] = []
    if ref_sum.predicted_class_counts:
        results.append(
            _evaluate_categorical_drift(
                name="predicted_class",
                ref_counts=ref_sum.predicted_class_counts,
                ref_total=ref_sum.sample_count,
                ref_valid=sum(ref_sum.predicted_class_counts.values()),
                cur_counts=cur_sum.predicted_class_counts,
                cur_total=cur_sum.sample_count,
                cur_valid=sum(cur_sum.predicted_class_counts.values()),
                cur_missing=cur_sum.missing_count,
                thresholds=cfg,
                feature_kind="prediction",
            )
        )

    if ref_sum.probability_summary is not None:
        cur_prob = cur_sum.probability_summary or summarize_numeric_values(
            "max_probability", [], nan_as_missing=False
        )
        results.append(
            _evaluate_numeric_feature_drift(
                name=ref_sum.probability_summary.feature_name,
                ref_sum=ref_sum.probability_summary,
                cur_sum=cur_prob,
                thresholds=cfg,
                feature_kind="prediction",
            )
        )

    if ref_sum.entropy_summary is not None:
        cur_ent = cur_sum.entropy_summary or summarize_numeric_values(
            "predictive_entropy", [], nan_as_missing=False
        )
        results.append(
            _evaluate_numeric_feature_drift(
                name="predictive_entropy",
                ref_sum=ref_sum.entropy_summary,
                cur_sum=cur_ent,
                thresholds=cfg,
                feature_kind="prediction",
            )
        )

    for out_name in sorted(ref_sum.numeric_outputs.keys()):
        ref_num = ref_sum.numeric_outputs[out_name]
        cur_num = cur_sum.numeric_outputs.get(out_name)
        if cur_num is None:
            results.append(
                FeatureDriftResult(
                    feature_name=out_name,
                    feature_kind="prediction",
                    method="schema_check",
                    status="INVALID",
                    sample_count=0,
                    reference_count=ref_num.valid_count,
                    assumptions_met=False,
                    warnings=[f"Numeric prediction output '{out_name}' missing in current batch."],
                    message=f"{out_name}: INVALID (missing output component).",
                )
            )
        else:
            results.append(
                _evaluate_numeric_feature_drift(
                    name=out_name,
                    ref_sum=ref_num,
                    cur_sum=cur_num,
                    thresholds=cfg,
                    feature_kind="prediction",
                )
            )

    if ref_sum.positive_label_counts:
        for lbl_name in sorted(ref_sum.positive_label_counts.keys()):
            ref_pos = max(0, int(ref_sum.positive_label_counts[lbl_name]))
            ref_neg = max(0, ref_sum.valid_count - ref_pos)
            cur_pos = max(0, int(cur_sum.positive_label_counts.get(lbl_name, 0)))
            cur_neg = max(0, cur_sum.valid_count - cur_pos)
            results.append(
                _evaluate_categorical_drift(
                    name=f"{lbl_name}_positive_rate",
                    ref_counts={"positive": ref_pos, "negative": ref_neg},
                    ref_total=ref_sum.sample_count,
                    ref_valid=ref_sum.valid_count,
                    cur_counts={"positive": cur_pos, "negative": cur_neg},
                    cur_total=cur_sum.sample_count,
                    cur_valid=cur_sum.valid_count,
                    cur_missing=cur_sum.missing_count,
                    thresholds=cfg,
                    feature_kind="prediction",
                )
            )

    if not results:
        return DriftEvaluationResult(
            evaluation_id=eval_id,
            scope="PREDICTION",
            deployment_id=deployment_id,
            release_id=resolved_release_id,
            reference_id=ref_id,
            status="INVALID",
            sample_count=cur_sum.valid_count,
            reference_sample_count=ref_sum.valid_count,
            feature_results=[],
            evaluated_at=now_iso,
            message="Prediction drift invalid: reference prediction summary contains no comparable output statistics.",  # noqa: E501
            assumptions_note=assumptions_note,
        )

    overall: DriftStatus = "NORMAL"
    for r in results:
        overall = _worse_status(overall, r.status)

    batch_missing_flagged = False
    if raw_missing_rate >= cfg.max_missing_rate_critical:
        overall = _worse_status(overall, "CRITICAL")
        batch_missing_flagged = True
    elif raw_missing_rate >= cfg.max_missing_rate_warning:
        overall = _worse_status(overall, "WARNING")
        batch_missing_flagged = True

    psi_vals = [r.psi for r in results if r.psi is not None]
    p_vals = [r.p_value for r in results if r.p_value is not None]
    flagged = [r.feature_name for r in results if r.status != "NORMAL"]
    if batch_missing_flagged:
        flagged.append(f"missing_rate={missing_rate:.1%}")
    msg = (
        f"Prediction drift {overall}: {', '.join(flagged)} flagged."
        if flagged
        else f"Prediction drift NORMAL across {len(results)} output component(s)."
    )

    return DriftEvaluationResult(
        evaluation_id=eval_id,
        scope="PREDICTION",
        deployment_id=deployment_id,
        release_id=resolved_release_id,
        reference_id=ref_id,
        status=overall,
        sample_count=cur_sum.valid_count,
        reference_sample_count=ref_sum.valid_count,
        max_psi=max(psi_vals) if psi_vals else None,
        min_p_value=min(p_vals) if p_vals else None,
        feature_results=results,
        evaluated_at=now_iso,
        message=msg,
        assumptions_note=assumptions_note,
    )
