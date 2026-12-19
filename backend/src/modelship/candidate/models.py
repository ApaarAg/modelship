"""Pydantic 2 schemas for candidate packages, verification reports, and quality gates."""

import json
from hashlib import sha256
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

CheckStatus = Literal["PASS", "FAIL", "SKIPPED"]
GateDecisionStatus = Literal["PASS", "FAIL", "INCOMPLETE"]
GateCheckStatus = Literal["PASS", "FAIL", "INCOMPLETE", "NOT_CONFIGURED"]


class CandidateRecord(BaseModel):
    """Durable metadata record stored at ``<candidate_dir>/candidate.json``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["1.0.0"] = "1.0.0"
    candidate_id: str = Field(min_length=1)
    created_at: str = Field(min_length=1)
    software_version: str = Field(min_length=1)
    model_version: str = Field(min_length=1)
    architecture: str = Field(min_length=1)
    framework: str = Field(min_length=1)
    framework_version: str = Field(min_length=1)
    run_id: str | None = None
    checkpoint_format: str = Field(min_length=1)
    checkpoint_sha256: str = Field(min_length=64, max_length=64)
    checkpoint_size_bytes: int = Field(ge=0)
    dataset_manifest_digests: dict[str, str] = Field(default_factory=dict)
    training_config: dict[str, Any] = Field(default_factory=dict)
    class_to_idx: dict[str, int] = Field(default_factory=dict)
    eval_references: dict[str, Any] = Field(default_factory=dict)
    manifest_path: str = "manifest.json"
    manifest_sha256: str = Field(min_length=64, max_length=64)


class VerificationCheck(BaseModel):
    """Structured result for a single candidate integrity verification check."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    check_id: str = Field(min_length=1)
    status: CheckStatus
    expected: str | None = None
    actual: str | None = None
    message: str = Field(min_length=1)


class VerificationReport(BaseModel):
    """Structured candidate verification report (``verification_report.json``)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["1.0.0"] = "1.0.0"
    candidate_id: str | None = None
    candidate_dir: str = Field(min_length=1)
    passed: bool
    checks: list[VerificationCheck]
    verified_at: str = Field(min_length=1)
    software_version: str = Field(min_length=1)
    error: str | None = None


class GateCheckResult(BaseModel):
    """Result of evaluating one quality-gate threshold or rule."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    check_id: str = Field(min_length=1)
    metric: str = Field(min_length=1)
    status: GateCheckStatus
    comparator: str = Field(min_length=1)
    threshold: float | None = None
    actual: float | None = None
    message: str = Field(min_length=1)


class GateReport(BaseModel):
    """Durable gate evaluation report (``gate_report.json``)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["1.0.0"] = "1.0.0"
    candidate_id: str = Field(min_length=1)
    candidate_manifest_sha256: str = Field(min_length=64, max_length=64)
    checkpoint_sha256: str = Field(min_length=64, max_length=64)
    gate_manifest_sha256: str | None = None
    task: str = Field(min_length=1)
    sample_count: int = Field(ge=0)
    evaluated_at: str = Field(min_length=1)
    software_version: str = Field(min_length=1)
    evaluation_config: dict[str, Any] = Field(default_factory=dict)
    metrics: dict[str, Any] = Field(default_factory=dict)
    thresholds: dict[str, float | None] = Field(default_factory=dict)
    checks: list[GateCheckResult]
    decision: GateDecisionStatus
    error: str | None = None


class QualityDecision(BaseModel):
    """Machine-readable release candidate decision (``quality_decision.json``)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["1.0.0"] = "1.0.0"
    candidate_id: str = Field(min_length=1)
    decision: GateDecisionStatus
    verification_passed: bool
    gate_decision: GateDecisionStatus
    checkpoint_sha256: str = Field(min_length=64, max_length=64)
    gate_manifest_sha256: str | None = None
    decided_at: str = Field(min_length=1)
    software_version: str = Field(min_length=1)
    summary: str = Field(min_length=1)
    reasons: list[str] = Field(default_factory=list)


class GateIntegrityRecord(BaseModel):
    """Canonical SHA-256 integrity binding for candidate gate outputs and manifest."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["1.0.0"] = "1.0.0"
    candidate_id: str = Field(min_length=1)
    candidate_manifest_sha256: str = Field(min_length=64, max_length=64)
    checkpoint_sha256: str = Field(min_length=64, max_length=64)
    gate_manifest_sha256: str | None = None
    gate_report_sha256: str = Field(min_length=64, max_length=64)
    quality_decision_sha256: str = Field(min_length=64, max_length=64)
    integrity_sha256: str = Field(min_length=64, max_length=64)

    @classmethod
    def compute_digest(
        cls,
        *,
        schema_version: str = "1.0.0",
        candidate_id: str,
        candidate_manifest_sha256: str,
        checkpoint_sha256: str,
        gate_manifest_sha256: str | None,
        gate_report_sha256: str,
        quality_decision_sha256: str,
    ) -> str:
        payload = {
            "schema_version": schema_version,
            "candidate_id": candidate_id,
            "candidate_manifest_sha256": candidate_manifest_sha256,
            "checkpoint_sha256": checkpoint_sha256,
            "gate_manifest_sha256": gate_manifest_sha256,
            "gate_report_sha256": gate_report_sha256,
            "quality_decision_sha256": quality_decision_sha256,
        }
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return sha256(canonical.encode("utf-8")).hexdigest()
