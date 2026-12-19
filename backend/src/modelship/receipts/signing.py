"""Ed25519 cryptographic signing, key management, and trust policy verification."""

import base64
import getpass
import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from modelship.config import load_config
from modelship.exceptions import SignatureError
from modelship.receipts.lifecycle import (
    _validate_identifier,
    compute_receipt_sha256,
    load_release_receipt,
)
from modelship.receipts.models import (
    KeyMetadata,
    SignatureEnvelope,
    TrustPolicy,
    VerificationDetail,
)
from modelship.receipts.store import atomic_write_text, exclusive_file_lock, releases_root


def _harden_private_key_permissions(priv_path: Path) -> None:
    """Restrict private-key file permissions on POSIX and best-effort via NTFS ACLs on Windows."""
    if sys.platform != "win32":
        os.chmod(priv_path, 0o600)
        return

    icacls_bin = shutil.which("icacls")
    if icacls_bin is None:
        return

    username = os.environ.get("USERNAME") or getpass.getuser()
    domain = os.environ.get("USERDOMAIN")
    principal = f"{domain}\\{username}" if domain else username
    subprocess.run(
        [icacls_bin, str(priv_path), "/inheritance:r", "/grant:r", f"{principal}:(F)"],
        capture_output=True,
        text=True,
        check=False,
    )


def default_keys_dir(keys_dir: Path | str | None = None) -> Path:
    """Resolve the local key storage directory."""
    if keys_dir is not None:
        return Path(keys_dir)
    return load_config().work_dir / "keys"


def default_trust_policy_path(trust_policy_path: Path | str | None = None) -> Path:
    """Resolve the local trust policy JSON path."""
    if trust_policy_path is not None:
        return Path(trust_policy_path)
    return load_config().work_dir / "trust" / "trust_policy.json"


def load_trust_policy(*, trust_policy_path: Path | str | None = None) -> TrustPolicy:
    """Load the configured ``TrustPolicy`` or return an empty default policy."""
    path = default_trust_policy_path(trust_policy_path)
    if not path.is_file():
        return TrustPolicy()
    try:
        return TrustPolicy.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SignatureError(
            f"Corrupted trust policy at '{path}': {exc}",
            details={"path": str(path)},
        ) from exc


def save_trust_policy(
    policy: TrustPolicy,
    *,
    trust_policy_path: Path | str | None = None,
) -> Path:
    """Persist ``TrustPolicy`` atomically."""
    path = default_trust_policy_path(trust_policy_path)
    atomic_write_text(path, json.dumps(policy.model_dump(mode="python"), indent=2, sort_keys=True))
    return path


def generate_signing_keypair(
    key_id: str,
    *,
    keys_dir: Path | str | None = None,
    trust_policy_path: Path | str | None = None,
    trust_key: bool = False,
    note: str | None = None,
) -> KeyMetadata:
    """Generate an Ed25519 signing keypair and store public/private PEM files separately.

    Never returns, logs, or embeds private key material in metadata.
    """
    safe_key_id = _validate_identifier(key_id, field_name="key_id")
    root = default_keys_dir(keys_dir)
    priv_path = root / f"{safe_key_id}.private.pem"
    pub_path = root / f"{safe_key_id}.public.pem"
    meta_path = root / f"{safe_key_id}.meta.json"

    if priv_path.exists() or pub_path.exists() or meta_path.exists():
        raise SignatureError(
            f"Signing key '{safe_key_id}' already exists in {root}.",
            details={"key_id": safe_key_id},
        )

    private_key = Ed25519PrivateKey.generate()
    public_key = private_key.public_key()

    priv_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    pub_pem = public_key.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")
    pub_sha256 = hashlib.sha256(pub_pem.encode("utf-8")).hexdigest()

    root.mkdir(parents=True, exist_ok=True)
    atomic_write_text(priv_path, priv_pem)
    _harden_private_key_permissions(priv_path)
    atomic_write_text(pub_path, pub_pem)

    meta = KeyMetadata(
        key_id=safe_key_id,
        algorithm="ed25519",
        public_key_pem=pub_pem,
        public_key_sha256=pub_sha256,
        status="active",
        created_at=datetime.now(tz=UTC).isoformat(),
        note=note,
    )
    atomic_write_text(
        meta_path, json.dumps(meta.model_dump(mode="python"), indent=2, sort_keys=True)
    )

    if trust_key:
        trust_public_key(meta, trust_policy_path=trust_policy_path)

    return meta


def list_keys(*, keys_dir: Path | str | None = None) -> list[KeyMetadata]:
    """List public key metadata records in ``keys_dir`` (never accesses private keys)."""
    root = default_keys_dir(keys_dir)
    if not root.is_dir():
        return []
    keys: list[KeyMetadata] = []
    for meta_file in sorted(root.glob("*.meta.json")):
        keys.append(KeyMetadata.model_validate_json(meta_file.read_text(encoding="utf-8")))
    return keys


def _parse_utc_iso(raw: str) -> datetime | None:
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def evaluate_key_trust_and_lifecycle(
    *,
    envelope: SignatureEnvelope,
    policy: TrustPolicy,
    resolved_pub_pem: str,
    keys_dir: Path | str | None = None,
) -> tuple[bool, str | None, str]:
    """Validate key trust, revocation, and retirement lifecycle timestamps uniformly."""
    trusted_entry = policy.trusted_keys.get(envelope.key_id)
    local_meta: KeyMetadata | None = None
    meta_path = default_keys_dir(keys_dir) / f"{envelope.key_id}.meta.json"
    if meta_path.is_file():
        local_meta = KeyMetadata.model_validate_json(meta_path.read_text(encoding="utf-8"))

    # Revocation from either TrustPolicy or local key metadata always fails closed.
    if (trusted_entry is not None and trusted_entry.status == "revoked") or (
        local_meta is not None and local_meta.status == "revoked"
    ):
        return False, "revoked", f"Signing key '{envelope.key_id}' has status 'revoked'."

    is_retired = (trusted_entry is not None and trusted_entry.status == "retired") or (
        local_meta is not None and local_meta.status == "retired"
    )
    if is_retired:
        is_tombstone = (
            trusted_entry is not None and trusted_entry.note == "untrusted-tombstone"
        ) or (local_meta is not None and local_meta.note == "untrusted-tombstone")
        if is_tombstone:
            return (
                False,
                "retired",
                f"Signing key '{envelope.key_id}' is an untrusted retired key.",
            )
        retired_at_str = (trusted_entry.retired_at if trusted_entry is not None else None) or (
            local_meta.retired_at if local_meta is not None else None
        )
        if retired_at_str is not None:
            sig_dt = _parse_utc_iso(envelope.signed_at)
            ret_dt = _parse_utc_iso(retired_at_str)
            if sig_dt is None or ret_dt is None or sig_dt > ret_dt:
                return (
                    False,
                    "retired",
                    f"Signature for key '{envelope.key_id}' post-dates key retirement.",
                )
        key_matches = (
            trusted_entry is not None
            and trusted_entry.public_key_pem.strip() == resolved_pub_pem.strip()
        )
        note = (
            "historical signature verified via retired key"
            if key_matches
            else "retired key is not in TrustPolicy"
        )
        return key_matches, "retired", note

    key_matches = (
        trusted_entry is not None
        and trusted_entry.status == "active"
        and trusted_entry.public_key_pem.strip() == resolved_pub_pem.strip()
    )
    eff_status = (
        trusted_entry.status
        if trusted_entry is not None
        else (local_meta.status if local_meta is not None else None)
    )
    note = "trusted" if key_matches else "UNTRUSTED (not active in TrustPolicy)"
    return key_matches, eff_status, note


def trust_public_key(
    key_meta: KeyMetadata,
    *,
    trust_policy_path: Path | str | None = None,
) -> TrustPolicy:
    """Add or activate a public key in ``TrustPolicy``."""
    lock_path = default_trust_policy_path(trust_policy_path).parent / ".trust.lock"
    with exclusive_file_lock(lock_path):
        now = datetime.now(tz=UTC).isoformat()
        policy = load_trust_policy(trust_policy_path=trust_policy_path)
        updated_keys = dict(policy.trusted_keys)
        existing = updated_keys.get(key_meta.key_id)
        if existing is not None and existing.status == "revoked":
            raise SignatureError(
                f"Cannot re-trust revoked key '{key_meta.key_id}'.",
                details={"key_id": key_meta.key_id},
            )
        updated_keys[key_meta.key_id] = key_meta.model_copy(
            update={"status": "active", "trusted_at": key_meta.trusted_at or now}
        )
        new_policy = policy.model_copy(update={"trusted_keys": updated_keys})
        save_trust_policy(new_policy, trust_policy_path=trust_policy_path)
        return new_policy


def set_key_status(
    key_id: str,
    status: str,
    *,
    keys_dir: Path | str | None = None,
    trust_policy_path: Path | str | None = None,
) -> TrustPolicy:
    """Update a key's status (``active``, ``retired``, ``revoked``) for rotation/revocation."""
    safe_key_id = _validate_identifier(key_id, field_name="key_id")
    if status not in ("active", "retired", "revoked"):
        raise SignatureError(f"Invalid key status: {status!r}")

    lock_path = default_trust_policy_path(trust_policy_path).parent / ".trust.lock"
    meta_path = default_keys_dir(keys_dir) / f"{safe_key_id}.meta.json"
    with exclusive_file_lock(lock_path):
        now = datetime.now(tz=UTC).isoformat()
        policy = load_trust_policy(trust_policy_path=trust_policy_path)
        updated_keys = dict(policy.trusted_keys)

        local_meta: KeyMetadata | None = None
        if meta_path.is_file():
            local_meta = KeyMetadata.model_validate_json(meta_path.read_text(encoding="utf-8"))

        existing_policy_entry = updated_keys.get(safe_key_id)
        current_status = (
            existing_policy_entry.status
            if existing_policy_entry is not None
            else (local_meta.status if local_meta is not None else None)
        )
        if current_status == "revoked" and status != "revoked":
            raise SignatureError(
                f"Cannot transition revoked key '{safe_key_id}' back to '{status}'.",
                details={"key_id": safe_key_id, "status": status},
            )

        updates: dict[str, Any] = {"status": status}
        if status == "retired":
            prev_ret = (existing_policy_entry.retired_at if existing_policy_entry else None) or (
                local_meta.retired_at if local_meta else None
            )
            updates["retired_at"] = prev_ret or now
        elif status == "revoked":
            prev_rev = (existing_policy_entry.revoked_at if existing_policy_entry else None) or (
                local_meta.revoked_at if local_meta else None
            )
            updates["revoked_at"] = prev_rev or now

        if local_meta is not None:
            meta_updates = dict(updates)
            if safe_key_id not in updated_keys and status == "retired":
                meta_updates["note"] = local_meta.note or "untrusted-tombstone"
            updated_meta = local_meta.model_copy(update=meta_updates)
            atomic_write_text(
                meta_path,
                json.dumps(updated_meta.model_dump(mode="python"), indent=2, sort_keys=True),
            )
            local_meta = updated_meta

        if safe_key_id in updated_keys:
            updated_keys[safe_key_id] = updated_keys[safe_key_id].model_copy(update=updates)
            policy = policy.model_copy(update={"trusted_keys": updated_keys})
            save_trust_policy(policy, trust_policy_path=trust_policy_path)
        elif local_meta is not None and status in ("revoked", "retired"):
            # Record tombstone in TrustPolicy so revoked/untrusted-retired keys cannot be misused.
            updated_keys[safe_key_id] = local_meta
            policy = policy.model_copy(update={"trusted_keys": updated_keys})
            save_trust_policy(policy, trust_policy_path=trust_policy_path)
        return policy


def verify_keypair_integrity(
    key_id: str,
    *,
    keys_dir: Path | str | None = None,
    trust_policy_path: Path | str | None = None,
) -> dict[str, Any]:
    """Verify public/private key consistency without exposing private material."""
    safe_key_id = _validate_identifier(key_id, field_name="key_id")
    root = default_keys_dir(keys_dir)
    priv_path = root / f"{safe_key_id}.private.pem"
    pub_path = root / f"{safe_key_id}.public.pem"

    if not pub_path.is_file():
        raise SignatureError(f"Public key not found for '{safe_key_id}': {pub_path}")
    if not priv_path.is_file():
        raise SignatureError(f"Private key not found for '{safe_key_id}': {priv_path}")

    pub_pem = pub_path.read_text(encoding="utf-8")
    pub_key = serialization.load_pem_public_key(pub_pem.encode("utf-8"))
    priv_key = serialization.load_pem_private_key(
        priv_path.read_bytes(),
        password=None,
    )
    if not isinstance(pub_key, Ed25519PublicKey) or not isinstance(priv_key, Ed25519PrivateKey):
        raise SignatureError(f"Key '{safe_key_id}' is not an Ed25519 keypair.")

    probe = b"modelship-key-integrity-probe"
    sig = priv_key.sign(probe)
    try:
        pub_key.verify(sig, probe)
    except InvalidSignature as exc:
        raise SignatureError(f"Public/private key mismatch for '{safe_key_id}'.") from exc

    policy = load_trust_policy(trust_policy_path=trust_policy_path)
    trusted_entry = policy.trusted_keys.get(safe_key_id)
    is_trusted = (
        trusted_entry is not None
        and trusted_entry.status == "active"
        and trusted_entry.public_key_pem.strip() == pub_pem.strip()
    )
    return {
        "key_id": safe_key_id,
        "algorithm": "ed25519",
        "keypair_valid": True,
        "trusted": is_trusted,
        "trust_status": trusted_entry.status if trusted_entry else "untrusted",
        "public_key_sha256": hashlib.sha256(pub_pem.encode("utf-8")).hexdigest(),
    }


def sign_receipt(
    release_id: str,
    *,
    key_id: str,
    keys_dir: Path | str | None = None,
    output_dir: Path | str | None = None,
    signer_mode: str = "local",
    trust_policy_path: Path | str | None = None,
) -> SignatureEnvelope:
    """Sign a release's canonical ``receipt.json`` using Ed25519 and write ``signature.json``."""
    safe_rel_id = _validate_identifier(release_id, field_name="release_id")
    safe_key_id = _validate_identifier(key_id, field_name="key_id")
    if signer_mode not in ("local", "ci"):
        raise SignatureError(f"Invalid signer_mode: {signer_mode!r}")

    keys_root = default_keys_dir(keys_dir)
    priv_path = keys_root / f"{safe_key_id}.private.pem"
    if not priv_path.is_file():
        raise SignatureError(
            f"Private signing key not found for key_id '{safe_key_id}'.",
            details={"key_id": safe_key_id},
        )

    meta_path = keys_root / f"{safe_key_id}.meta.json"
    meta: KeyMetadata | None = None
    if meta_path.is_file():
        try:
            meta = KeyMetadata.model_validate_json(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise SignatureError(
                f"Malformed key metadata for '{safe_key_id}': {exc}",
                details={"key_id": safe_key_id},
            ) from exc
        if meta.status != "active":
            raise SignatureError(
                f"Cannot sign with {meta.status} signing key '{safe_key_id}'.",
                details={"key_id": safe_key_id, "status": meta.status},
            )

    tp_entry = None
    if trust_policy_path is not None:
        tp = load_trust_policy(trust_policy_path=trust_policy_path)
        tp_entry = tp.trusted_keys.get(safe_key_id)
        if tp_entry is None:
            raise SignatureError(
                f"Signing key '{safe_key_id}' is not trusted in TrustPolicy.",
                details={"key_id": safe_key_id},
            )
        if tp_entry.status != "active":
            raise SignatureError(
                f"Cannot sign with {tp_entry.status} key '{safe_key_id}' in TrustPolicy.",
                details={"key_id": safe_key_id, "status": tp_entry.status},
            )
        if meta is not None and (
            meta.status != tp_entry.status
            or meta.public_key_pem.strip() != tp_entry.public_key_pem.strip()
        ):
            raise SignatureError(
                f"Inconsistent key metadata and TrustPolicy state for '{safe_key_id}'.",
                details={"key_id": safe_key_id},
            )

    receipt = load_release_receipt(safe_rel_id, output_dir=output_dir)
    canonical_bytes = receipt.to_canonical_bytes()
    receipt_sha256 = compute_receipt_sha256(receipt)

    try:
        priv_key = serialization.load_pem_private_key(priv_path.read_bytes(), password=None)
    except (OSError, ValueError) as exc:
        raise SignatureError(f"Failed to load private signing key '{safe_key_id}': {exc}") from exc

    if not isinstance(priv_key, Ed25519PrivateKey):
        raise SignatureError(f"Signing key '{safe_key_id}' is not an Ed25519 private key.")

    derived_pub_pem = (
        priv_key.public_key()
        .public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode("utf-8")
        .strip()
    )
    if meta is not None and meta.public_key_pem.strip() != derived_pub_pem:
        raise SignatureError(
            f"Private key does not match key metadata for '{safe_key_id}'.",
            details={"key_id": safe_key_id},
        )
    if tp_entry is not None and tp_entry.public_key_pem.strip() != derived_pub_pem:
        raise SignatureError(
            f"Private key does not match TrustPolicy public key for '{safe_key_id}'.",
            details={"key_id": safe_key_id},
        )

    sig_bytes = priv_key.sign(canonical_bytes)
    envelope = SignatureEnvelope(
        key_id=safe_key_id,
        algorithm="ed25519",
        receipt_sha256=receipt_sha256,
        signature_b64=base64.b64encode(sig_bytes).decode("ascii"),
        signed_at=datetime.now(tz=UTC).isoformat(),
        signer_mode=signer_mode,  # type: ignore[arg-type]
    )

    sig_path = releases_root(output_dir) / safe_rel_id / "signature.json"
    atomic_write_text(
        sig_path,
        json.dumps(envelope.model_dump(mode="python"), indent=2, sort_keys=True),
    )
    return envelope


def verify_receipt_signature(
    release_id: str,
    *,
    output_dir: Path | str | None = None,
    public_key_pem: str | None = None,
    keys_dir: Path | str | None = None,
    trust_policy: TrustPolicy | None = None,
    trust_policy_path: Path | str | None = None,
) -> tuple[bool, bool, str]:
    """Verify a release receipt's Ed25519 signature and check trust separately.

    Returns:
        ``(signature_valid, signature_trusted, explanation)``.
    """
    safe_rel_id = _validate_identifier(release_id, field_name="release_id")
    rel_dir = releases_root(output_dir) / safe_rel_id
    sig_path = rel_dir / "signature.json"
    if not sig_path.is_file():
        raise SignatureError(
            f"Signature file not found for release '{safe_rel_id}': {sig_path}",
            details={"release_id": safe_rel_id},
        )

    receipt = load_release_receipt(safe_rel_id, output_dir=output_dir)
    canonical_bytes = receipt.to_canonical_bytes()
    actual_receipt_sha = compute_receipt_sha256(receipt)

    try:
        envelope = SignatureEnvelope.model_validate_json(sig_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SignatureError(f"Corrupted signature.json: {exc}") from exc

    if envelope.receipt_sha256 != actual_receipt_sha:
        raise SignatureError(
            "Signature receipt_sha256 does not match receipt canonical payload.",
            details={
                "expected": envelope.receipt_sha256,
                "actual": actual_receipt_sha,
            },
        )

    policy = (
        trust_policy
        if trust_policy is not None
        else load_trust_policy(trust_policy_path=trust_policy_path)
    )
    trusted_entry = policy.trusted_keys.get(envelope.key_id)

    resolved_pub_pem = public_key_pem
    if resolved_pub_pem is None and trusted_entry is not None:
        resolved_pub_pem = trusted_entry.public_key_pem
    if resolved_pub_pem is None:
        pub_path = default_keys_dir(keys_dir) / f"{envelope.key_id}.public.pem"
        if pub_path.is_file():
            resolved_pub_pem = pub_path.read_text(encoding="utf-8")

    if resolved_pub_pem is None:
        raise SignatureError(
            f"Public verification key missing for key_id '{envelope.key_id}'.",
            details={"key_id": envelope.key_id},
        )

    try:
        pub_key = serialization.load_pem_public_key(resolved_pub_pem.encode("utf-8"))
    except (ValueError, TypeError) as exc:
        raise SignatureError(f"Invalid public key PEM: {exc}") from exc

    if not isinstance(pub_key, Ed25519PublicKey):
        raise SignatureError("Verification key is not an Ed25519 public key.")

    try:
        sig_bytes = base64.b64decode(envelope.signature_b64, validate=True)
        pub_key.verify(sig_bytes, canonical_bytes)
    except (InvalidSignature, ValueError) as exc:
        raise SignatureError(
            f"Invalid Ed25519 signature for release '{safe_rel_id}' (key_id={envelope.key_id}).",
            details={"release_id": safe_rel_id, "key_id": envelope.key_id},
        ) from exc

    is_trusted, eff_status, trust_note = evaluate_key_trust_and_lifecycle(
        envelope=envelope,
        policy=policy,
        resolved_pub_pem=resolved_pub_pem,
        keys_dir=keys_dir,
    )
    return True, is_trusted, f"Valid Ed25519 signature by key '{envelope.key_id}' ({trust_note})."


def check_receipt_signature_for_verification(
    *,
    sig_path: Path,
    receipt_sha256: str,
    trust_policy: TrustPolicy | None,
    keys_dir: Path | str | None = None,
) -> tuple[VerificationDetail, bool | None, bool | None]:
    """Evaluate signature & trust policy during ``verify_release_receipt``."""
    policy = trust_policy or TrustPolicy()
    if not sig_path.is_file():
        return (
            VerificationDetail(
                check_id="receipt_signature",
                status="INCOMPLETE",
                expected="signed signature.json",
                actual="missing",
                message="Receipt signature.json is missing while signature is required.",
            ),
            None,
            None,
        )

    rel_dir = sig_path.parent
    release_id = rel_dir.name
    output_dir = rel_dir.parent
    try:
        sig_valid, sig_trusted, msg = verify_receipt_signature(
            release_id,
            output_dir=output_dir,
            keys_dir=keys_dir,
            trust_policy=policy,
        )
    except SignatureError as exc:
        # Missing public key vs invalid signature: distinguish INCOMPLETE vs INVALID
        if "Public verification key missing" in exc.message:
            return (
                VerificationDetail(
                    check_id="receipt_signature",
                    status="INCOMPLETE",
                    expected=receipt_sha256,
                    actual=None,
                    message=exc.message,
                ),
                None,
                False,
            )
        return (
            VerificationDetail(
                check_id="receipt_signature",
                status="INVALID",
                expected=receipt_sha256,
                actual=None,
                message=exc.message,
            ),
            False,
            False,
        )

    envelope = SignatureEnvelope.model_validate_json(sig_path.read_text(encoding="utf-8"))
    trusted_entry = policy.trusted_keys.get(envelope.key_id)
    resolved_pub_pem = trusted_entry.public_key_pem if trusted_entry is not None else ""
    if not resolved_pub_pem:
        pub_path = default_keys_dir(keys_dir) / f"{envelope.key_id}.public.pem"
        if pub_path.is_file():
            resolved_pub_pem = pub_path.read_text(encoding="utf-8")

    _, effective_status, detail_note = evaluate_key_trust_and_lifecycle(
        envelope=envelope,
        policy=policy,
        resolved_pub_pem=resolved_pub_pem,
        keys_dir=keys_dir,
    )
    if effective_status == "revoked" or (effective_status == "retired" and not sig_trusted):
        return (
            VerificationDetail(
                check_id="receipt_signature",
                status="INVALID",
                expected="valid non-revoked signing key",
                actual=f"{effective_status} ({envelope.key_id})",
                message=detail_note,
            ),
            sig_valid,
            False,
        )

    if policy.require_signature and not sig_trusted:
        return (
            VerificationDetail(
                check_id="receipt_signature",
                status="INVALID",
                expected="signature from active or historically valid retired trusted key",
                actual="valid signature from untrusted key",
                message=f"Signature valid, but rejected by TrustPolicy: {msg}",
            ),
            sig_valid,
            sig_trusted,
        )

    return (
        VerificationDetail(
            check_id="receipt_signature",
            status="VALID",
            expected=receipt_sha256,
            actual=receipt_sha256,
            message=msg,
        ),
        sig_valid,
        sig_trusted,
    )
