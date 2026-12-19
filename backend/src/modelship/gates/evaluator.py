"""Extensible task evaluation protocol and quality-gate threshold engine."""

from collections.abc import Sequence
from typing import Any, Protocol

import torch
import torch.nn as nn
from torch.utils.data import DataLoader

from modelship.candidate.models import GateCheckResult, GateDecisionStatus
from modelship.gates.config import QualityGateConfig
from modelship.train.evaluate import evaluate_model_loader


class TaskEvaluator(Protocol):
    """Extensible evaluator interface for task-specific gate metrics."""

    task_name: str

    def evaluate(
        self,
        *,
        model: nn.Module,
        loader: DataLoader[Any],
        device: torch.device,
        class_names: Sequence[str],
    ) -> dict[str, Any]:
        """Compute task-specific evaluation metrics over ``loader``."""


class ClassificationTaskEvaluator:
    """Default classification evaluator producing accuracy, precision, recall, F1, and CM."""

    task_name: str = "image_classification"

    def evaluate(
        self,
        *,
        model: nn.Module,
        loader: DataLoader[Any],
        device: torch.device,
        class_names: Sequence[str],
    ) -> dict[str, Any]:
        return evaluate_model_loader(
            model=model,
            loader=loader,
            device=device,
            class_names=class_names,
        )


def _eval_threshold_rule(
    *,
    check_id: str,
    metric: str,
    comparator: str,
    threshold: float | None,
    metrics: dict[str, Any],
) -> GateCheckResult:
    if threshold is None:
        return GateCheckResult(
            check_id=check_id,
            metric=metric,
            status="NOT_CONFIGURED",
            comparator=comparator,
            threshold=None,
            actual=float(metrics[metric]) if metrics.get(metric) is not None else None,
            message=f"Threshold '{check_id}' is not configured.",
        )

    raw_val = metrics.get(metric)
    if raw_val is None:
        return GateCheckResult(
            check_id=check_id,
            metric=metric,
            status="INCOMPLETE",
            comparator=comparator,
            threshold=threshold,
            actual=None,
            message=f"Required metric '{metric}' is missing; cannot satisfy '{check_id}'.",
        )

    actual = float(raw_val)
    passed = actual >= threshold if comparator == ">=" else actual <= threshold
    status = "PASS" if passed else "FAIL"
    verdict = "met" if passed else "failed"
    return GateCheckResult(
        check_id=check_id,
        metric=metric,
        status=status,
        comparator=comparator,
        threshold=threshold,
        actual=actual,
        message=f"{check_id} {verdict}: {metric}={actual:.6g} (required {comparator} {threshold}).",
    )


def evaluate_thresholds(
    metrics: dict[str, Any],
    gate_config: QualityGateConfig,
    *,
    evaluation_error: str | None = None,
) -> tuple[list[GateCheckResult], GateDecisionStatus]:
    """Compare measured metrics against ``gate_config`` and derive PASS/FAIL/INCOMPLETE."""
    checks: list[GateCheckResult] = []

    sample_count_raw = metrics.get("total_samples")
    if sample_count_raw is None:
        checks.append(
            GateCheckResult(
                check_id="min_sample_count",
                metric="total_samples",
                status="INCOMPLETE",
                comparator=">=",
                threshold=float(gate_config.min_sample_count),
                actual=None,
                message="Sample count is missing from evaluation evidence.",
            )
        )
    else:
        sample_count = int(sample_count_raw)
        if sample_count == 0:
            checks.append(
                GateCheckResult(
                    check_id="min_sample_count",
                    metric="total_samples",
                    status="INCOMPLETE",
                    comparator=">=",
                    threshold=float(gate_config.min_sample_count),
                    actual=0.0,
                    message="Evaluation dataset contained 0 samples.",
                )
            )
        elif sample_count < gate_config.min_sample_count:
            checks.append(
                GateCheckResult(
                    check_id="min_sample_count",
                    metric="total_samples",
                    status="FAIL",
                    comparator=">=",
                    threshold=float(gate_config.min_sample_count),
                    actual=float(sample_count),
                    message=(
                        f"Evaluated {sample_count} samples, below minimum "
                        f"{gate_config.min_sample_count}."
                    ),
                )
            )
        else:
            checks.append(
                GateCheckResult(
                    check_id="min_sample_count",
                    metric="total_samples",
                    status="PASS",
                    comparator=">=",
                    threshold=float(gate_config.min_sample_count),
                    actual=float(sample_count),
                    message=(
                        f"Evaluated {sample_count} samples (>= {gate_config.min_sample_count})."
                    ),
                )
            )

    standard_rules: tuple[tuple[str, str, str, float | None], ...] = (
        ("min_accuracy", "accuracy", ">=", gate_config.min_accuracy),
        ("min_macro_f1", "macro_f1", ">=", gate_config.min_macro_f1),
        ("min_weighted_f1", "weighted_f1", ">=", gate_config.min_weighted_f1),
        ("min_recall", "macro_recall", ">=", gate_config.min_recall),
        ("max_model_size_mb", "model_size_mb", "<=", gate_config.max_model_size_mb),
        ("max_latency_ms", "latency_ms", "<=", gate_config.max_latency_ms),
    )
    for check_id, metric, comp, threshold in standard_rules:
        checks.append(
            _eval_threshold_rule(
                check_id=check_id,
                metric=metric,
                comparator=comp,
                threshold=threshold,
                metrics=metrics,
            )
        )

    for key, threshold in sorted(gate_config.custom_min_thresholds.items()):
        checks.append(
            _eval_threshold_rule(
                check_id=f"min_{key}",
                metric=key,
                comparator=">=",
                threshold=threshold,
                metrics=metrics,
            )
        )

    for key, threshold in sorted(gate_config.custom_max_thresholds.items()):
        checks.append(
            _eval_threshold_rule(
                check_id=f"max_{key}",
                metric=key,
                comparator="<=",
                threshold=threshold,
                metrics=metrics,
            )
        )

    if evaluation_error is not None:
        return checks, "INCOMPLETE"
    if any(c.status == "FAIL" for c in checks):
        return checks, "FAIL"
    if any(c.status == "INCOMPLETE" for c in checks):
        return checks, "INCOMPLETE"
    if not gate_config.has_any_threshold():
        return checks, "INCOMPLETE"
    return checks, "PASS"
