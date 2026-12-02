"""Release creation, immutable receipt generation, and loading."""

import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from modelship.candidate.manifest import load_manifest
from modelship.candidate.models import GateReport, QualityDecision
from modelship.candidate.verifier import verify_candidate
from modelship.exceptions import ModelShipError, ReleaseError
from modelship.hashing import hash_file
from modelship.receipts.models import ReleaseReceipt, ReleaseRecord
from modelship.receipts.store import atomic_write_text, exclusive_file_lock, releases_root
from modelship.version import __version__

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_SCALE_FACTOR = 10_000


def _validate_identifier(value: str, *, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned or not _SAFE_ID_RE.match(cleaned) or cleaned in (".", ".."):
        raise ReleaseError(
            f"Invalid {field_name} {value!r}; use only letters, digits, '.', '_', '-'.",
            details={field_name: value},
        )
    return cleaned


def _scale_ratio_bps(value: Any, *, field_name: str) -> int:
    """Convert a [0.0, 1.0] float ratio to integer basis points (x10000)."""
    try:
        numeric = float(value)
    except (TypeError, ValueError) as exc:
        raise ReleaseError(f"Non-numeric metric {field_name}: {value!r}") from exc
    return round(numeric * _SCALE_FACTOR)


def _extract_scaled_metrics(gate_report: GateReport) -> dict[str, int]:
    scaled: dict[str, int] = {}
    for metric_key, bps_key in (
        ("accuracy", "accuracy_bps"),
        ("macro_f1", "macro_f1_bps"),
        ("weighted_f1", "weighted_f1_bps"),
        ("macro_recall", "macro_recall_bps"),
        ("macro_precision", "macro_precision_bps"),
    ):
        if gate_report.metrics.get(metric_key) is not None:
            scaled[bps_key] = _scale_ratio_bps(
                gate_report.metrics[metric_key],
                field_name=metric_key,
            )
    if gate_report.metrics.get("latency_ms") is not None:
        scaled["latency_us"] = round(float(gate_report.metrics["latency_ms"]) * 1000)
    return scaled


def _extract_scaled_requirements(
    gate_report: GateReport,
    artifact_size_bytes: int,
) -> dict[str, int]:
    reqs: dict[str, int] = {"artifact_size_bytes": artifact_size_bytes}
    for key in ("min_accuracy", "min_macro_f1", "min_weighted_f1", "min_recall"):
        val = gate_report.thresholds.get(key)
        if val is not None:
            reqs[f"{key}_bps"] = _scale_ratio_bps(val, field_name=key)
    if gate_report.thresholds.get("max_model_size_mb") is not None:
        reqs["max_model_size_bytes"] = round(
            float(gate_report.thresholds["max_model_size_mb"]) * 1024 * 1024
        )
    if gate_report.thresholds.get("max_latency_ms") is not None:
        reqs["max_latency_us"] = round(float(gate_report.thresholds["max_latency_ms"]) * 1000)
    return reqs


def compute_receipt_sha256(receipt: ReleaseReceipt) -> str:
    """Compute SHA-256 over the canonical UTF-8 JSON representation of ``receipt``."""
    return hashlib.sha256(receipt.to_canonical_bytes()).hexdigest()


def _persist_release_record(release_dir: Path, record: ReleaseRecord) -> None:
    atomic_write_text(
        release_dir / "release.json",
        json.dumps(record.model_dump(mode="python"), indent=2, sort_keys=True),
    )


def create_release(
    candidate_dir: Path | str,
    *,
    release_version: str | None = None,
    release_id: str | None = None,
    output_dir: Path | str | None = None,
    previous_release_id: str | None = None,
    created_at: str | None = None,
) -> ReleaseRecord:
    """Create an immutable release and canonical release receipt from a passing candidate.

    Never duplicates large checkpoint files and never activates automatically.
    """
    cand_root = Path(candidate_dir).resolve()
    verification = verify_candidate(cand_root, write_report=False)
    if not verification.passed:
        failed = [c.message for c in verification.checks if c.status == "FAIL"]
        raise ReleaseError(
            f"Candidate verification failed; cannot create release: {'; '.join(failed[:3])}",
            details={"candidate_dir": str(cand_root), "failed_checks": failed},
        )

    manifest_path = cand_root / "manifest.json"
    gate_report_path = cand_root / "gate_report.json"
    decision_path = cand_root / "quality_decision.json"
    cand_record_path = cand_root / "candidate.json"
    preprocess_path = cand_root / "artifacts" / "preprocess_spec.json"

    for required in (gate_report_path, decision_path, cand_record_path, preprocess_path):
        if not required.is_file():
            raise ReleaseError(
                f"Required candidate evidence missing ({required.name}); "
                "run 'mship candidate evaluate' before releasing.",
                details={"missing_file": str(required)},
            )

    try:
        manifest = load_manifest(manifest_path)
        gate_report = GateReport.model_validate_json(gate_report_path.read_text("utf-8"))
        decision = QualityDecision.model_validate_json(decision_path.read_text("utf-8"))
        cand_record = json.loads(cand_record_path.read_text("utf-8"))
    except (OSError, ValueError, ModelShipError) as exc:
        raise ReleaseError(
            f"Failed to read candidate release evidence: {exc}",
            details={"candidate_dir": str(cand_root)},
        ) from exc

    if (
        decision.decision != "PASS"
        or gate_report.decision != "PASS"
        or not decision.verification_passed
    ):
        raise ReleaseError(
            f"Candidate '{manifest.candidate_id}' is not eligible for release "
            f"(decision={decision.decision}, gate={gate_report.decision}).",
            details={
                "candidate_id": manifest.candidate_id,
                "decision": decision.decision,
                "gate_decision": gate_report.decision,
                "reasons": decision.reasons,
            },
        )

    manifest_sha256 = hash_file(manifest_path)
    gate_report_sha256 = hash_file(gate_report_path)
    preprocess_sha256 = hash_file(preprocess_path)

    if gate_report.checkpoint_sha256 != manifest.checkpoint.sha256:
        raise ReleaseError(
            "Gate report checkpoint digest does not match candidate manifest checkpoint.",
            details={
                "gate_checkpoint": gate_report.checkpoint_sha256,
                "manifest_checkpoint": manifest.checkpoint.sha256,
            },
        )
    if gate_report.candidate_manifest_sha256 != manifest_sha256:
        raise ReleaseError(
            "Gate report manifest digest does not match current manifest.json.",
            details={
                "gate_manifest": gate_report.candidate_manifest_sha256,
                "actual_manifest": manifest_sha256,
            },
        )

    resolved_version = _validate_identifier(
        release_version or manifest.model.model_version,
        field_name="release_version",
    )
    resolved_id = _validate_identifier(
        release_id
        or f"rel-{manifest.model.name}-v{resolved_version}-{manifest.checkpoint.sha256[:8]}",
        field_name="release_id",
    )

    root = releases_root(output_dir)
    release_dir = root / resolved_id
    lock_path = root / ".releases.lock"
    timestamp = created_at or datetime.now(tz=UTC).isoformat()

    with exclusive_file_lock(lock_path):
        if release_dir.exists():
            raise ReleaseError(
                f"Release '{resolved_id}' already exists at {release_dir}.",
                details={"release_id": resolved_id},
            )

        # Reject version collisions for the same model name
        if root.is_dir():
            for existing_json in root.glob("*/release.json"):
                existing = ReleaseRecord.model_validate_json(existing_json.read_text("utf-8"))
                if (
                    existing.model_metadata.name == manifest.model.name
                    and existing.release_version == resolved_version
                ):
                    raise ReleaseError(
                        f"Release version '{resolved_version}' already exists for model "
                        f"'{manifest.model.name}' (release_id={existing.release_id}).",
                        details={
                            "model": manifest.model.name,
                            "release_version": resolved_version,
                            "existing_release_id": existing.release_id,
                        },
                    )

        receipt = ReleaseReceipt(
            release_id=resolved_id,
            release_version=resolved_version,
            candidate_id=manifest.candidate_id,
            candidate_manifest_sha256=manifest_sha256,
            artifact_sha256=manifest.checkpoint.sha256,
            artifact_size_bytes=manifest.checkpoint.size_bytes,
            preprocess_spec_sha256=preprocess_sha256,
            gate_report_sha256=gate_report_sha256,
            gate_manifest_sha256=gate_report.gate_manifest_sha256,
            gate_split="gate",
            gate_sample_count=gate_report.sample_count,
            gate_decision="PASS",
            metrics_scaled=_extract_scaled_metrics(gate_report),
            applied_requirements=_extract_scaled_requirements(
                gate_report,
                manifest.checkpoint.size_bytes,
            ),
            checks_summary=[
                {"check_id": c.check_id, "status": c.status} for c in gate_report.checks
            ],
            model_metadata=manifest.model,
            run_id=cand_record.get("run_id"),
            created_at=timestamp,
            software_version=__version__,
            release_created=True,
        )
        receipt_sha256 = compute_receipt_sha256(receipt)

        record = ReleaseRecord(
            release_id=resolved_id,
            release_version=resolved_version,
            candidate_id=manifest.candidate_id,
            candidate_dir=str(cand_root),
            candidate_manifest_sha256=manifest_sha256,
            artifact_relative_path=manifest.checkpoint.relative_path,
            artifact_sha256=manifest.checkpoint.sha256,
            artifact_size_bytes=manifest.checkpoint.size_bytes,
            preprocess_spec_sha256=preprocess_sha256,
            gate_report_sha256=gate_report_sha256,
            gate_decision="PASS",
            run_id=cand_record.get("run_id"),
            model_metadata=manifest.model,
            status="CREATED",
            previous_release_id=previous_release_id,
            receipt_sha256=receipt_sha256,
            created_at=timestamp,
            updated_at=timestamp,
        )

        release_dir.mkdir(parents=True, exist_ok=False)
        atomic_write_text(release_dir / "receipt.json", receipt.to_canonical_json())
        atomic_write_text(release_dir / "receipt.sha256", f"{receipt_sha256}\n")
        _persist_release_record(release_dir, record)

    return record


def load_release(release_id: str, *, output_dir: Path | str | None = None) -> ReleaseRecord:
    """Load a ``ReleaseRecord`` by ``release_id``."""
    safe_id = _validate_identifier(release_id, field_name="release_id")
    release_path = releases_root(output_dir) / safe_id / "release.json"
    if not release_path.is_file():
        raise ReleaseError(
            f"Release not found: {safe_id}",
            details={"release_id": safe_id, "path": str(release_path)},
        )
    try:
        return ReleaseRecord.model_validate_json(release_path.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        raise ReleaseError(
            f"Corrupted release record for '{safe_id}': {exc}",
            details={"release_id": safe_id},
        ) from exc


def load_release_receipt(
    release_id: str,
    *,
    output_dir: Path | str | None = None,
) -> ReleaseReceipt:
    """Load and validate the immutable ``ReleaseReceipt`` for ``release_id``."""
    safe_id = _validate_identifier(release_id, field_name="release_id")
    receipt_path = releases_root(output_dir) / safe_id / "receipt.json"
    if not receipt_path.is_file():
        raise ReleaseError(
            f"Release receipt not found: {receipt_path}",
            details={"release_id": safe_id},
        )
    return ReleaseReceipt.from_json(receipt_path.read_bytes())


def list_releases(*, output_dir: Path | str | None = None) -> list[ReleaseRecord]:
    """List all release records sorted by creation timestamp."""
    root = releases_root(output_dir)
    if not root.is_dir():
        return []
    records: list[ReleaseRecord] = []
    for rel_file in sorted(root.glob("*/release.json")):
        records.append(ReleaseRecord.model_validate_json(rel_file.read_text("utf-8")))
    records.sort(key=lambda r: (r.created_at, r.release_id))
    return records


def verify_release(
    release_id: str,
    *,
    output_dir: Path | str | None = None,
    candidate_dir: Path | str | None = None,
    keys_dir: Path | str | None = None,
    trust_policy: Any | None = None,
    attestation_verifier: Any | None = None,
) -> tuple[ReleaseRecord, Any]:
    """Verify a release receipt and transition ``CREATED -> VERIFIED`` when ``VALID``."""
    from modelship.receipts.verification import verify_release_receipt

    safe_id = _validate_identifier(release_id, field_name="release_id")
    root = releases_root(output_dir)
    with exclusive_file_lock(root / ".releases.lock"):
        record = load_release(safe_id, output_dir=output_dir)
        if record.status == "REVOKED":
            raise ReleaseError(
                f"Cannot verify revoked release '{safe_id}' (reason={record.revoked_reason}).",
                details={"release_id": safe_id, "status": record.status},
            )

        result = verify_release_receipt(
            safe_id,
            output_dir=output_dir,
            candidate_dir=candidate_dir,
            keys_dir=keys_dir,
            trust_policy=trust_policy,
            attestation_verifier=attestation_verifier,
        )
        if result.status == "VALID" and record.status == "CREATED":
            record = record.model_copy(
                update={
                    "status": "VERIFIED",
                    "updated_at": datetime.now(tz=UTC).isoformat(),
                }
            )
            _persist_release_record(root / safe_id, record)
        return record, result


def revoke_release(
    release_id: str,
    *,
    reason: str,
    output_dir: Path | str | None = None,
) -> ReleaseRecord:
    """Revoke a release without mutating its historical immutable receipt."""
    safe_id = _validate_identifier(release_id, field_name="release_id")
    cleaned_reason = reason.strip()
    if not cleaned_reason:
        raise ReleaseError("Revocation reason cannot be empty.")

    root = releases_root(output_dir)
    with exclusive_file_lock(root / ".releases.lock"):
        record = load_release(safe_id, output_dir=output_dir)
        if record.status == "REVOKED":
            raise ReleaseError(f"Release '{safe_id}' is already REVOKED.")

        now = datetime.now(tz=UTC).isoformat()
        updated = record.model_copy(
            update={
                "status": "REVOKED",
                "revoked_reason": cleaned_reason,
                "revoked_at": now,
                "updated_at": now,
            }
        )
        _persist_release_record(root / safe_id, updated)

        # Clear active environment pointers referencing this revoked release
        envs_dir = root / "environments"
        if envs_dir.is_dir():
            for env_file in sorted(envs_dir.glob("*.json")):
                env_data = json.loads(env_file.read_text(encoding="utf-8"))
                if env_data.get("active_release_id") == safe_id:
                    env_data["active_release_id"] = None
                    env_data["revoked_release_id"] = safe_id
                    env_data["updated_at"] = now
                    atomic_write_text(
                        env_file,
                        json.dumps(env_data, indent=2, sort_keys=True),
                    )
        return updated


def get_active_release(
    environment: str = "staging",
    *,
    output_dir: Path | str | None = None,
) -> dict[str, Any] | None:
    """Return the active release pointer metadata for ``environment``, or ``None``."""
    safe_env = _validate_identifier(environment, field_name="environment")
    env_file = releases_root(output_dir) / "environments" / f"{safe_env}.json"
    if not env_file.is_file():
        return None
    data = json.loads(env_file.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else None
