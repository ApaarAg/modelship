"""Tests for Stage 1 monitoring contracts, model-agnostic adapters, and PyTorch isolation."""

import subprocess
import sys

import numpy as np
import pytest

from modelship.contracts import FeatureSpec, ModelIOSpec
from modelship.exceptions import MonitoringError
from modelship.monitor import (
    AlertThresholdConfig,
    ClassificationOutputAdapter,
    ClassificationPerformanceAdapter,
    DriftThresholdConfig,
    ImageStatsInputAdapter,
    MultilabelOutputAdapter,
    MultilabelPerformanceAdapter,
    RegressionOutputAdapter,
    RegressionPerformanceAdapter,
    TabularNumericInputAdapter,
    build_default_registry,
    summarize_categorical_values,
    summarize_numeric_values,
)


def test_monitor_imports_without_torch_or_scipy() -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; "
                "import modelship.monitor; "
                "assert 'torch' not in sys.modules; "
                "assert 'mlflow' not in sys.modules; "
                "assert 'scipy' not in sys.modules"
            ),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout


def test_threshold_config_validators_reject_invalid_ordering() -> None:
    with pytest.raises(ValueError, match="psi_critical"):
        DriftThresholdConfig(psi_warning=0.3, psi_critical=0.1)
    with pytest.raises(ValueError, match="ks_alpha_critical"):
        DriftThresholdConfig(ks_alpha_warning=0.01, ks_alpha_critical=0.05)
    with pytest.raises(ValueError, match="latency_p95_critical_ms"):
        AlertThresholdConfig(latency_p95_warning_ms=500.0, latency_p95_critical_ms=100.0)
    with pytest.raises(ValueError, match="min_classification_accuracy_critical"):
        AlertThresholdConfig(
            min_classification_accuracy_warning=0.60,
            min_classification_accuracy_critical=0.80,
        )


def test_numeric_and_categorical_summaries_track_missing_non_finite_and_cap() -> None:
    num = summarize_numeric_values(
        "age",
        [10.0, 20.0, None, float("nan"), float("inf"), 30.0],
        nan_as_missing=True,
    )
    assert num.sample_count == 6
    assert num.valid_count == 3
    assert num.missing_count == 2  # None + NaN
    assert num.non_finite_count == 1  # Inf
    assert sum(num.bin_counts) == 3

    cat = summarize_categorical_values(
        "city", [f"c_{i}" for i in range(100)] + [None], max_categories=10
    )
    assert cat.sample_count == 101
    assert cat.missing_count == 1
    assert cat.valid_count == 100
    assert "__other__" in cat.counts
    assert len(cat.counts) == 10
    assert sum(cat.counts.values()) == 100


def test_model_agnostic_input_adapters_never_store_raw_images_or_assume_channels() -> None:
    # 1-channel grayscale image (not hardcoded to 3 RGB / 224x224)
    gray = np.random.default_rng(7).uniform(0, 1, size=(8, 1, 16, 16)).astype(np.float32)
    img_summary = ImageStatsInputAdapter().summarize_inputs({"scan": gray})
    assert img_summary.sample_count == 8
    assert "scan_ch0_mean" in img_summary.features
    assert "scan_ch0_std" in img_summary.features
    assert "scan_ch1_mean" not in img_summary.features
    assert img_summary.metadata["raw_images_stored"] is False

    # 2D tabular multi-feature matrix
    tab = np.column_stack([np.linspace(0, 1, 20), np.linspace(10, 20, 20)])
    tab_summary = TabularNumericInputAdapter().summarize_inputs({"features": tab})
    assert tab_summary.sample_count == 20
    assert "features[0]" in tab_summary.features
    assert "features[1]" in tab_summary.features

    # Registry auto-resolves dynamically via ModelIOSpec
    reg = build_default_registry()
    io_img = ModelIOSpec(
        inputs=[FeatureSpec(name="x", dtype="float32", shape=[-1, 1, 16, 16])],
        outputs=[FeatureSpec(name="y", dtype="float32", shape=[-1, 5])],
    )
    assert reg.resolve_input_adapter("custom_vision", io_spec=io_img).adapter_name == "image_stats"


def test_output_and_evaluation_adapters_across_tasks() -> None:
    # 5-class classification logits
    logits = np.array([[5.0, 0.1, 0.1, 0.1, 0.1], [0.1, 0.1, 4.0, 0.1, 0.1]])
    clf_adapter = ClassificationOutputAdapter()
    clf_sum = clf_adapter.summarize_outputs(
        {"logits": logits}, class_labels=["a", "b", "c", "d", "e"]
    )
    assert clf_sum.valid_count == 2
    assert clf_sum.predicted_class_counts == {"a": 1, "c": 1}
    assert clf_sum.output_is_probabilities is False
    outcomes = clf_adapter.extract_prediction_outcomes(
        {"logits": logits}, class_labels=["a", "b", "c", "d", "e"]
    )
    assert [o.predicted_value for o in outcomes] == ["a", "c"]

    # Multilabel output
    ml_probs = np.array([[0.9, 0.2, 0.8], [0.1, 0.7, 0.6]])
    ml_sum = MultilabelOutputAdapter().summarize_outputs(
        {"probs": ml_probs}, class_labels=["cat", "dog", "bird"]
    )
    assert ml_sum.positive_label_counts == {"cat": 1, "dog": 1, "bird": 2}
    ml_metrics, _ = MultilabelPerformanceAdapter().evaluate(
        [[1, 0, 1], [0, 1, 1]], [[1, 0, 1], [0, 1, 1]]
    )
    assert ml_metrics["exact_match_accuracy"] == 1.0
    assert ml_metrics["micro_f1"] == 1.0

    # Regression output + zero-variance R2 safety
    reg_sum = RegressionOutputAdapter().summarize_outputs(
        {"preds": np.array([[10.5], [12.0], [float("nan")]])}
    )
    assert reg_sum.sample_count == 3
    assert reg_sum.valid_count == 2
    assert reg_sum.non_finite_count == 1
    assert "target_0" in reg_sum.numeric_outputs

    reg_metrics, warnings = RegressionPerformanceAdapter().evaluate([5.0, 5.0], [4.0, 6.0])
    assert reg_metrics["mae"] == 1.0
    assert reg_metrics["rmse"] == 1.0
    assert reg_metrics["r2"] is None
    assert reg_metrics["r2_computable"] is False
    assert warnings

    clf_metrics, _ = ClassificationPerformanceAdapter().evaluate(
        ["a", "b", "c", "a"], ["a", "b", "a", "a"], class_labels=["a", "b", "c"]
    )
    assert clf_metrics["accuracy"] == 0.75

    # Unknown custom evaluation task raises clear error unless custom adapter registered
    reg = build_default_registry()
    with pytest.raises(MonitoringError, match="No performance evaluation adapter"):
        reg.resolve_evaluation_adapter("graph_ranking")
