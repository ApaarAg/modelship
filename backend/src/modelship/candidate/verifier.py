"""Independent, structured artifact verification for ModelShip candidates."""

import json
from datetime import UTC, datetime
from pathlib import Path

from pydantic import ValidationError

from modelship.candidate.manifest import load_manifest, verify_artifact
from modelship.candidate.models import (
    CandidateRecord,
    GateIntegrityRecord,
    GateReport,
    QualityDecision,
    VerificationCheck,
    VerificationReport,
)
from modelship.contracts import CandidateManifest, ModelMetadata, PreprocessSpec
from modelship.exceptions import ModelShipError
from modelship.hashing import hash_file
from modelship.version import __version__

_ALLOWED_ROOT_FILES = frozenset(
    {
        "manifest.json",
        "candidate.json",
        "verification_report.json",
        "gate_report.json",
        "quality_decision.json",
        "gate_integrity.json",
    }
)


def _persist_verification_report(candidate_dir: Path, report: VerificationReport) -> None:
    if candidate_dir.is_dir():
        (candidate_dir / "verification_report.json").write_text(
            json.dumps(report.model_dump(mode="python"), indent=2, sort_keys=True),
            encoding="utf-8",
        )


def verify_candidate(
    candidate_dir: Path | str,
    *,
    write_report: bool = True,
) -> VerificationReport:
    """Independently verify candidate manifest, artifacts, metadata, and directory hygiene.

    Returns a structured ``VerificationReport`` without executing model code.
    """
    root = Path(candidate_dir)
    checks: list[VerificationCheck] = []
    candidate_id: str | None = None

    def _finalize(error: str | None = None) -> VerificationReport:
        passed = bool(checks) and all(c.status == "PASS" for c in checks) and error is None
        report = VerificationReport(
            candidate_id=candidate_id,
            candidate_dir=str(root),
            passed=passed,
            checks=checks,
            verified_at=datetime.now(tz=UTC).isoformat(),
            software_version=__version__,
            error=error,
        )
        if write_report:
            _persist_verification_report(root, report)
        return report

    if not root.is_dir():
        checks.append(
            VerificationCheck(
                check_id="candidate_dir_exists",
                status="FAIL",
                expected="existing directory",
                actual="missing",
                message=f"Candidate directory not found: {root}",
            )
        )
        return _finalize(error=f"Candidate directory not found: {root}")

    checks.append(
        VerificationCheck(
            check_id="candidate_dir_exists",
            status="PASS",
            expected="existing directory",
            actual=str(root),
            message="Candidate directory exists.",
        )
    )

    manifest_path = root / "manifest.json"
    manifest: CandidateManifest | None = None
    manifest_sha256: str | None = None
    try:
        manifest = load_manifest(manifest_path)
        candidate_id = manifest.candidate_id
        manifest_sha256 = hash_file(manifest_path)
        checks.append(
            VerificationCheck(
                check_id="manifest_valid",
                status="PASS",
                expected="valid CandidateManifest schema",
                actual=manifest_sha256,
                message=f"manifest.json is valid (schema={manifest.schema_version}).",
            )
        )
    except ModelShipError as exc:
        checks.append(
            VerificationCheck(
                check_id="manifest_valid",
                status="FAIL",
                expected="valid CandidateManifest schema",
                actual=None,
                message=str(exc),
            )
        )
        return _finalize(error=str(exc))

    record_path = root / "candidate.json"
    if not record_path.is_file():
        checks.append(
            VerificationCheck(
                check_id="candidate_record_valid",
                status="FAIL",
                expected="candidate.json",
                actual="missing",
                message="Required candidate.json file is missing.",
            )
        )
    else:
        try:
            record = CandidateRecord.model_validate_json(record_path.read_text(encoding="utf-8"))
            mismatches: list[str] = []
            if record.candidate_id != manifest.candidate_id:
                mismatches.append("candidate_id")
            if record.manifest_sha256 != manifest_sha256:
                mismatches.append("manifest_sha256")
            if record.checkpoint_sha256 != manifest.checkpoint.sha256:
                mismatches.append("checkpoint_sha256")
            if record.checkpoint_size_bytes != manifest.checkpoint.size_bytes:
                mismatches.append("checkpoint_size_bytes")
            if record.model_version != manifest.model.model_version:
                mismatches.append("model_version")
            if record.framework != manifest.model.framework:
                mismatches.append("framework")

            if mismatches:
                checks.append(
                    VerificationCheck(
                        check_id="candidate_record_valid",
                        status="FAIL",
                        expected="candidate.json matches manifest.json",
                        actual=", ".join(mismatches),
                        message=f"candidate.json disagrees with manifest.json on: {mismatches}",
                    )
                )
            else:
                checks.append(
                    VerificationCheck(
                        check_id="candidate_record_valid",
                        status="PASS",
                        expected="candidate.json matches manifest.json",
                        actual=record.manifest_sha256,
                        message="candidate.json is valid and consistent with manifest.json.",
                    )
                )
        except (OSError, ValidationError, ValueError) as exc:
            checks.append(
                VerificationCheck(
                    check_id="candidate_record_valid",
                    status="FAIL",
                    expected="valid CandidateRecord schema",
                    actual=None,
                    message=f"Invalid candidate.json: {exc}",
                )
            )

    all_artifacts = [manifest.checkpoint, *manifest.extra_artifacts]
    expected_rel_paths: set[str] = set()
    for artifact in all_artifacts:
        expected_rel_paths.add(artifact.relative_path)
        check_id = f"artifact:{artifact.relative_path}"
        try:
            actual_sha = verify_artifact(artifact, root)
            checks.append(
                VerificationCheck(
                    check_id=check_id,
                    status="PASS",
                    expected=artifact.sha256,
                    actual=actual_sha,
                    message=(
                        f"Verified {artifact.relative_path} "
                        f"(size={artifact.size_bytes} bytes, sha256 match)."
                    ),
                )
            )
        except ModelShipError as exc:
            checks.append(
                VerificationCheck(
                    check_id=check_id,
                    status="FAIL",
                    expected=artifact.sha256,
                    actual=str(exc.details.get("actual")) if exc.details else None,
                    message=str(exc),
                )
            )

    # Check for unexpected/substituted files inside artifacts/ or candidate root
    unexpected_files: list[str] = []
    artifacts_dir = root / "artifacts"
    if artifacts_dir.is_dir():
        for entry in sorted(artifacts_dir.rglob("*")):
            if entry.is_file():
                rel = entry.relative_to(root).as_posix()
                if rel not in expected_rel_paths:
                    unexpected_files.append(rel)
    for entry in sorted(root.iterdir()):
        if entry.is_file() and entry.name not in _ALLOWED_ROOT_FILES:
            unexpected_files.append(entry.name)

    if unexpected_files:
        checks.append(
            VerificationCheck(
                check_id="no_unexpected_files",
                status="FAIL",
                expected="only manifest-declared artifacts and standard report files",
                actual=", ".join(unexpected_files),
                message=f"Unexpected untracked files found: {unexpected_files}",
            )
        )
    else:
        checks.append(
            VerificationCheck(
                check_id="no_unexpected_files",
                status="PASS",
                expected="no untracked files",
                actual="clean",
                message="No unexpected files detected in candidate package.",
            )
        )

    # Verify PreprocessSpec consistency with artifacts/preprocess_spec.json
    pp_file = root / "artifacts" / "preprocess_spec.json"
    if "artifacts/preprocess_spec.json" in expected_rel_paths and pp_file.is_file():
        try:
            loaded_pp = PreprocessSpec.from_json(pp_file.read_bytes())
            if loaded_pp.to_canonical_json() == manifest.preprocess.to_canonical_json():
                checks.append(
                    VerificationCheck(
                        check_id="preprocess_spec_consistency",
                        status="PASS",
                        expected=manifest.preprocess.pipeline_name,
                        actual=loaded_pp.pipeline_name,
                        message="artifacts/preprocess_spec.json matches manifest.preprocess.",
                    )
                )
            else:
                checks.append(
                    VerificationCheck(
                        check_id="preprocess_spec_consistency",
                        status="FAIL",
                        expected=manifest.preprocess.to_canonical_json(),
                        actual=loaded_pp.to_canonical_json(),
                        message="artifacts/preprocess_spec.json diverges from manifest.preprocess.",
                    )
                )
        except ModelShipError as exc:
            checks.append(
                VerificationCheck(
                    check_id="preprocess_spec_consistency",
                    status="FAIL",
                    expected="valid PreprocessSpec JSON",
                    actual=None,
                    message=str(exc),
                )
            )
    else:
        checks.append(
            VerificationCheck(
                check_id="preprocess_spec_consistency",
                status="FAIL",
                expected="artifacts/preprocess_spec.json",
                actual="missing",
                message="artifacts/preprocess_spec.json is missing from candidate package.",
            )
        )

    # Verify ModelMetadata consistency with artifacts/model_metadata.json
    mm_file = root / "artifacts" / "model_metadata.json"
    if "artifacts/model_metadata.json" in expected_rel_paths and mm_file.is_file():
        try:
            loaded_mm = ModelMetadata.from_json(mm_file.read_bytes())
            if loaded_mm.to_canonical_json() == manifest.model.to_canonical_json():
                checks.append(
                    VerificationCheck(
                        check_id="model_metadata_consistency",
                        status="PASS",
                        expected=manifest.model.name,
                        actual=loaded_mm.name,
                        message="artifacts/model_metadata.json matches manifest.model.",
                    )
                )
            else:
                checks.append(
                    VerificationCheck(
                        check_id="model_metadata_consistency",
                        status="FAIL",
                        expected=manifest.model.to_canonical_json(),
                        actual=loaded_mm.to_canonical_json(),
                        message="artifacts/model_metadata.json diverges from manifest.model.",
                    )
                )
        except ModelShipError as exc:
            checks.append(
                VerificationCheck(
                    check_id="model_metadata_consistency",
                    status="FAIL",
                    expected="valid ModelMetadata JSON",
                    actual=None,
                    message=str(exc),
                )
            )
    else:
        checks.append(
            VerificationCheck(
                check_id="model_metadata_consistency",
                status="FAIL",
                expected="artifacts/model_metadata.json",
                actual="missing",
                message="artifacts/model_metadata.json is missing from candidate package.",
            )
        )

    # Verify gate_report.json / quality_decision.json / gate_integrity.json if gate outputs exist
    gate_path = root / "gate_report.json"
    dec_path = root / "quality_decision.json"
    integrity_path = root / "gate_integrity.json"
    if gate_path.exists() or dec_path.exists() or integrity_path.exists():
        if not (gate_path.is_file() and dec_path.is_file() and integrity_path.is_file()):
            missing_gate = [
                p.name for p in (gate_path, dec_path, integrity_path) if not p.is_file()
            ]
            checks.append(
                VerificationCheck(
                    check_id="gate_outputs_integrity",
                    status="FAIL",
                    expected=(
                        "complete gate_report.json, quality_decision.json, gate_integrity.json"
                    ),
                    actual=f"missing={missing_gate}",
                    message=f"Incomplete or tampered gate evidence files (missing {missing_gate}).",
                )
            )
        else:
            try:
                gate_rep = GateReport.model_validate_json(gate_path.read_text(encoding="utf-8"))
                qual_dec = QualityDecision.model_validate_json(dec_path.read_text(encoding="utf-8"))
                gate_int = GateIntegrityRecord.model_validate_json(
                    integrity_path.read_text(encoding="utf-8")
                )
                actual_gate_sha = hash_file(gate_path)
                actual_dec_sha = hash_file(dec_path)
                expected_int_digest = GateIntegrityRecord.compute_digest(
                    schema_version=gate_int.schema_version,
                    candidate_id=gate_int.candidate_id,
                    candidate_manifest_sha256=gate_int.candidate_manifest_sha256,
                    checkpoint_sha256=gate_int.checkpoint_sha256,
                    gate_manifest_sha256=gate_int.gate_manifest_sha256,
                    gate_report_sha256=gate_int.gate_report_sha256,
                    quality_decision_sha256=gate_int.quality_decision_sha256,
                )
                gate_errs: list[str] = []
                if gate_int.integrity_sha256 != expected_int_digest:
                    gate_errs.append("integrity_sha256")
                if gate_int.gate_report_sha256 != actual_gate_sha:
                    gate_errs.append("gate_report_sha256")
                if gate_int.quality_decision_sha256 != actual_dec_sha:
                    gate_errs.append("quality_decision_sha256")
                if gate_int.candidate_id != manifest.candidate_id:
                    gate_errs.append("candidate_id")
                if gate_int.candidate_manifest_sha256 != manifest_sha256:
                    gate_errs.append("candidate_manifest_sha256")
                if gate_int.checkpoint_sha256 != manifest.checkpoint.sha256:
                    gate_errs.append("checkpoint_sha256")
                if gate_int.gate_manifest_sha256 != gate_rep.gate_manifest_sha256:
                    gate_errs.append("gate_manifest_sha256")
                if (
                    gate_rep.candidate_id != manifest.candidate_id
                    or gate_rep.candidate_manifest_sha256 != manifest_sha256
                    or gate_rep.checkpoint_sha256 != manifest.checkpoint.sha256
                ):
                    gate_errs.append("gate_report_binding")
                if (
                    qual_dec.candidate_id != manifest.candidate_id
                    or qual_dec.checkpoint_sha256 != manifest.checkpoint.sha256
                    or qual_dec.gate_manifest_sha256 != gate_rep.gate_manifest_sha256
                    or qual_dec.decision != gate_rep.decision
                    or qual_dec.gate_decision != gate_rep.decision
                ):
                    gate_errs.append("quality_decision_binding")
                if gate_errs:
                    checks.append(
                        VerificationCheck(
                            check_id="gate_outputs_integrity",
                            status="FAIL",
                            expected="tamper-free bound gate outputs",
                            actual=", ".join(gate_errs),
                            message=f"Gate evidence failed integrity checks: {gate_errs}",
                        )
                    )
                else:
                    checks.append(
                        VerificationCheck(
                            check_id="gate_outputs_integrity",
                            status="PASS",
                            expected=gate_int.integrity_sha256,
                            actual=expected_int_digest,
                            message="Gate report and quality decision match integrity binding.",
                        )
                    )
            except (OSError, ValueError) as exc:
                checks.append(
                    VerificationCheck(
                        check_id="gate_outputs_integrity",
                        status="FAIL",
                        expected=(
                            "valid gate_integrity.json, gate_report.json, quality_decision.json"
                        ),
                        actual=None,
                        message=f"Corrupted gate evidence: {exc}",
                    )
                )

    return _finalize()
