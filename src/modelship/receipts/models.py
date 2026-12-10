"""Pydantic 2 contracts for releases, receipts, signing, attestations, and authorization."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from modelship.contracts.base import ModelShipContract
from modelship.contracts.models import ModelMetadata

ReleaseStatus = Literal["CREATED", "VERIFIED", "ACTIVE", "SUPERSEDED", "REVOKED"]
ReceiptVerificationStatus = Literal["VALID", "INVALID", "INCOMPLETE"]
KeyStatus = Literal["active", "retired", "revoked"]


class ReleaseReceipt(ModelShipContract):
    """Immutable, canonical-JSON release receipt.

    All ratio metrics in ``metrics_scaled`` and ``applied_requirements`` are scaled
    as integer basis points (``x10000``, e.g., ``0.8500 -> 8500``) to keep the
    canonical payload float-free. Size metrics are exact byte integers.
    Does NOT embed its own digest; compute externally over ``to_canonical_bytes()``.
    """

    release_id: str = Field(min_length=1)
    release_version: str = Field(min_length=1)
    candidate_id: str = Field(min_length=1)
    candidate_manifest_sha256: str = Field(min_length=64, max_length=64)
    artifact_sha256: str = Field(min_length=64, max_length=64)
    artifact_size_bytes: int = Field(ge=0)
    preprocess_spec_sha256: str = Field(min_length=64, max_length=64)
    gate_report_sha256: str = Field(min_length=64, max_length=64)
    gate_manifest_sha256: str | None = None
    gate_split: str = Field(min_length=1)
    gate_sample_count: int = Field(ge=1)
    gate_decision: Literal["PASS"] = "PASS"
    metrics_scale_note: str = "ratios scaled x10000 (basis points); sizes in bytes"
    metrics_scaled: dict[str, int] = Field(default_factory=dict)
    applied_requirements: dict[str, int] = Field(default_factory=dict)
    checks_summary: list[dict[str, str]] = Field(default_factory=list)
    model_metadata: ModelMetadata
    run_id: str | None = None
    created_at: str = Field(min_length=1)
    software_version: str = Field(min_length=1)
    release_created: bool = True


class ReleaseRecord(BaseModel):
    """Mutable lifecycle record referencing an immutable candidate and receipt."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0.0"] = "1.0.0"
    release_id: str = Field(min_length=1)
    release_version: str = Field(min_length=1)
    candidate_id: str = Field(min_length=1)
    candidate_dir: str = Field(min_length=1)
    candidate_manifest_sha256: str = Field(min_length=64, max_length=64)
    artifact_relative_path: str = Field(min_length=1)
    artifact_sha256: str = Field(min_length=64, max_length=64)
    artifact_size_bytes: int = Field(ge=0)
    preprocess_spec_sha256: str = Field(min_length=64, max_length=64)
    gate_report_sha256: str = Field(min_length=64, max_length=64)
    gate_decision: Literal["PASS"] = "PASS"
    run_id: str | None = None
    model_metadata: ModelMetadata
    status: ReleaseStatus = "CREATED"
    previous_release_id: str | None = None
    receipt_sha256: str = Field(min_length=64, max_length=64)
    created_at: str = Field(min_length=1)
    updated_at: str = Field(min_length=1)
    revoked_reason: str | None = None
    revoked_at: str | None = None


class VerificationDetail(BaseModel):
    """Single structured check entry in receipt/release verification."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    check_id: str = Field(min_length=1)
    status: ReceiptVerificationStatus
    expected: str | None = None
    actual: str | None = None
    message: str = Field(min_length=1)


class SignatureEnvelope(BaseModel):
    """Detached asymmetric signature metadata over a release receipt digest."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["1.0.0"] = "1.0.0"
    key_id: str = Field(min_length=1)
    algorithm: Literal["ed25519"] = "ed25519"
    receipt_sha256: str = Field(min_length=64, max_length=64)
    signature_b64: str = Field(min_length=1)
    signed_at: str = Field(min_length=1)
    signer_mode: Literal["local", "ci"] = "local"


class KeyMetadata(BaseModel):
    """Public metadata for a signing/verification key (never stores private material)."""

    model_config = ConfigDict(extra="forbid")

    key_id: str = Field(min_length=1)
    algorithm: Literal["ed25519"] = "ed25519"
    public_key_pem: str = Field(min_length=1)
    public_key_sha256: str = Field(min_length=64, max_length=64)
    status: KeyStatus = "active"
    created_at: str = Field(min_length=1)
    trusted_at: str | None = None
    retired_at: str | None = None
    revoked_at: str | None = None
    note: str | None = None


class TrustPolicy(BaseModel):
    """Explicit trust policy separating key validity from operational trust."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0.0"] = "1.0.0"
    require_signature: bool = False
    trusted_keys: dict[str, KeyMetadata] = Field(default_factory=dict)
    require_attestation: bool = False
    allow_cached_attestation: bool = False
    attestation_repo: str | None = None
    attestation_owner: str | None = None
    attestation_workflow: str | None = None


class AttestationEvidence(BaseModel):
    """Verified or recorded external provenance attestation summary."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["1.0.0"] = "1.0.0"
    provider: str = Field(min_length=1)
    status: ReceiptVerificationStatus
    subject_sha256: str = Field(min_length=64, max_length=64)
    repository: str | None = None
    workflow: str | None = None
    bundle_path: str | None = None
    verified_at: str = Field(min_length=1)
    message: str = Field(min_length=1)


class ReceiptVerificationResult(BaseModel):
    """Structured verification output for a release receipt and its evidence."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["1.0.0"] = "1.0.0"
    release_id: str = Field(min_length=1)
    status: ReceiptVerificationStatus
    receipt_sha256: str | None = None
    signature_valid: bool | None = None
    signature_trusted: bool | None = None
    attestation_status: ReceiptVerificationStatus | None = None
    checks: list[VerificationDetail]
    verified_at: str = Field(min_length=1)
    software_version: str = Field(min_length=1)
    error: str | None = None


class AuthorizationPolicy(BaseModel):
    """Authorization policy supporting solo-developer mode and future team rules."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    mode: Literal["solo", "team"] = "solo"
    require_distinct_approver: bool = False
    required_approvers: int = Field(default=1, ge=1)
    allowed_environments: tuple[str, ...] = ("staging", "production")


class PromotionAuthorization(BaseModel):
    """Durable promotion authorization record (distinct from live deployment)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["1.0.0"] = "1.0.0"
    promotion_id: str = Field(min_length=1)
    release_id: str = Field(min_length=1)
    release_receipt_sha256: str = Field(min_length=64, max_length=64)
    target_environment: str = Field(min_length=1)
    previous_active_release_id: str | None = None
    previous_promotion_id: str | None = None
    requested_by: str = Field(min_length=1)
    approved_by: str = Field(min_length=1)
    executed_by: str = Field(min_length=1)
    solo_mode: bool = True
    separation_of_duties_enforced: bool = False
    authorization_policy: AuthorizationPolicy = Field(default_factory=AuthorizationPolicy)
    decision: Literal["APPROVED", "REJECTED"] = "APPROVED"
    reason: str = Field(min_length=1)
    authorized_at: str = Field(min_length=1)


class RollbackAuthorization(BaseModel):
    """Durable rollback authorization record (authorizes, does not execute deployment)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["1.0.0"] = "1.0.0"
    rollback_id: str = Field(min_length=1)
    target_environment: str = Field(min_length=1)
    current_active_release_id: str | None = None
    target_release_id: str = Field(min_length=1)
    target_release_receipt_sha256: str = Field(min_length=64, max_length=64)
    previous_promotion_id: str | None = None
    requested_by: str = Field(min_length=1)
    approved_by: str = Field(min_length=1)
    executed_by: str = Field(min_length=1)
    solo_mode: bool = True
    separation_of_duties_enforced: bool = False
    decision: Literal["APPROVED", "REJECTED"] = "APPROVED"
    reason: str = Field(min_length=1)
    authorized_at: str = Field(min_length=1)
