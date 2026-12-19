"""Pydantic schemas for releases, receipts, signing, verification, promotions, exports, packages."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class CreateReleaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_id: str = Field(..., min_length=1, max_length=128)
    release_version: str | None = Field(default=None, min_length=1, max_length=64)
    release_id: str | None = Field(default=None, min_length=1, max_length=128)
    previous_release_id: str | None = Field(default=None, min_length=1, max_length=128)


class SignReleaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key_id: str = Field(..., min_length=1, max_length=128)
    signer_mode: Literal["local", "ci"] = "local"


class CreatePromotionRequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_environment: Literal["staging", "production"] = "staging"
    reason: str = Field(..., min_length=3, max_length=500)


class ApprovalRequestItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: str
    action_type: str
    target_release_id: str
    target_environment: str
    requested_by_user_id: str
    requested_by_username: str
    reason: str
    status: str
    consumed_resource_id: str | None = None
    created_at: str
    expires_at: str | None = None
    consumed_at: str | None = None


class PromoteReleaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_environment: Literal["staging", "production"] = "staging"
    reason: str = Field(..., min_length=3, max_length=500)
    approval_request_id: str | None = Field(default=None, min_length=1, max_length=128)
    confirm: bool = False
    activate: bool = False


class RevokeReleaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(..., min_length=3, max_length=500)


class ReleaseItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    release_id: str
    candidate_id: str
    model_id: str
    release_version: str
    status: str
    receipt_sha256: str
    artifact_sha256: str
    previous_release_id: str | None = None
    signed_key_id: str | None = None
    signature_status: str | None = None
    artifact_uri: str
    receipt_payload: dict[str, Any]
    created_by: str | None = None
    revoked_reason: str | None = None
    created_at: str
    updated_at: str


class ReleaseReceiptResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    release_id: str
    receipt_sha256: str
    artifact_uri: str
    receipt: dict[str, Any]


class SignatureEnvelopeResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = "1.0.0"
    release_id: str
    key_id: str
    algorithm: str
    receipt_sha256: str
    signature_b64: str
    signed_at: str
    signer_mode: str


class ReleaseVerificationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    release_id: str
    release_status: str
    verification: dict[str, Any]


class PromotionItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    promotion_id: str
    release_id: str
    target_environment: str
    decision: str
    reason: str
    requested_by: str
    approved_by: str
    executed_by: str
    authorization_sha256: str
    payload: dict[str, Any]
    authorized_at: str


class CreateExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    release_id: str = Field(..., min_length=1, max_length=128)
    export_id: str | None = Field(default=None, min_length=1, max_length=128)
    opset_version: int = Field(default=18, ge=11, le=22)
    atol: float = Field(default=1e-4, gt=0.0, le=1.0)
    rtol: float = Field(default=1e-4, gt=0.0, le=1.0)


class ExportItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    export_id: str
    release_id: str
    exported_format: str
    exported_sha256: str
    validation_status: str
    max_abs_error: float | None = None
    artifact_uri: str
    record_payload: dict[str, Any]
    exported_at: str


class CreatePackageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    release_id: str = Field(..., min_length=1, max_length=128)
    environment: Literal["staging", "production"] = "staging"
    export_id: str | None = Field(default=None, min_length=1, max_length=128)
    promotion_id: str | None = Field(default=None, min_length=1, max_length=128)
    package_id: str | None = Field(default=None, min_length=1, max_length=128)


class PackageItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    package_id: str
    release_id: str
    export_id: str
    promotion_id: str
    environment: str
    model_sha256: str
    manifest_sha256: str
    artifact_uri: str
    manifest_payload: dict[str, Any]
    created_at: str


class PackageVerificationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    package_id: str
    verified: bool
    environment: str
    release_id: str
    model_sha256: str
    artifact_uri: str
