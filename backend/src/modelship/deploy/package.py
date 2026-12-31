"""Self-contained deployment package creation and independent PyTorch-free verification."""

import base64
import hashlib
import json
import shutil
from datetime import UTC, datetime
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from modelship.candidate.models import CandidateRecord
from modelship.config import load_config
from modelship.contracts.models import PreprocessSpec
from modelship.deploy.models import DeploymentManifest, ExportRecord, ServingPackageConfig
from modelship.exceptions import DeploymentPackageError, ModelShipError
from modelship.hashing import hash_file
from modelship.receipts.lifecycle import _validate_identifier, compute_receipt_sha256, load_release
from modelship.receipts.models import (
    PromotionAuthorization,
    ReleaseReceipt,
    SignatureEnvelope,
    TrustPolicy,
)
from modelship.receipts.signing import (
    default_keys_dir,
    evaluate_key_trust_and_lifecycle,
    load_trust_policy,
)
from modelship.receipts.store import (
    atomic_write_bytes,
    atomic_write_text,
    exclusive_file_lock,
    releases_root,
    safe_resolve_under,
)
from modelship.receipts.verification import verify_release_receipt
from modelship.version import __version__

_ALLOWED_PACKAGE_FILES = frozenset(
    {
        "manifest.json",
        "manifest.sha256",
        "model.onnx",
        "preprocess.json",
        "release_receipt.json",
        "promotion_receipt.json",
        "export_receipt.json",
        "signature.json",
    }
)


def deployment_packages_root(output_dir: Path | str | None = None) -> Path:
    """Resolve the default directory storing built deployment packages."""
    if output_dir is not None:
        return Path(output_dir)
    return load_config().artifacts_dir / "deployments"


def _resolve_approved_promotion(
    *,
    rel_root: Path,
    release_id: str,
    receipt_sha256: str,
    environment: str,
    promotion_id: str | None,
) -> tuple[PromotionAuthorization, Path]:
    promos_dir = rel_root / "promotions"
    if not promos_dir.is_dir():
        raise DeploymentPackageError(
            f"No promotions directory found at {promos_dir}; run 'mship release promote' first.",
            details={"release_id": release_id, "environment": environment},
        )

    candidates: list[tuple[PromotionAuthorization, Path]] = []
    files = (
        [
            safe_resolve_under(
                promos_dir, f"{_validate_identifier(promotion_id, field_name='promotion_id')}.json"
            )
        ]
        if promotion_id is not None
        else sorted(promos_dir.glob("*.json"))
    )

    for p_file in files:
        if not p_file.is_file():
            raise DeploymentPackageError(
                f"Promotion receipt not found: {p_file}",
                details={"promotion_id": promotion_id},
            )
        promo = PromotionAuthorization.model_validate_json(p_file.read_text(encoding="utf-8"))
        sha_sidecar = p_file.with_suffix(".sha256")
        if sha_sidecar.is_file():
            expected_sha = sha_sidecar.read_text(encoding="utf-8").strip().lower()
            actual_sha = hashlib.sha256(p_file.read_bytes()).hexdigest()
            if actual_sha != expected_sha:
                raise DeploymentPackageError(
                    f"Promotion receipt digest mismatch for '{promo.promotion_id}'.",
                    details={"promotion_id": promo.promotion_id},
                )

        if (
            promo.release_id == release_id
            and promo.target_environment == environment
            and promo.decision == "APPROVED"
            and promo.release_receipt_sha256 == receipt_sha256
        ):
            candidates.append((promo, p_file))

    if not candidates:
        raise DeploymentPackageError(
            f"No approved PromotionAuthorization found for release '{release_id}' "
            f"in environment '{environment}'.",
            details={"release_id": release_id, "environment": environment},
        )
    candidates.sort(key=lambda item: (item[0].authorized_at, item[0].promotion_id))
    return candidates[-1]


def _resolve_valid_export(
    *,
    exports_root_dir: Path,
    release_id: str,
    receipt_sha256: str,
    export_id: str | None,
) -> tuple[ExportRecord, Path]:
    if not exports_root_dir.is_dir():
        raise DeploymentPackageError(
            f"No exports directory found at {exports_root_dir}; run 'mship export create' first.",
            details={"release_id": release_id},
        )

    if export_id is not None:
        safe_exp_id = _validate_identifier(export_id, field_name="export_id")
        exp_dir = safe_resolve_under(exports_root_dir, safe_exp_id)
        rec_file = safe_resolve_under(exp_dir, "export_record.json")
        if not rec_file.is_file():
            raise DeploymentPackageError(f"Export record not found: {rec_file}")
        exp = ExportRecord.model_validate_json(rec_file.read_text(encoding="utf-8"))
        matches = [(exp, exp_dir, rec_file)]
    else:
        matches = []
        for rec_file in sorted(exports_root_dir.glob("*/export_record.json")):
            exp = ExportRecord.model_validate_json(rec_file.read_text(encoding="utf-8"))
            if (
                exp.release_id == release_id
                and exp.release_receipt_sha256 == receipt_sha256
                and exp.validation.status == "VALID"
            ):
                matches.append((exp, rec_file.parent, rec_file))

    if not matches:
        raise DeploymentPackageError(
            f"No validated ONNX export found for release '{release_id}'.",
            details={"release_id": release_id},
        )
    matches.sort(key=lambda item: (item[0].exported_at, item[0].export_id))
    exp, exp_dir, rec_file = matches[-1]
    if (
        exp.release_id != release_id
        or exp.release_receipt_sha256 != receipt_sha256
        or exp.validation.status != "VALID"
    ):
        raise DeploymentPackageError(
            f"Export '{exp.export_id}' does not match release '{release_id}' or is INVALID.",
            details={"export_id": exp.export_id, "release_id": release_id},
        )
    return exp, rec_file


def create_deployment_package(
    release_id: str,
    *,
    environment: str = "staging",
    export_id: str | None = None,
    promotion_id: str | None = None,
    package_id: str | None = None,
    output_dir: Path | str | None = None,
    releases_dir: Path | str | None = None,
    exports_dir: Path | str | None = None,
    keys_dir: Path | str | None = None,
    trust_policy: TrustPolicy | None = None,
    serving_config: ServingPackageConfig | None = None,
) -> tuple[Path, DeploymentManifest]:
    """Assemble and self-verify a self-contained deployment package for ``release_id``."""
    safe_rel_id = _validate_identifier(release_id, field_name="release_id")
    safe_env = _validate_identifier(environment, field_name="environment")

    rel_root = releases_root(releases_dir)
    rel_record = load_release(safe_rel_id, output_dir=releases_dir)
    if rel_record.status in ("CREATED", "REVOKED"):
        raise DeploymentPackageError(
            f"Release '{safe_rel_id}' cannot be packaged for deployment "
            f"(status={rel_record.status}).",
            details={"release_id": safe_rel_id, "status": rel_record.status},
        )

    ver_res = verify_release_receipt(
        safe_rel_id,
        output_dir=releases_dir,
        keys_dir=keys_dir,
        trust_policy=trust_policy,
    )
    if ver_res.status != "VALID":
        raise DeploymentPackageError(
            f"Release '{safe_rel_id}' failed verification ({ver_res.status}); packaging denied.",
            details={"release_id": safe_rel_id, "verification_status": ver_res.status},
        )

    promo, promo_file = _resolve_approved_promotion(
        rel_root=rel_root,
        release_id=safe_rel_id,
        receipt_sha256=rel_record.receipt_sha256,
        environment=safe_env,
        promotion_id=promotion_id,
    )

    resolved_exports_dir = (
        Path(exports_dir) if exports_dir is not None else (load_config().artifacts_dir / "exports")
    )
    exp, exp_rec_file = _resolve_valid_export(
        exports_root_dir=resolved_exports_dir,
        release_id=safe_rel_id,
        receipt_sha256=rel_record.receipt_sha256,
        export_id=export_id,
    )

    exp_onnx = safe_resolve_under(exp_rec_file.parent, exp.exported_relative_path)
    if not exp_onnx.is_file():
        raise DeploymentPackageError(f"Exported ONNX artifact missing: {exp_onnx}")
    if (
        hash_file(exp_onnx) != exp.exported_sha256
        or exp_onnx.stat().st_size != exp.exported_size_bytes
    ):
        raise DeploymentPackageError(
            "Exported ONNX artifact failed digest verification before copy."
        )

    cand_root = Path(rel_record.candidate_dir).resolve()
    preprocess_src = safe_resolve_under(cand_root, "artifacts/preprocess_spec.json")
    if (
        not preprocess_src.is_file()
        or hash_file(preprocess_src) != rel_record.preprocess_spec_sha256
    ):
        raise DeploymentPackageError("Candidate preprocess_spec.json missing or digest mismatch.")

    cand_json = safe_resolve_under(cand_root, "candidate.json")
    cand_rec = CandidateRecord.model_validate_json(cand_json.read_text(encoding="utf-8"))

    rel_dir = safe_resolve_under(rel_root, safe_rel_id)
    receipt_src = safe_resolve_under(rel_dir, "receipt.json")
    sig_src = rel_dir / "signature.json"

    resolved_pkg_id = _validate_identifier(
        package_id or f"pkg-{safe_rel_id}-{safe_env}-{exp.exported_sha256[:8]}",
        field_name="package_id",
    )
    pkgs_root = deployment_packages_root(output_dir)
    pkg_dir = pkgs_root / resolved_pkg_id

    with exclusive_file_lock(pkgs_root / ".packages.lock"):
        if pkg_dir.exists():
            raise DeploymentPackageError(
                f"Deployment package '{resolved_pkg_id}' already exists at {pkg_dir}.",
                details={"package_id": resolved_pkg_id},
            )

        pkg_dir.mkdir(parents=True, exist_ok=False)
        try:
            atomic_write_bytes(pkg_dir / "model.onnx", exp_onnx.read_bytes())
            atomic_write_bytes(pkg_dir / "preprocess.json", preprocess_src.read_bytes())
            atomic_write_bytes(pkg_dir / "release_receipt.json", receipt_src.read_bytes())
            atomic_write_bytes(pkg_dir / "promotion_receipt.json", promo_file.read_bytes())
            atomic_write_bytes(pkg_dir / "export_receipt.json", exp_rec_file.read_bytes())

            sig_rel: str | None = None
            sig_sha: str | None = None
            if sig_src.is_file():
                atomic_write_bytes(pkg_dir / "signature.json", sig_src.read_bytes())
                sig_rel = "signature.json"
                sig_sha = hash_file(pkg_dir / "signature.json")

            manifest = DeploymentManifest(
                package_id=resolved_pkg_id,
                environment=safe_env,
                release_id=safe_rel_id,
                release_version=rel_record.release_version,
                release_receipt_sha256=rel_record.receipt_sha256,
                export_id=exp.export_id,
                export_receipt_sha256=hash_file(pkg_dir / "export_receipt.json"),
                promotion_id=promo.promotion_id,
                promotion_receipt_sha256=hash_file(pkg_dir / "promotion_receipt.json"),
                model_metadata=exp.model_metadata,
                preprocess_spec_sha256=rel_record.preprocess_spec_sha256,
                model_relative_path="model.onnx",
                model_sha256=exp.exported_sha256,
                model_size_bytes=exp.exported_size_bytes,
                signature_relative_path=sig_rel,
                signature_sha256=sig_sha,
                class_to_idx=cand_rec.class_to_idx,
                serving_config=serving_config or ServingPackageConfig(),
                created_at=datetime.now(tz=UTC).isoformat(),
                software_version=__version__,
            )
            manifest_path = pkg_dir / "manifest.json"
            atomic_write_text(
                manifest_path,
                json.dumps(manifest.model_dump(mode="python"), indent=2, sort_keys=True),
            )
            atomic_write_text(pkg_dir / "manifest.sha256", f"{hash_file(manifest_path)}\n")

            verify_deployment_package(pkg_dir, keys_dir=keys_dir, trust_policy=trust_policy)
            return pkg_dir, manifest
        except Exception:
            shutil.rmtree(pkg_dir, ignore_errors=True)
            raise


def _verify_embedded_signature(
    *,
    pkg_root: Path,
    manifest: DeploymentManifest,
    receipt_sha256: str,
    canonical_receipt_bytes: bytes,
    keys_dir: Path | str | None,
    trust_policy: TrustPolicy | None,
) -> None:
    policy = trust_policy if trust_policy is not None else load_trust_policy()
    sig_rel = manifest.signature_relative_path
    sig_file = pkg_root / "signature.json"

    if sig_rel is None and not sig_file.is_file():
        if policy.require_signature:
            raise DeploymentPackageError(
                "Deployment package is unsigned, while TrustPolicy.require_signature=True."
            )
        return

    resolved_sig = safe_resolve_under(pkg_root, sig_rel or "signature.json")
    if resolved_sig.is_symlink() or not resolved_sig.is_file():
        raise DeploymentPackageError(
            f"Deployment package signature invalid or missing: {resolved_sig}"
        )
    if manifest.signature_sha256 and hash_file(resolved_sig) != manifest.signature_sha256:
        raise DeploymentPackageError("Deployment package signature.json digest mismatch.")

    envelope = SignatureEnvelope.model_validate_json(resolved_sig.read_text(encoding="utf-8"))
    if envelope.receipt_sha256 != receipt_sha256:
        raise DeploymentPackageError("Embedded signature receipt_sha256 mismatch.")

    trusted_entry = policy.trusted_keys.get(envelope.key_id)
    pub_pem = trusted_entry.public_key_pem if trusted_entry is not None else None
    if pub_pem is None:
        pub_path = default_keys_dir(keys_dir) / f"{envelope.key_id}.public.pem"
        if pub_path.is_file():
            pub_pem = pub_path.read_text(encoding="utf-8")

    if pub_pem is None:
        raise DeploymentPackageError(
            f"Public verification key missing for embedded signature key_id '{envelope.key_id}'."
        )

    pub_key = serialization.load_pem_public_key(pub_pem.encode("utf-8"))
    if not isinstance(pub_key, Ed25519PublicKey):
        raise DeploymentPackageError("Public verification key is not Ed25519.")
    try:
        pub_key.verify(
            base64.b64decode(envelope.signature_b64, validate=True),
            canonical_receipt_bytes,
        )
    except (InvalidSignature, ValueError) as exc:
        raise DeploymentPackageError("Embedded Ed25519 signature verification failed.") from exc

    key_trusted, eff_status, detail_note = evaluate_key_trust_and_lifecycle(
        envelope=envelope,
        policy=policy,
        resolved_pub_pem=pub_pem,
        keys_dir=keys_dir,
    )
    if eff_status == "revoked" or (eff_status == "retired" and not key_trusted):
        raise DeploymentPackageError(detail_note)

    if policy.require_signature and not key_trusted:
        raise DeploymentPackageError(
            f"Signature key '{envelope.key_id}' is not trusted by TrustPolicy: {detail_note}"
        )


def verify_deployment_package(
    package_dir: Path | str,
    *,
    keys_dir: Path | str | None = None,
    trust_policy: TrustPolicy | None = None,
) -> DeploymentManifest:
    """Verify every receipt, digest, path, and authorization in a deployment package."""
    raw_dir = Path(package_dir)
    if raw_dir.is_symlink() or not raw_dir.is_dir():
        raise DeploymentPackageError(f"Invalid deployment package directory: {raw_dir}")
    pkg_root = raw_dir.resolve()

    # Block unexpected/unsafe files (private keys, checkpoints, subdirectories)
    for entry in pkg_root.iterdir():
        if entry.is_symlink() or not entry.is_file() or entry.name not in _ALLOWED_PACKAGE_FILES:
            raise DeploymentPackageError(
                f"Unexpected or unsafe file/link inside deployment package: {entry.name}",
                details={"entry": entry.name},
            )

    manifest_path = safe_resolve_under(pkg_root, "manifest.json")
    if not manifest_path.is_file():
        raise DeploymentPackageError(f"Deployment manifest missing: {manifest_path}")

    manifest_sha_file = pkg_root / "manifest.sha256"
    if manifest_sha_file.is_file():
        expected_manifest_sha = manifest_sha_file.read_text(encoding="utf-8").strip().lower()
        if hash_file(manifest_path) != expected_manifest_sha:
            raise DeploymentPackageError("manifest.json digest disagrees with manifest.sha256.")

    try:
        manifest = DeploymentManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise DeploymentPackageError(f"Malformed deployment manifest.json: {exc}") from exc

    rel_paths = [
        manifest.model_relative_path,
        manifest.preprocess_relative_path,
        manifest.release_receipt_relative_path,
        manifest.promotion_receipt_relative_path,
        manifest.export_receipt_relative_path,
    ]
    resolved_files: list[Path] = []
    for rp in rel_paths:
        try:
            target = safe_resolve_under(pkg_root, rp)
        except ModelShipError as exc:
            raise DeploymentPackageError(str(exc), details=exc.details) from exc
        if target.is_symlink() or not target.is_file():
            raise DeploymentPackageError(f"Missing or unsafe package file: {rp}")
        resolved_files.append(target)

    model_path, preprocess_path, release_path, promo_path, export_path = resolved_files

    # 1. Verify canonical ReleaseReceipt
    try:
        receipt = ReleaseReceipt.from_json(release_path.read_bytes())
    except ModelShipError as exc:
        raise DeploymentPackageError(f"Invalid release_receipt.json: {exc}") from exc
    actual_receipt_sha = compute_receipt_sha256(receipt)
    if (
        actual_receipt_sha != manifest.release_receipt_sha256
        or receipt.release_id != manifest.release_id
        or receipt.release_version != manifest.release_version
        or receipt.gate_decision != "PASS"
    ):
        raise DeploymentPackageError("release_receipt.json failed consistency/digest verification.")

    # 2. Verify PromotionAuthorization
    try:
        promo = PromotionAuthorization.model_validate_json(promo_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise DeploymentPackageError(f"Invalid promotion_receipt.json: {exc}") from exc
    if (
        hash_file(promo_path) != manifest.promotion_receipt_sha256
        or promo.promotion_id != manifest.promotion_id
        or promo.release_id != manifest.release_id
        or promo.target_environment != manifest.environment
        or promo.release_receipt_sha256 != actual_receipt_sha
        or promo.decision != "APPROVED"
    ):
        raise DeploymentPackageError(
            "promotion_receipt.json does not authorize this release/environment/receipt."
        )

    # 3. Verify ExportRecord
    try:
        export_rec = ExportRecord.model_validate_json(export_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise DeploymentPackageError(f"Invalid export_receipt.json: {exc}") from exc
    if (
        hash_file(export_path) != manifest.export_receipt_sha256
        or export_rec.export_id != manifest.export_id
        or export_rec.release_id != manifest.release_id
        or export_rec.release_receipt_sha256 != actual_receipt_sha
        or export_rec.source_artifact_sha256 != receipt.artifact_sha256
        or export_rec.preprocess_spec_sha256 != receipt.preprocess_spec_sha256
        or export_rec.exported_sha256 != manifest.model_sha256
        or export_rec.exported_size_bytes != manifest.model_size_bytes
        or export_rec.validation.status != "VALID"
    ):
        raise DeploymentPackageError(
            "export_receipt.json failed consistency/validation verification."
        )

    # 4. Verify PreprocessSpec
    try:
        PreprocessSpec.from_json(preprocess_path.read_bytes())
    except ModelShipError as exc:
        raise DeploymentPackageError(f"Invalid preprocess.json: {exc}") from exc
    actual_pp_sha = hash_file(preprocess_path)
    if (
        actual_pp_sha != manifest.preprocess_spec_sha256
        or actual_pp_sha != receipt.preprocess_spec_sha256
    ):
        raise DeploymentPackageError("preprocess.json SHA-256 mismatch against release receipt.")

    # 5. Verify ONNX artifact digest and byte size
    actual_model_sha = hash_file(model_path)
    actual_model_size = model_path.stat().st_size
    if actual_model_sha != manifest.model_sha256 or actual_model_size != manifest.model_size_bytes:
        raise DeploymentPackageError(
            f"model.onnx digest/size mismatch: expected {manifest.model_sha256} "
            f"({manifest.model_size_bytes}B), got {actual_model_sha} ({actual_model_size}B)."
        )

    # 6. Verify optional signature + TrustPolicy
    _verify_embedded_signature(
        pkg_root=pkg_root,
        manifest=manifest,
        receipt_sha256=actual_receipt_sha,
        canonical_receipt_bytes=receipt.to_canonical_bytes(),
        keys_dir=keys_dir,
        trust_policy=trust_policy,
    )

    return manifest
