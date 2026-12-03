"""Model candidate packaging, manifest integrity, and verification."""

from typing import Any

from modelship.candidate.manifest import (
    load_manifest,
    save_manifest,
    validate_manifest_integrity,
    verify_artifact,
)
from modelship.candidate.models import (
    CandidateRecord,
    GateCheckResult,
    GateDecisionStatus,
    GateReport,
    QualityDecision,
    VerificationCheck,
    VerificationReport,
)
from modelship.candidate.verifier import verify_candidate

_LAZY_PACKAGER = frozenset({"create_candidate", "create_candidate_from_run"})


def __getattr__(name: str) -> Any:
    if name in _LAZY_PACKAGER:
        from modelship.candidate import packager

        return getattr(packager, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "CandidateRecord",
    "GateCheckResult",
    "GateDecisionStatus",
    "GateReport",
    "QualityDecision",
    "VerificationCheck",
    "VerificationReport",
    "create_candidate",
    "create_candidate_from_run",
    "load_manifest",
    "save_manifest",
    "validate_manifest_integrity",
    "verify_artifact",
    "verify_candidate",
]
