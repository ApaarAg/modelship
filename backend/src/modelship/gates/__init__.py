"""Quality-gate configuration, extensible evaluators, and candidate gate runner."""

from modelship.gates.config import QualityGateConfig, load_gate_config
from modelship.gates.evaluator import (
    ClassificationTaskEvaluator,
    TaskEvaluator,
    evaluate_thresholds,
)
from modelship.gates.runner import evaluate_candidate_gate, read_candidate_reports

__all__ = [
    "ClassificationTaskEvaluator",
    "QualityGateConfig",
    "TaskEvaluator",
    "evaluate_candidate_gate",
    "evaluate_thresholds",
    "load_gate_config",
    "read_candidate_reports",
]
