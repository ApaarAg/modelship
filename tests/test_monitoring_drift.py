"""Tests for Stage 4 statistical drift tests (PSI, KS, Chi-square) & edge cases."""

import subprocess
import sys

import numpy as np
import pytest
from scipy import stats

from modelship.contracts import FeatureSpec, ModelIOSpec, ModelMetadata
from modelship.monitor.drift import (
    build_reference_profile,
    compute_chi2_categorical,
    compute_ks_2samp,
    compute_psi_from_counts,
    evaluate_input_drift,
    evaluate_prediction_drift,
)
from modelship.monitor.models import DriftThresholdConfig


def test_drift_module_imports_without_torch_or_scipy() -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; "
                "from modelship.monitor.drift import evaluate_input_drift; "
                "assert 'torch' not in sys.modules; "
                "assert 'scipy' not in sys.modules"
            ),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout


def test_pure_numpy_ks_and_chi2_match_scipy_reference() -> None:
    rng = np.random.default_rng(123)
    ref = rng.normal(0.0, 1.0, size=150)
    shifted = rng.normal(1.2, 1.0, size=150)

    d_ours, p_ours = compute_ks_2samp(ref, shifted)
    res_scipy = stats.ks_2samp(ref, shifted, method="asymp")
    assert d_ours == pytest.approx(float(res_scipy.statistic), abs=1e-4)
    assert p_ours == pytest.approx(float(res_scipy.pvalue), abs=1e-3)

    ref_cat = {"a": 60, "b": 30, "c": 10}
    cur_cat = {"a": 10, "b": 40, "c": 50}
    chi2_ours, chi2_p_ours, ok, _ = compute_chi2_categorical(ref_cat, cur_cat)
    chi2_scipy, chi2_p_scipy, _, _ = stats.chi2_contingency(
        np.array([[60, 30, 10], [10, 40, 50]]), correction=False
    )
    assert ok is True
    assert chi2_ours == pytest.approx(float(chi2_scipy), rel=1e-4)
    assert chi2_p_ours == pytest.approx(float(chi2_p_scipy), abs=1e-5)

    # Identical distributions give PSI ~ 0
    assert compute_psi_from_counts([25, 25, 25, 25], [25, 25, 25, 25]) == 0.0


def test_input_and_prediction_drift_detection_and_edge_cases() -> None:
    rng = np.random.default_rng(42)
    # 1. Tabular regression model without image/class assumptions
    reg_meta = ModelMetadata(
        name="housing-reg",
        model_version="1.0.0",
        framework="onnx",
        task="tabular_regression",
        io_spec=ModelIOSpec(
            inputs=[FeatureSpec(name="features", dtype="float32", shape=[-1, 2])],
            outputs=[FeatureSpec(name="price", dtype="float32", shape=[-1, 1])],
        ),
    )
    ref_x = rng.normal(0.0, 1.0, size=(200, 2))
    ref_y = ref_x[:, :1] * 2.0 + 10.0

    ref_profile = build_reference_profile(
        reference_id="ref-reg-1",
        model_metadata=reg_meta,
        release_id="rel-reg-1",
        inputs={"features": ref_x},
        outputs={"price": ref_y},
    )

    # Same distribution -> NORMAL
    same_x = rng.normal(0.0, 1.0, size=(120, 2))
    same_y = same_x[:, :1] * 2.0 + 10.0
    in_ok = evaluate_input_drift(ref_profile, {"features": same_x})
    out_ok = evaluate_prediction_drift(ref_profile, {"price": same_y})
    assert in_ok.status == "NORMAL"
    assert out_ok.status == "NORMAL"

    # Strong distribution shift -> CRITICAL
    shift_x = rng.normal(3.5, 1.5, size=(120, 2))
    shift_y = shift_x[:, :1] * 2.0 + 10.0
    in_crit = evaluate_input_drift(ref_profile, {"features": shift_x})
    out_crit = evaluate_prediction_drift(ref_profile, {"price": shift_y})
    assert in_crit.status == "CRITICAL"
    assert out_crit.status == "CRITICAL"
    assert in_crit.max_psi is not None and in_crit.max_psi > 0.25

    # Small batch below min_samples -> INSUFFICIENT_DATA (never silently NORMAL!)
    tiny = evaluate_input_drift(
        ref_profile,
        {"features": ref_x[:5]},
        thresholds=DriftThresholdConfig(min_samples=30),
    )
    assert tiny.status == "INSUFFICIENT_DATA"

    # Empty batch -> INVALID
    empty_in = evaluate_input_drift(ref_profile, {"features": np.empty((0, 2))})
    empty_out = evaluate_prediction_drift(ref_profile, {"price": np.empty((0, 1))})
    assert empty_in.status == "INVALID"
    assert empty_out.status == "INVALID"

    # Non-finite outputs -> INVALID
    nan_out = evaluate_prediction_drift(
        ref_profile, {"price": np.array([[10.0], [float("nan")], [11.0]] * 15)}
    )
    assert nan_out.status == "INVALID"

    # All-missing outputs -> INVALID; high missing fraction -> CRITICAL (never NORMAL)
    all_miss_out = evaluate_prediction_drift(ref_profile, {"price": None})
    assert all_miss_out.status == "INVALID"
    part_miss_out = evaluate_prediction_drift(ref_profile, {"price": [None, [10.0], [11.0]] * 15})
    assert part_miss_out.status == "CRITICAL"


def test_classification_and_multilabel_and_constant_shift_drift() -> None:
    rng = np.random.default_rng(9)
    # Grayscale image classification (1 channel, 4 classes)
    img_meta = ModelMetadata(
        name="gray-clf",
        model_version="1.0.0",
        framework="onnx",
        task="image_classification",
        io_spec=ModelIOSpec(
            inputs=[FeatureSpec(name="img", dtype="float32", shape=[-1, 1, 8, 8])],
            outputs=[FeatureSpec(name="logits", dtype="float32", shape=[-1, 4])],
        ),
    )
    ref_imgs = np.zeros((80, 1, 8, 8), dtype=np.float32)  # Constant pixel value 0.0!
    ref_logits = np.tile([4.0, 0.5, 0.2, 0.1], (80, 1))
    ref = build_reference_profile(
        reference_id="ref-img-const",
        model_metadata=img_meta,
        inputs={"img": ref_imgs},
        outputs={"logits": ref_logits},
        class_labels=["alpha", "beta", "gamma", "delta"],
    )

    # Constant reference shifted to pixel=1.0 must trigger CRITICAL (not 0 PSI)
    shifted_imgs = np.ones((60, 1, 8, 8), dtype=np.float32)
    shifted_in = evaluate_input_drift(ref, {"img": shifted_imgs})
    assert shifted_in.status == "CRITICAL"

    # Predicted class drift: all predictions flip to delta
    shifted_logits = np.tile([0.1, 0.1, 0.2, 4.5], (60, 1))
    shifted_pred = evaluate_prediction_drift(ref, {"logits": shifted_logits})
    assert shifted_pred.status == "CRITICAL"

    # Multilabel drift without softmax assumptions
    ml_meta = ModelMetadata(
        name="tagger",
        model_version="1.0.0",
        framework="onnx",
        task="multilabel",
        io_spec=ModelIOSpec(
            inputs=[FeatureSpec(name="x", dtype="float32", shape=[-1, 3])],
            outputs=[FeatureSpec(name="probs", dtype="float32", shape=[-1, 3])],
        ),
    )
    ml_ref = build_reference_profile(
        reference_id="ref-ml",
        model_metadata=ml_meta,
        outputs={"probs": rng.uniform(0.05, 0.25, size=(100, 3))},
        class_labels=["t0", "t1", "t2"],
    )
    ml_ok = evaluate_prediction_drift(ml_ref, {"probs": rng.uniform(0.05, 0.25, size=(60, 3))})
    assert ml_ok.status == "NORMAL"
    ml_shift = evaluate_prediction_drift(ml_ref, {"probs": rng.uniform(0.75, 0.99, size=(60, 3))})
    assert ml_shift.status == "CRITICAL"


def test_chi2_small_cell_assumptions_and_missing_input_schema() -> None:
    # Small expected cells trigger Cochran assumption warning without crashing
    _, _, ok, warns = compute_chi2_categorical(
        {"a": 2, "b": 2, "c": 20, "d": 1},
        {"a": 1, "b": 3, "c": 22, "d": 2},
    )
    assert ok is False
    assert warns

    # Missing tabular feature & high NaN rate explicitly flagged (never NORMAL)
    reg_meta = ModelMetadata(
        name="tab-clf",
        model_version="1.0.0",
        framework="onnx",
        task="tabular_classification",
        io_spec=ModelIOSpec(
            inputs=[FeatureSpec(name="f", dtype="float32", shape=[-1, 2])],
            outputs=[FeatureSpec(name="logits", dtype="float32", shape=[-1, 2])],
        ),
    )
    rng = np.random.default_rng(1)
    ref_p = build_reference_profile(
        reference_id="ref-tab",
        model_metadata=reg_meta,
        inputs={"f": rng.normal(0.0, 1.0, size=(80, 2))},
    )
    missing_feat = evaluate_input_drift(ref_p, {"other": rng.normal(0.0, 1.0, size=(50, 1))})
    assert missing_feat.status == "INVALID"

    nan_tab = rng.normal(0.0, 1.0, size=(50, 2))
    nan_tab[:20, 0] = float("nan")  # 40% missing on column 0
    nan_res = evaluate_input_drift(ref_p, {"f": nan_tab})
    assert nan_res.status == "CRITICAL"
