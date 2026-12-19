"""Independent verification for ModelShip release receipts and referenced evidence.

Verification states:
    - ``VALID``: All required schema, digest, path-safety, and policy checks passed.
    - ``INVALID``: Tampering, hash/size mismatch, path traversal, invalid signature/attestation,
      malformed schema, or non-PASS gate evidence was detected.
    - ``INCOMPLETE``: Referenced evidence files (or required signature/attestation when not yet
      attached, or optional verification tooling) are missing without evidence of tampering.
"""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from modelship.candidate.manifest import load_manifest
from modelship.candidate.models import GateIntegrityRecord, GateReport, QualityDecision
from modelship.exceptions import ModelShipError
from modelship.hashing import hash_file
from modelship.receipts.lifecycle import _validate_identifier, compute_receipt_sha256
from modelship.receipts.models import (
    ReceiptVerificationResult,
    ReceiptVerificationStatus,
    ReleaseReceipt,
    ReleaseRecord,
    TrustPolicy,
    VerificationDetail,
)
from modelship.receipts.store import releases_root, safe_resolve_under
from modelship.version import __version__


def _aggregate_status(checks: list[VerificationDetail]) -> ReceiptVerificationStatus:
    if any(c.status == "INVALID" for c in checks):
        return "INVALID"
    if any(c.status == "INCOMPLETE" for c in checks):
        return "INCOMPLETE"
    return "VALID"


def verify_release_receipt(
    release_id: str,
    *,
    output_dir: Path | str | None = None,
    candidate_dir: Path | str | None = None,
    keys_dir: Path | str | None = None,
    trust_policy: TrustPolicy | None = None,
    attestation_verifier: Any | None = None,
) -> ReceiptVerificationResult:
    """Independently verify a release receipt, its digest, and all referenced artifacts."""
    safe_id = _validate_identifier(release_id, field_name="release_id")
    rel_dir = releases_root(output_dir) / safe_id
    checks: list[VerificationDetail] = []
    now = datetime.now(tz=UTC).isoformat()

    def _finish(
        *,
        receipt_sha256: str | None = None,
        signature_valid: bool | None = None,
        signature_trusted: bool | None = None,
        attestation_status: ReceiptVerificationStatus | None = None,
        error: str | None = None,
    ) -> ReceiptVerificationResult:
        overall = _aggregate_status(checks)
        if error is not None and overall == "VALID":
            overall = "INVALID"
        return ReceiptVerificationResult(
            release_id=safe_id,
            status=overall,
            receipt_sha256=receipt_sha256,
            signature_valid=signature_valid,
            signature_trusted=signature_trusted,
            attestation_status=attestation_status,
            checks=checks,
            verified_at=now,
            software_version=__version__,
            error=error,
        )

    receipt_path = rel_dir / "receipt.json"
    if not receipt_path.is_file():
        checks.append(
            VerificationDetail(
                check_id="receipt_exists",
                status="INCOMPLETE",
                expected=str(receipt_path),
                actual="missing",
                message=f"Release receipt file missing: {receipt_path}",
            )
        )
        return _finish(error=f"Release receipt not found: {receipt_path}")

    try:
        receipt = ReleaseReceipt.from_json(receipt_path.read_bytes())
        actual_receipt_sha = compute_receipt_sha256(receipt)
        checks.append(
            VerificationDetail(
                check_id="receipt_schema_valid",
                status="VALID",
                expected="valid ReleaseReceipt canonical payload",
                actual=actual_receipt_sha,
                message=f"Receipt schema is valid (version={receipt.schema_version}).",
            )
        )
    except (OSError, ModelShipError) as exc:
        checks.append(
            VerificationDetail(
                check_id="receipt_schema_valid",
                status="INVALID",
                expected="valid ReleaseReceipt canonical payload",
                actual=None,
                message=f"Invalid release receipt: {exc}",
            )
        )
        return _finish(error=str(exc))

    # Verify receipt.sha256 file
    sha_file = rel_dir / "receipt.sha256"
    if not sha_file.is_file():
        checks.append(
            VerificationDetail(
                check_id="receipt_digest_file",
                status="INCOMPLETE",
                expected=actual_receipt_sha,
                actual="missing",
                message="receipt.sha256 file is missing.",
            )
        )
    else:
        recorded_sha = sha_file.read_text(encoding="utf-8").strip().lower()
        if recorded_sha != actual_receipt_sha:
            checks.append(
                VerificationDetail(
                    check_id="receipt_digest_file",
                    status="INVALID",
                    expected=recorded_sha,
                    actual=actual_receipt_sha,
                    message="Receipt canonical payload digest does not match receipt.sha256.",
                )
            )
        else:
            checks.append(
                VerificationDetail(
                    check_id="receipt_digest_file",
                    status="VALID",
                    expected=recorded_sha,
                    actual=actual_receipt_sha,
                    message="Receipt digest matches receipt.sha256.",
                )
            )

    # Verify release.json consistency
    release_path = rel_dir / "release.json"
    record: ReleaseRecord | None = None
    if not release_path.is_file():
        checks.append(
            VerificationDetail(
                check_id="release_record_consistent",
                status="INCOMPLETE",
                expected=str(release_path),
                actual="missing",
                message="release.json is missing.",
            )
        )
    else:
        try:
            record = ReleaseRecord.model_validate_json(release_path.read_text("utf-8"))
            mismatches: list[str] = []
            if record.release_id != receipt.release_id:
                mismatches.append("release_id")
            if record.release_version != receipt.release_version:
                mismatches.append("release_version")
            if record.candidate_id != receipt.candidate_id:
                mismatches.append("candidate_id")
            if record.candidate_manifest_sha256 != receipt.candidate_manifest_sha256:
                mismatches.append("candidate_manifest_sha256")
            if record.artifact_sha256 != receipt.artifact_sha256:
                mismatches.append("artifact_sha256")
            if record.artifact_size_bytes != receipt.artifact_size_bytes:
                mismatches.append("artifact_size_bytes")
            if record.gate_report_sha256 != receipt.gate_report_sha256:
                mismatches.append("gate_report_sha256")
            if record.gate_decision != receipt.gate_decision:
                mismatches.append("gate_decision")
            if record.preprocess_spec_sha256 != receipt.preprocess_spec_sha256:
                mismatches.append("preprocess_spec_sha256")
            if record.run_id != receipt.run_id:
                mismatches.append("run_id")
            if record.created_at != receipt.created_at:
                mismatches.append("created_at")
            if record.model_metadata.model_dump(mode="python") != receipt.model_metadata.model_dump(
                mode="python"
            ):
                mismatches.append("model_metadata")
            if record.receipt_sha256 != actual_receipt_sha:
                mismatches.append("receipt_sha256")
            try:
                created_dt = datetime.fromisoformat(record.created_at)
                updated_dt = datetime.fromisoformat(record.updated_at)
                if updated_dt < created_dt:
                    mismatches.append("updated_at<created_at")
            except ValueError:
                mismatches.append("timestamps")

            if mismatches:
                checks.append(
                    VerificationDetail(
                        check_id="release_record_consistent",
                        status="INVALID",
                        expected="release.json matches receipt.json",
                        actual=", ".join(mismatches),
                        message=f"release.json disagrees with receipt on: {mismatches}",
                    )
                )
            else:
                checks.append(
                    VerificationDetail(
                        check_id="release_record_consistent",
                        status="VALID",
                        expected="consistent",
                        actual="consistent",
                        message="release.json is consistent with receipt.json.",
                    )
                )
        except (OSError, ValueError) as exc:
            checks.append(
                VerificationDetail(
                    check_id="release_record_consistent",
                    status="INVALID",
                    expected="valid ReleaseRecord JSON",
                    actual=None,
                    message=f"Corrupted release.json: {exc}",
                )
            )

    # Verify referenced candidate artifacts
    resolved_cand_dir: Path | None = None
    if candidate_dir is not None:
        resolved_cand_dir = Path(candidate_dir).resolve()
    elif record is not None:
        resolved_cand_dir = Path(record.candidate_dir).resolve()

    if resolved_cand_dir is None or not resolved_cand_dir.is_dir():
        checks.append(
            VerificationDetail(
                check_id="candidate_dir_available",
                status="INCOMPLETE",
                expected="existing candidate directory",
                actual=str(resolved_cand_dir) if resolved_cand_dir else "unspecified",
                message="Referenced candidate directory is missing or unavailable.",
            )
        )
    else:
        _verify_candidate_evidence(resolved_cand_dir, receipt, record, checks)

    # Signature & trust verification (delegated to signing module if present/configured)
    signature_valid: bool | None = None
    signature_trusted: bool | None = None
    sig_path = rel_dir / "signature.json"
    if sig_path.is_file() or (trust_policy is not None and trust_policy.require_signature):
        from modelship.receipts.signing import check_receipt_signature_for_verification

        sig_detail, signature_valid, signature_trusted = check_receipt_signature_for_verification(
            sig_path=sig_path,
            receipt_sha256=actual_receipt_sha,
            trust_policy=trust_policy,
            keys_dir=keys_dir,
        )
        checks.append(sig_detail)

    # External attestation verification (delegated if evidence/verifier/policy configured)
    attestation_status: ReceiptVerificationStatus | None = None
    att_path = rel_dir / "attestation.json"
    if (
        attestation_verifier is not None
        or att_path.is_file()
        or (trust_policy is not None and trust_policy.require_attestation)
    ):
        from modelship.receipts.attestations import check_attestation_for_verification

        att_detail, attestation_status = check_attestation_for_verification(
            receipt_path=receipt_path,
            receipt_sha256=actual_receipt_sha,
            artifact_sha256=receipt.artifact_sha256,
            att_path=att_path,
            trust_policy=trust_policy,
            provider=attestation_verifier,
        )
        checks.append(att_detail)

    return _finish(
        receipt_sha256=actual_receipt_sha,
        signature_valid=signature_valid,
        signature_trusted=signature_trusted,
        attestation_status=attestation_status,
    )


def _verify_candidate_evidence(
    cand_root: Path,
    receipt: ReleaseReceipt,
    record: ReleaseRecord | None,
    checks: list[VerificationDetail],
) -> None:
    """Verify candidate manifest, checkpoint artifact, preprocess spec, and gate report."""
    # 1. Candidate manifest
    try:
        manifest_path = safe_resolve_under(cand_root, "manifest.json")
    except ModelShipError as exc:
        checks.append(
            VerificationDetail(
                check_id="candidate_manifest",
                status="INVALID",
                expected="safe manifest.json path",
                actual=None,
                message=str(exc),
            )
        )
        return

    if not manifest_path.is_file():
        checks.append(
            VerificationDetail(
                check_id="candidate_manifest",
                status="INCOMPLETE",
                expected=receipt.candidate_manifest_sha256,
                actual="missing",
                message=f"Candidate manifest.json missing: {manifest_path}",
            )
        )
        return

    try:
        manifest = load_manifest(manifest_path)
        actual_manifest_sha = hash_file(manifest_path)
        if actual_manifest_sha != receipt.candidate_manifest_sha256:
            checks.append(
                VerificationDetail(
                    check_id="candidate_manifest",
                    status="INVALID",
                    expected=receipt.candidate_manifest_sha256,
                    actual=actual_manifest_sha,
                    message="Candidate manifest SHA-256 mismatch against receipt.",
                )
            )
        else:
            checks.append(
                VerificationDetail(
                    check_id="candidate_manifest",
                    status="VALID",
                    expected=receipt.candidate_manifest_sha256,
                    actual=actual_manifest_sha,
                    message="Candidate manifest matches receipt digest.",
                )
            )
    except ModelShipError as exc:
        checks.append(
            VerificationDetail(
                check_id="candidate_manifest",
                status="INVALID",
                expected=receipt.candidate_manifest_sha256,
                actual=None,
                message=str(exc),
            )
        )
        return

    # 2. Checkpoint artifact
    rel_ckpt = manifest.checkpoint.relative_path
    if record is not None and record.artifact_relative_path != rel_ckpt:
        checks.append(
            VerificationDetail(
                check_id="artifact_path_consistent",
                status="INVALID",
                expected=rel_ckpt,
                actual=record.artifact_relative_path,
                message="Release record artifact_relative_path disagrees with manifest.checkpoint.",
            )
        )

    try:
        ckpt_path = safe_resolve_under(cand_root, rel_ckpt)
    except ModelShipError as exc:
        checks.append(
            VerificationDetail(
                check_id="artifact_digest",
                status="INVALID",
                expected=receipt.artifact_sha256,
                actual=None,
                message=str(exc),
            )
        )
        ckpt_path = None

    if ckpt_path is not None:
        if not ckpt_path.is_file():
            checks.append(
                VerificationDetail(
                    check_id="artifact_digest",
                    status="INCOMPLETE",
                    expected=receipt.artifact_sha256,
                    actual="missing",
                    message=f"Model artifact missing: {ckpt_path}",
                )
            )
        else:
            actual_ckpt_sha = hash_file(ckpt_path)
            actual_ckpt_size = ckpt_path.stat().st_size
            if (
                actual_ckpt_sha != receipt.artifact_sha256
                or actual_ckpt_size != receipt.artifact_size_bytes
            ):
                checks.append(
                    VerificationDetail(
                        check_id="artifact_digest",
                        status="INVALID",
                        expected=f"{receipt.artifact_sha256} ({receipt.artifact_size_bytes} bytes)",
                        actual=f"{actual_ckpt_sha} ({actual_ckpt_size} bytes)",
                        message="Model artifact SHA-256 or byte size mismatch against receipt.",
                    )
                )
            else:
                checks.append(
                    VerificationDetail(
                        check_id="artifact_digest",
                        status="VALID",
                        expected=receipt.artifact_sha256,
                        actual=actual_ckpt_sha,
                        message="Model artifact SHA-256 and size match receipt.",
                    )
                )

    # 3. Preprocess spec
    try:
        pp_path = safe_resolve_under(cand_root, "artifacts/preprocess_spec.json")
        if not pp_path.is_file():
            checks.append(
                VerificationDetail(
                    check_id="preprocess_spec_digest",
                    status="INCOMPLETE",
                    expected=receipt.preprocess_spec_sha256,
                    actual="missing",
                    message="artifacts/preprocess_spec.json is missing.",
                )
            )
        else:
            actual_pp_sha = hash_file(pp_path)
            if actual_pp_sha != receipt.preprocess_spec_sha256:
                checks.append(
                    VerificationDetail(
                        check_id="preprocess_spec_digest",
                        status="INVALID",
                        expected=receipt.preprocess_spec_sha256,
                        actual=actual_pp_sha,
                        message="Preprocess specification SHA-256 mismatch against receipt.",
                    )
                )
            else:
                checks.append(
                    VerificationDetail(
                        check_id="preprocess_spec_digest",
                        status="VALID",
                        expected=receipt.preprocess_spec_sha256,
                        actual=actual_pp_sha,
                        message="Preprocess specification SHA-256 matches receipt.",
                    )
                )
    except ModelShipError as exc:
        checks.append(
            VerificationDetail(
                check_id="preprocess_spec_digest",
                status="INVALID",
                expected=receipt.preprocess_spec_sha256,
                actual=None,
                message=str(exc),
            )
        )

    # 4. Quality gate report evidence
    try:
        gate_path = safe_resolve_under(cand_root, "gate_report.json")
        if not gate_path.is_file():
            checks.append(
                VerificationDetail(
                    check_id="gate_report_evidence",
                    status="INCOMPLETE",
                    expected=receipt.gate_report_sha256,
                    actual="missing",
                    message="gate_report.json is missing.",
                )
            )
        else:
            actual_gate_sha = hash_file(gate_path)
            gate_report = GateReport.model_validate_json(gate_path.read_text("utf-8"))
            if actual_gate_sha != receipt.gate_report_sha256:
                checks.append(
                    VerificationDetail(
                        check_id="gate_report_evidence",
                        status="INVALID",
                        expected=receipt.gate_report_sha256,
                        actual=actual_gate_sha,
                        message="gate_report.json SHA-256 mismatch against receipt.",
                    )
                )
            elif (
                gate_report.decision != "PASS"
                or gate_report.candidate_id != receipt.candidate_id
                or gate_report.candidate_manifest_sha256 != receipt.candidate_manifest_sha256
                or gate_report.checkpoint_sha256 != receipt.artifact_sha256
                or gate_report.gate_manifest_sha256 != receipt.gate_manifest_sha256
            ):
                checks.append(
                    VerificationDetail(
                        check_id="gate_report_evidence",
                        status="INVALID",
                        expected=f"PASS for {receipt.candidate_id}",
                        actual=f"{gate_report.decision} ({gate_report.candidate_id})",
                        message="gate_report.json decision or bindings disagree with receipt.",
                    )
                )
            else:
                dec_path = safe_resolve_under(cand_root, "quality_decision.json")
                int_path = safe_resolve_under(cand_root, "gate_integrity.json")
                if not dec_path.is_file() or not int_path.is_file():
                    checks.append(
                        VerificationDetail(
                            check_id="gate_report_evidence",
                            status="INVALID",
                            expected="quality_decision.json and gate_integrity.json",
                            actual="missing",
                            message="quality_decision.json or gate_integrity.json is missing.",
                        )
                    )
                else:
                    qual_dec = QualityDecision.model_validate_json(dec_path.read_text("utf-8"))
                    gate_int = GateIntegrityRecord.model_validate_json(int_path.read_text("utf-8"))
                    exp_int = GateIntegrityRecord.compute_digest(
                        schema_version=gate_int.schema_version,
                        candidate_id=gate_int.candidate_id,
                        candidate_manifest_sha256=gate_int.candidate_manifest_sha256,
                        checkpoint_sha256=gate_int.checkpoint_sha256,
                        gate_manifest_sha256=gate_int.gate_manifest_sha256,
                        gate_report_sha256=gate_int.gate_report_sha256,
                        quality_decision_sha256=gate_int.quality_decision_sha256,
                    )
                    if (
                        gate_int.integrity_sha256 != exp_int
                        or gate_int.gate_report_sha256 != actual_gate_sha
                        or gate_int.quality_decision_sha256 != hash_file(dec_path)
                        or gate_int.candidate_manifest_sha256 != receipt.candidate_manifest_sha256
                        or gate_int.gate_manifest_sha256 != receipt.gate_manifest_sha256
                        or qual_dec.decision != "PASS"
                        or qual_dec.gate_decision != "PASS"
                        or qual_dec.checkpoint_sha256 != receipt.artifact_sha256
                        or qual_dec.gate_manifest_sha256 != receipt.gate_manifest_sha256
                    ):
                        checks.append(
                            VerificationDetail(
                                check_id="gate_report_evidence",
                                status="INVALID",
                                expected=gate_int.integrity_sha256,
                                actual=exp_int,
                                message=(
                                    "quality_decision.json or gate_integrity.json failed integrity."
                                ),
                            )
                        )
                    else:
                        checks.append(
                            VerificationDetail(
                                check_id="gate_report_evidence",
                                status="VALID",
                                expected=receipt.gate_report_sha256,
                                actual=actual_gate_sha,
                                message=(
                                    "gate_report, quality_decision, and integrity match receipt."
                                ),
                            )
                        )
    except (OSError, ValueError, ModelShipError) as exc:
        checks.append(
            VerificationDetail(
                check_id="gate_report_evidence",
                status="INVALID",
                expected=receipt.gate_report_sha256,
                actual=None,
                message=f"Invalid gate_report.json: {exc}",
            )
        )
