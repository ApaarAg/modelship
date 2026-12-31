"""Tests for Stage 3 quality-gate configuration and threshold evaluation."""

from pathlib import Path

import pytest

from modelship.exceptions import QualityGateError
from modelship.gates.config import QualityGateConfig, load_gate_config
from modelship.gates.evaluator import evaluate_thresholds


def test_quality_gate_all_thresholds_pass() -> None:
    cfg = QualityGateConfig(
        min_accuracy=0.75,
        min_macro_f1=0.70,
        min_recall=0.70,
        max_model_size_mb=50.0,
    )
    metrics = {
        "total_samples": 100,
        "accuracy": 0.82,
        "macro_f1": 0.80,
        "macro_recall": 0.79,
        "model_size_mb": 42.5,
    }
    checks, decision = evaluate_thresholds(metrics, cfg)
    assert decision == "PASS"
    by_id = {c.check_id: c for c in checks}
    assert by_id["min_accuracy"].status == "PASS"
    assert by_id["max_latency_ms"].status == "NOT_CONFIGURED"


def test_quality_gate_one_and_multiple_failures() -> None:
    cfg = QualityGateConfig(min_accuracy=0.80, min_macro_f1=0.75, max_model_size_mb=10.0)
    metrics_one_fail = {
        "total_samples": 50,
        "accuracy": 0.78,
        "macro_f1": 0.76,
        "model_size_mb": 5.0,
    }
    _, decision1 = evaluate_thresholds(metrics_one_fail, cfg)
    assert decision1 == "FAIL"

    metrics_multi_fail = {
        "total_samples": 50,
        "accuracy": 0.50,
        "macro_f1": 0.40,
        "model_size_mb": 20.0,
    }
    checks2, decision2 = evaluate_thresholds(metrics_multi_fail, cfg)
    assert decision2 == "FAIL"
    failed = [c.check_id for c in checks2 if c.status == "FAIL"]
    assert set(failed) == {"min_accuracy", "min_macro_f1", "max_model_size_mb"}


def test_quality_gate_missing_metric_and_no_thresholds_return_incomplete() -> None:
    cfg_with_latency = QualityGateConfig(min_accuracy=0.5, max_latency_ms=10.0)
    metrics_missing_latency = {"total_samples": 50, "accuracy": 0.9}
    checks, decision = evaluate_thresholds(metrics_missing_latency, cfg_with_latency)
    assert decision == "INCOMPLETE"
    assert any(c.check_id == "max_latency_ms" and c.status == "INCOMPLETE" for c in checks)

    # Zero configured thresholds must never vacuously PASS
    empty_cfg = QualityGateConfig()
    _, decision_empty = evaluate_thresholds({"total_samples": 50, "accuracy": 0.9}, empty_cfg)
    assert decision_empty == "INCOMPLETE"

    # Evaluation error yields INCOMPLETE
    _, decision_err = evaluate_thresholds(
        {"total_samples": 0},
        QualityGateConfig(min_accuracy=0.5),
        evaluation_error="Integrity failed",
    )
    assert decision_err == "INCOMPLETE"


def test_load_gate_config_yaml_and_invalid_rejected(tmp_path: Path) -> None:
    valid_yaml = tmp_path / "gate.yaml"
    valid_yaml.write_text("min_accuracy: 0.75\nmax_model_size_mb: 100.0\n", encoding="utf-8")
    cfg = load_gate_config(valid_yaml)
    assert cfg.min_accuracy == 0.75
    assert cfg.max_model_size_mb == 100.0

    bad_yaml = tmp_path / "bad_gate.yaml"
    bad_yaml.write_text("min_accuracy: 1.5\n", encoding="utf-8")
    with pytest.raises(QualityGateError, match="Invalid quality-gate configuration"):
        load_gate_config(bad_yaml)

    unknown_yaml = tmp_path / "unknown.yaml"
    unknown_yaml.write_text("unknown_threshold: 0.5\n", encoding="utf-8")
    with pytest.raises(QualityGateError, match="Invalid quality-gate configuration"):
        load_gate_config(unknown_yaml)
