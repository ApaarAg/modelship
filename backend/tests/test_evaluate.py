"""Tests for classification evaluation metrics, confusion matrix, and curve analysis."""

import pytest

from modelship.exceptions import TrainingError
from modelship.train.evaluate import compute_classification_metrics, compute_curve_analysis


def test_classification_metrics_precision_recall_f1_and_confusion() -> None:
    class_names = ["cat", "dog", "bird"]
    # True:  cat x2, dog x2, bird x2
    # Pred:  cat->cat x2; dog->dog x1, cat x1; bird->bird x1, dog x1
    y_true = [0, 0, 1, 1, 2, 2]
    y_pred = [0, 0, 1, 0, 2, 1]

    res = compute_classification_metrics(y_true, y_pred, class_names)
    assert res["total_samples"] == 6
    assert res["accuracy"] == pytest.approx(4 / 6)
    assert res["confusion_matrix"] == [
        [2, 0, 0],
        [1, 1, 0],
        [0, 1, 1],
    ]
    assert res["per_class"]["cat"]["precision"] == pytest.approx(2 / 3)
    assert res["per_class"]["cat"]["recall"] == pytest.approx(1.0)
    assert res["per_class"]["dog"]["precision"] == pytest.approx(0.5)
    assert res["per_class"]["dog"]["recall"] == pytest.approx(0.5)
    assert res["per_class"]["bird"]["precision"] == pytest.approx(1.0)
    assert res["per_class"]["bird"]["recall"] == pytest.approx(0.5)
    assert res["macro_f1"] > 0.0
    assert res["weighted_f1"] > 0.0
    assert "macro avg" in res["classification_report"]
    assert "weighted avg" in res["classification_report"]


def test_classification_metrics_rejects_bad_inputs() -> None:
    with pytest.raises(TrainingError, match="does not match"):
        compute_classification_metrics([0, 1], [0], ["a", "b"])
    with pytest.raises(TrainingError, match="zero samples"):
        compute_classification_metrics([], [], ["a", "b"])
    with pytest.raises(TrainingError, match="out of range"):
        compute_classification_metrics([0, 5], [0, 1], ["a", "b"])


def test_curve_analysis_computes_generalization_gap() -> None:
    history = [
        {"train_loss": 1.2, "val_loss": 1.1, "train_accuracy": 0.5, "val_accuracy": 0.55},
        {"train_loss": 0.6, "val_loss": 0.9, "train_accuracy": 0.8, "val_accuracy": 0.65},
    ]
    curves = compute_curve_analysis(history)
    assert curves["epochs_completed"] == 2
    assert curves["final_train_accuracy"] == pytest.approx(0.8)
    assert curves["final_val_accuracy"] == pytest.approx(0.65)
    assert curves["train_val_accuracy_gap"] == pytest.approx(0.15)
