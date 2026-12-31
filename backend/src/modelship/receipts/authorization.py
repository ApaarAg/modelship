"""Promotion authorization, release activation, and rollback authorization."""

import hashlib
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from modelship.exceptions import AuthorizationError, ReleaseError
from modelship.receipts.lifecycle import (
    _persist_release_record,
    _validate_identifier,
    get_active_release,
    load_release,
)
from modelship.receipts.models import (
    AuthorizationPolicy,
    PromotionAuthorization,
    ReleaseRecord,
    RollbackAuthorization,
    TrustPolicy,
)
from modelship.receipts.store import atomic_write_text, exclusive_file_lock, releases_root
from modelship.receipts.verification import verify_release_receipt


def _resolve_actors(
    *,
    requested_by: str,
    approved_by: str | None,
    executed_by: str | None,
    policy: AuthorizationPolicy,
) -> tuple[str, str, str, bool, bool]:
    req = requested_by.strip()
    if not req:
        raise AuthorizationError("requested_by cannot be empty.")

    if policy.mode == "solo":
        app_actor = (approved_by or req).strip()
        exec_actor = (executed_by or req).strip()
        return req, app_actor, exec_actor, True, False

    app_actor = (approved_by or "").strip()
    exec_actor = (executed_by or app_actor or req).strip()
    if policy.require_distinct_approver and (not app_actor or app_actor == req):
        raise AuthorizationError(
            "Team separation-of-duties requires approved_by distinct from requested_by.",
            details={"requested_by": req, "approved_by": app_actor},
        )
    if not app_actor:
        app_actor = req
    return req, app_actor, exec_actor, False, policy.require_distinct_approver


def _parse_utc_timestamp(raw: str) -> datetime:
    parsed = datetime.fromisoformat(raw)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _ensure_not_older_than_active(
    candidate_release: ReleaseRecord,
    current_active_id: str | None,
    *,
    output_dir: Path | str | None,
) -> None:
    if not current_active_id:
        return
    if current_active_id == candidate_release.release_id:
        raise AuthorizationError(
            f"Release '{candidate_release.release_id}' is already active in this environment.",
            details={"release_id": candidate_release.release_id},
        )
    current_active = load_release(current_active_id, output_dir=output_dir)
    if _parse_utc_timestamp(candidate_release.created_at) < _parse_utc_timestamp(
        current_active.created_at
    ):
        raise AuthorizationError(
            f"Older release '{candidate_release.release_id}' ({candidate_release.created_at}) "
            f"cannot replace newer active release '{current_active.release_id}' "
            f"({current_active.created_at}); use explicit rollback authorization instead.",
            details={
                "candidate_release_id": candidate_release.release_id,
                "active_release_id": current_active.release_id,
            },
        )


def _apply_activation_under_lock(
    *,
    root: Path,
    record: ReleaseRecord,
    environment: str,
    promotion_id: str | None,
    output_dir: Path | str | None,
) -> ReleaseRecord:
    """Transition a VERIFIED release to ACTIVE for ``environment`` under lock."""
    safe_env = _validate_identifier(environment, field_name="environment")
    now = datetime.now(tz=UTC).isoformat()

    env_file = root / "environments" / f"{safe_env}.json"
    prev_active_id: str | None = None
    if env_file.is_file():
        env_data = json.loads(env_file.read_text(encoding="utf-8"))
        prev_active_id = env_data.get("active_release_id")

    _ensure_not_older_than_active(record, prev_active_id, output_dir=output_dir)

    if prev_active_id is not None:
        prev_record = load_release(prev_active_id, output_dir=output_dir)
        if prev_record.status == "ACTIVE":
            superseded = prev_record.model_copy(update={"status": "SUPERSEDED", "updated_at": now})
            _persist_release_record(root / prev_record.release_id, superseded)

    activated = record.model_copy(
        update={
            "status": "ACTIVE",
            "previous_release_id": prev_active_id or record.previous_release_id,
            "updated_at": now,
        }
    )
    _persist_release_record(root / activated.release_id, activated)

    env_payload = {
        "environment": safe_env,
        "active_release_id": activated.release_id,
        "release_version": activated.release_version,
        "receipt_sha256": activated.receipt_sha256,
        "previous_active_release_id": prev_active_id,
        "promotion_id": promotion_id,
        "updated_at": now,
    }
    atomic_write_text(env_file, json.dumps(env_payload, indent=2, sort_keys=True))
    return activated


def reconcile_environment_state(
    *,
    environment: str,
    release_id: str | None,
    promotion_id: str | None = None,
    deployment_id: str | None = None,
    output_dir: Path | str | None = None,
) -> None:
    """Reconcile legacy ``environments/<env>.json`` pointer with authoritative DB state."""
    safe_env = _validate_identifier(environment, field_name="environment")
    root = releases_root(output_dir)
    with exclusive_file_lock(root / ".releases.lock"):
        now = datetime.now(tz=UTC).isoformat()
        env_file = root / "environments" / f"{safe_env}.json"
        prev_active_id: str | None = None
        if env_file.is_file():
            try:
                env_data = json.loads(env_file.read_text(encoding="utf-8"))
                prev_active_id = env_data.get("active_release_id")
            except (OSError, json.JSONDecodeError):
                prev_active_id = None

        if prev_active_id and prev_active_id != release_id:
            try:
                prev_rec = load_release(prev_active_id, output_dir=root)
                if prev_rec.status == "ACTIVE":
                    _persist_release_record(
                        root / prev_rec.release_id,
                        prev_rec.model_copy(update={"status": "SUPERSEDED", "updated_at": now}),
                    )
            except ReleaseError:
                pass

        if release_id is None:
            atomic_write_text(
                env_file,
                json.dumps(
                    {
                        "environment": safe_env,
                        "active_release_id": None,
                        "previous_active_release_id": prev_active_id,
                        "promotion_id": None,
                        "deployment_id": deployment_id,
                        "updated_at": now,
                    },
                    indent=2,
                    sort_keys=True,
                ),
            )
            return

        rel_rec = load_release(release_id, output_dir=root)
        if rel_rec.status not in ("ACTIVE", "REVOKED"):
            rel_rec = rel_rec.model_copy(update={"status": "ACTIVE", "updated_at": now})
            _persist_release_record(root / rel_rec.release_id, rel_rec)
        atomic_write_text(
            env_file,
            json.dumps(
                {
                    "environment": safe_env,
                    "active_release_id": rel_rec.release_id,
                    "release_version": rel_rec.release_version,
                    "receipt_sha256": rel_rec.receipt_sha256,
                    "previous_active_release_id": (
                        prev_active_id if prev_active_id != rel_rec.release_id else None
                    ),
                    "promotion_id": promotion_id,
                    "deployment_id": deployment_id,
                    "updated_at": now,
                },
                indent=2,
                sort_keys=True,
            ),
        )


def authorize_promotion(
    release_id: str,
    *,
    target_environment: str = "staging",
    reason: str,
    requested_by: str = "solo-operator",
    approved_by: str | None = None,
    executed_by: str | None = None,
    confirm: bool = False,
    policy: AuthorizationPolicy | None = None,
    activate: bool = False,
    output_dir: Path | str | None = None,
    candidate_dir: Path | str | None = None,
    keys_dir: Path | str | None = None,
    trust_policy: TrustPolicy | None = None,
    attestation_verifier: Any | None = None,
    active_release_override: tuple[str | None, str | None] | None = None,
) -> PromotionAuthorization:
    """Create a durable promotion authorization record for a verified release."""
    if not confirm:
        raise AuthorizationError(
            "Explicit operator confirmation (confirm=True / --confirm) is required for promotion."
        )

    cleaned_reason = reason.strip()
    if not cleaned_reason:
        raise AuthorizationError("Promotion reason cannot be empty.")

    active_policy = policy or AuthorizationPolicy()
    safe_env = _validate_identifier(target_environment, field_name="target_environment")
    if safe_env not in active_policy.allowed_environments:
        raise AuthorizationError(
            f"Target environment {safe_env!r} is not allowed by AuthorizationPolicy "
            f"{active_policy.allowed_environments}.",
            details={"environment": safe_env},
        )

    req, app_actor, exec_actor, solo_mode, sod = _resolve_actors(
        requested_by=requested_by,
        approved_by=approved_by,
        executed_by=executed_by,
        policy=active_policy,
    )

    safe_rel_id = _validate_identifier(release_id, field_name="release_id")
    root = releases_root(output_dir)

    with exclusive_file_lock(root / ".releases.lock"):
        record = load_release(safe_rel_id, output_dir=output_dir)
        if record.status == "REVOKED":
            raise AuthorizationError(
                f"Revoked release '{safe_rel_id}' cannot be promoted.",
                details={"release_id": safe_rel_id},
            )
        if record.status != "VERIFIED":
            raise AuthorizationError(
                f"Release '{safe_rel_id}' must be in VERIFIED state before promotion "
                f"(current status={record.status}).",
                details={"release_id": safe_rel_id, "status": record.status},
            )

        ver_result = verify_release_receipt(
            safe_rel_id,
            output_dir=output_dir,
            candidate_dir=candidate_dir,
            keys_dir=keys_dir,
            trust_policy=trust_policy,
            attestation_verifier=attestation_verifier,
        )
        if ver_result.status != "VALID":
            raise AuthorizationError(
                f"Release '{safe_rel_id}' failed receipt verification ({ver_result.status}); "
                "promotion denied.",
                details={"release_id": safe_rel_id, "verification_status": ver_result.status},
            )

        if active_release_override is not None:
            prev_active_id, prev_promo_id = active_release_override
        else:
            env_info = get_active_release(safe_env, output_dir=output_dir)
            prev_active_id = env_info.get("active_release_id") if env_info else None
            prev_promo_id = env_info.get("promotion_id") if env_info else None

        _ensure_not_older_than_active(record, prev_active_id, output_dir=output_dir)

        # Reject conflicting/duplicate pending promotion for the same release+env
        promotions_dir = root / "promotions"
        if promotions_dir.is_dir():
            for p_file in promotions_dir.glob("*.json"):
                existing = PromotionAuthorization.model_validate_json(p_file.read_text("utf-8"))
                if (
                    existing.release_id == safe_rel_id
                    and existing.target_environment == safe_env
                    and existing.decision == "APPROVED"
                    and existing.previous_active_release_id == prev_active_id
                ):
                    raise AuthorizationError(
                        f"Duplicate promotion for '{safe_rel_id}' to '{safe_env}' "
                        f"(existing promotion_id={existing.promotion_id}).",
                        details={"existing_promotion_id": existing.promotion_id},
                    )

        promo_id = f"promo-{safe_env}-{uuid.uuid4().hex[:10]}"
        auth_obj = PromotionAuthorization(
            promotion_id=promo_id,
            release_id=safe_rel_id,
            release_receipt_sha256=record.receipt_sha256,
            target_environment=safe_env,
            previous_active_release_id=prev_active_id,
            previous_promotion_id=prev_promo_id,
            requested_by=req,
            approved_by=app_actor,
            executed_by=exec_actor,
            solo_mode=solo_mode,
            separation_of_duties_enforced=sod,
            authorization_policy=active_policy,
            decision="APPROVED",
            reason=cleaned_reason,
            authorized_at=datetime.now(tz=UTC).isoformat(),
        )
        serialized = json.dumps(auth_obj.model_dump(mode="python"), indent=2, sort_keys=True)
        atomic_write_text(promotions_dir / f"{promo_id}.json", serialized)
        promo_sha = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
        atomic_write_text(promotions_dir / f"{promo_id}.sha256", f"{promo_sha}\n")

        if activate:
            _apply_activation_under_lock(
                root=root,
                record=record,
                environment=safe_env,
                promotion_id=promo_id,
                output_dir=output_dir,
            )

    return auth_obj


def activate_release(
    release_id: str,
    *,
    environment: str = "staging",
    confirm: bool = False,
    output_dir: Path | str | None = None,
    candidate_dir: Path | str | None = None,
    keys_dir: Path | str | None = None,
    trust_policy: TrustPolicy | None = None,
    attestation_verifier: Any | None = None,
) -> ReleaseRecord:
    """Activate a ``VERIFIED`` release for ``environment`` after explicit confirmation."""
    if not confirm:
        raise AuthorizationError(
            "Explicit confirmation (confirm=True / --confirm) is required to activate a release."
        )

    safe_rel_id = _validate_identifier(release_id, field_name="release_id")
    safe_env = _validate_identifier(environment, field_name="environment")
    root = releases_root(output_dir)

    with exclusive_file_lock(root / ".releases.lock"):
        record = load_release(safe_rel_id, output_dir=output_dir)
        if record.status == "REVOKED":
            raise ReleaseError(
                f"Revoked release '{safe_rel_id}' cannot be activated.",
                details={"release_id": safe_rel_id, "status": record.status},
            )
        if record.status != "VERIFIED":
            raise ReleaseError(
                f"Release '{safe_rel_id}' must be VERIFIED before activation "
                f"(current status={record.status}).",
                details={"release_id": safe_rel_id, "status": record.status},
            )

        ver_result = verify_release_receipt(
            safe_rel_id,
            output_dir=output_dir,
            candidate_dir=candidate_dir,
            keys_dir=keys_dir,
            trust_policy=trust_policy,
            attestation_verifier=attestation_verifier,
        )
        if ver_result.status != "VALID":
            raise ReleaseError(
                f"Release '{safe_rel_id}' failed receipt verification ({ver_result.status}); "
                "activation denied.",
                details={"release_id": safe_rel_id, "verification_status": ver_result.status},
            )

        return _apply_activation_under_lock(
            root=root,
            record=record,
            environment=safe_env,
            promotion_id=None,
            output_dir=output_dir,
        )


def authorize_rollback(
    target_release_id: str,
    *,
    target_environment: str = "staging",
    reason: str,
    requested_by: str = "solo-operator",
    approved_by: str | None = None,
    executed_by: str | None = None,
    confirm: bool = False,
    policy: AuthorizationPolicy | None = None,
    output_dir: Path | str | None = None,
    candidate_dir: Path | str | None = None,
    keys_dir: Path | str | None = None,
    trust_policy: TrustPolicy | None = None,
    attestation_verifier: Any | None = None,
    active_release_override: tuple[str | None, str | None] | None = None,
) -> RollbackAuthorization:
    """Authorize rolling back ``target_environment`` to a previous valid release.

    Does NOT execute a live deployment rollback and does NOT mutate historical receipts.
    """
    if not confirm:
        raise AuthorizationError(
            "Explicit confirmation (confirm=True / --confirm) is required for rollback."
        )

    cleaned_reason = reason.strip()
    if not cleaned_reason:
        raise AuthorizationError("Rollback reason cannot be empty.")

    active_policy = policy or AuthorizationPolicy()
    safe_env = _validate_identifier(target_environment, field_name="target_environment")
    if safe_env not in active_policy.allowed_environments:
        raise AuthorizationError(
            f"Target environment {safe_env!r} is not allowed by AuthorizationPolicy.",
            details={"environment": safe_env},
        )

    req, app_actor, exec_actor, solo_mode, sod = _resolve_actors(
        requested_by=requested_by,
        approved_by=approved_by,
        executed_by=executed_by,
        policy=active_policy,
    )

    safe_target_id = _validate_identifier(target_release_id, field_name="target_release_id")
    root = releases_root(output_dir)

    with exclusive_file_lock(root / ".releases.lock"):
        target_record = load_release(safe_target_id, output_dir=output_dir)
        if target_record.status == "REVOKED":
            raise AuthorizationError(
                f"Cannot authorize rollback to revoked release '{safe_target_id}'.",
                details={"target_release_id": safe_target_id},
            )
        if target_record.status == "CREATED":
            raise AuthorizationError(
                f"Target release '{safe_target_id}' is unverified (status=CREATED).",
                details={"target_release_id": safe_target_id},
            )

        ver_result = verify_release_receipt(
            safe_target_id,
            output_dir=output_dir,
            candidate_dir=candidate_dir,
            keys_dir=keys_dir,
            trust_policy=trust_policy,
            attestation_verifier=attestation_verifier,
        )
        if ver_result.status != "VALID":
            raise AuthorizationError(
                f"Target release '{safe_target_id}' failed receipt verification "
                f"({ver_result.status}); rollback denied.",
                details={"target_release_id": safe_target_id, "status": ver_result.status},
            )

        if active_release_override is not None:
            current_active_id, prev_promo_id = active_release_override
        else:
            env_info = get_active_release(safe_env, output_dir=output_dir)
            current_active_id = env_info.get("active_release_id") if env_info else None
            prev_promo_id = env_info.get("promotion_id") if env_info else None

        if current_active_id == safe_target_id:
            raise AuthorizationError(
                f"Target release '{safe_target_id}' is already active in '{safe_env}'.",
                details={"target_release_id": safe_target_id, "environment": safe_env},
            )

        if current_active_id is not None:
            current_record = load_release(current_active_id, output_dir=output_dir)
            if current_record.model_metadata.name != target_record.model_metadata.name:
                raise AuthorizationError(
                    f"Model compatibility mismatch: active model is "
                    f"{current_record.model_metadata.name!r}, target is "
                    f"{target_record.model_metadata.name!r}.",
                    details={
                        "active_model": current_record.model_metadata.name,
                        "target_model": target_record.model_metadata.name,
                    },
                )

        rollbacks_dir = root / "rollbacks"
        if rollbacks_dir.is_dir():
            for rb_file in rollbacks_dir.glob("*.json"):
                existing_rb = RollbackAuthorization.model_validate_json(
                    rb_file.read_text(encoding="utf-8")
                )
                if (
                    existing_rb.target_environment == safe_env
                    and existing_rb.target_release_id == safe_target_id
                    and existing_rb.current_active_release_id == current_active_id
                    and existing_rb.decision == "APPROVED"
                ):
                    raise AuthorizationError(
                        f"Duplicate rollback authorization already exists for "
                        f"'{safe_target_id}' in '{safe_env}' "
                        f"(rollback_id={existing_rb.rollback_id}).",
                        details={"existing_rollback_id": existing_rb.rollback_id},
                    )

        rb_id = f"rb-{safe_env}-{uuid.uuid4().hex[:10]}"
        rb_obj = RollbackAuthorization(
            rollback_id=rb_id,
            target_environment=safe_env,
            current_active_release_id=current_active_id,
            target_release_id=safe_target_id,
            target_release_receipt_sha256=target_record.receipt_sha256,
            previous_promotion_id=prev_promo_id,
            requested_by=req,
            approved_by=app_actor,
            executed_by=exec_actor,
            solo_mode=solo_mode,
            separation_of_duties_enforced=sod,
            decision="APPROVED",
            reason=cleaned_reason,
            authorized_at=datetime.now(tz=UTC).isoformat(),
        )
        serialized = json.dumps(rb_obj.model_dump(mode="python"), indent=2, sort_keys=True)
        atomic_write_text(rollbacks_dir / f"{rb_id}.json", serialized)
        rb_sha = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
        atomic_write_text(rollbacks_dir / f"{rb_id}.sha256", f"{rb_sha}\n")

    return rb_obj


def load_rollback_authorization(
    rollback_id: str,
    *,
    output_dir: Path | str | None = None,
) -> RollbackAuthorization:
    """Load a stored ``RollbackAuthorization`` record by ``rollback_id``."""
    safe_id = _validate_identifier(rollback_id, field_name="rollback_id")
    rb_file = releases_root(output_dir) / "rollbacks" / f"{safe_id}.json"
    if not rb_file.is_file():
        raise ReleaseError(
            f"Rollback authorization not found: {safe_id}",
            details={"rollback_id": safe_id},
        )
    return RollbackAuthorization.model_validate_json(rb_file.read_text(encoding="utf-8"))
