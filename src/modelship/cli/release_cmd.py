"""CLI subcommands for release engineering, receipts, keys, promotion, and rollback."""

import json
import sys
from pathlib import Path
from typing import Annotated

import typer

from modelship.exceptions import ModelShipError
from modelship.receipts.attestations import GitHubCLIAttestationProvider
from modelship.receipts.authorization import (
    activate_release,
    authorize_promotion,
    authorize_rollback,
    load_rollback_authorization,
)
from modelship.receipts.lifecycle import (
    compute_receipt_sha256,
    create_release,
    get_active_release,
    list_releases,
    load_release,
    load_release_receipt,
    revoke_release,
    verify_release,
)
from modelship.receipts.models import AuthorizationPolicy, TrustPolicy
from modelship.receipts.signing import (
    default_keys_dir,
    default_trust_policy_path,
    generate_signing_keypair,
    list_keys,
    load_trust_policy,
    set_key_status,
    sign_receipt,
    trust_public_key,
    verify_keypair_integrity,
)

release_app = typer.Typer(
    name="release",
    help="Create, verify, sign, promote, activate, and authorize rollbacks for model releases.",
    no_args_is_help=True,
)
keys_app = typer.Typer(
    name="keys",
    help="Manage local Ed25519 signing keys and TrustPolicy.",
    no_args_is_help=True,
)
rollback_app = typer.Typer(
    name="rollback",
    help="Authorize and inspect release rollbacks.",
    no_args_is_help=True,
)
release_app.add_typer(keys_app, name="keys")
release_app.add_typer(rollback_app, name="rollback")


def _resolve_trust_policy(
    trust_policy_path: Path | None,
    *,
    require_signature: bool = False,
    require_attestation: bool = False,
    verify_attestation: bool = False,
) -> tuple[TrustPolicy, GitHubCLIAttestationProvider | None]:
    policy = load_trust_policy(trust_policy_path=trust_policy_path)
    updates: dict[str, bool] = {}
    if require_signature:
        updates["require_signature"] = True
    if require_attestation:
        updates["require_attestation"] = True
    if verify_attestation:
        updates["allow_cached_attestation"] = False
    if updates:
        policy = policy.model_copy(update=updates)
    verifier = GitHubCLIAttestationProvider() if verify_attestation else None
    return policy, verifier


def _resolve_confirmation(confirm: bool, prompt_text: str) -> bool:
    if confirm:
        return True
    if sys.stdin is not None and sys.stdin.isatty():
        return typer.confirm(prompt_text, default=False)
    return False


@release_app.command("create")
def create_release_cmd(
    candidate_path: Annotated[
        Path,
        typer.Argument(help="Path to the verified and gate-passed candidate directory."),
    ],
    version: Annotated[
        str | None,
        typer.Option(
            "--version", help="Release semantic/string version (defaults to model version)."
        ),
    ] = None,
    release_id: Annotated[
        str | None,
        typer.Option("--release-id", help="Explicit unique release identifier."),
    ] = None,
    output_dir: Annotated[
        Path | None,
        typer.Option("--output-dir", help="Root releases directory override."),
    ] = None,
    previous_release_id: Annotated[
        str | None,
        typer.Option("--previous-release-id", help="Optional lineage link to previous release_id."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print structured JSON output."),
    ] = False,
) -> None:
    """Create an immutable release record and canonical receipt from a PASS candidate."""
    try:
        record = create_release(
            candidate_path,
            release_version=version,
            release_id=release_id,
            output_dir=output_dir,
            previous_release_id=previous_release_id,
        )
    except ModelShipError as exc:
        typer.echo(f"Release creation failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(json.dumps(record.model_dump(mode="python"), indent=2, sort_keys=True))
    else:
        typer.echo(
            f"Release created: {record.release_id} (version={record.release_version}, "
            f"status={record.status}, receipt_sha256={record.receipt_sha256})"
        )


@release_app.command("list")
def list_releases_cmd(
    output_dir: Annotated[
        Path | None,
        typer.Option("--output-dir", help="Root releases directory override."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print structured JSON output."),
    ] = False,
) -> None:
    """List all ModelShip releases."""
    try:
        records = list_releases(output_dir=output_dir)
    except ModelShipError as exc:
        typer.echo(f"Failed to list releases: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(
            json.dumps([r.model_dump(mode="python") for r in records], indent=2, sort_keys=True)
        )
        return

    if not records:
        typer.echo("No releases found.")
        return

    for r in records:
        typer.echo(
            f"{r.release_id} | version={r.release_version} | status={r.status} | "
            f"candidate={r.candidate_id} | receipt_sha256={r.receipt_sha256[:12]}..."
        )


@release_app.command("show")
def show_release_cmd(
    release_id: Annotated[str, typer.Argument(help="Release identifier to inspect.")],
    output_dir: Annotated[
        Path | None,
        typer.Option("--output-dir", help="Root releases directory override."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print full ReleaseRecord JSON."),
    ] = False,
) -> None:
    """Display release metadata and lifecycle state."""
    try:
        record = load_release(release_id, output_dir=output_dir)
    except ModelShipError as exc:
        typer.echo(f"Failed to load release: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(json.dumps(record.model_dump(mode="python"), indent=2, sort_keys=True))
    else:
        typer.echo(f"Release ID:       {record.release_id}")
        typer.echo(f"Version:          {record.release_version}")
        typer.echo(f"Status:           {record.status}")
        typer.echo(f"Candidate ID:     {record.candidate_id}")
        typer.echo(
            f"Model:            {record.model_metadata.name} "
            f"({record.model_metadata.framework}/{record.model_metadata.task})"
        )
        typer.echo(f"Gate Decision:    {record.gate_decision}")
        typer.echo(f"Receipt SHA-256:  {record.receipt_sha256}")
        typer.echo(f"Previous Release: {record.previous_release_id or 'none'}")
        typer.echo(f"Created At:       {record.created_at}")


@release_app.command("receipt")
def show_receipt_cmd(
    release_id: Annotated[str, typer.Argument(help="Release identifier.")],
    output_dir: Annotated[
        Path | None,
        typer.Option("--output-dir", help="Root releases directory override."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print canonical receipt JSON."),
    ] = False,
) -> None:
    """Inspect a release's immutable canonical receipt and SHA-256 digest."""
    try:
        receipt = load_release_receipt(release_id, output_dir=output_dir)
        digest = compute_receipt_sha256(receipt)
    except ModelShipError as exc:
        typer.echo(f"Failed to load receipt: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(receipt.to_canonical_json())
    else:
        typer.echo(f"Release ID:       {receipt.release_id}")
        typer.echo(f"Receipt SHA-256:  {digest}")
        typer.echo(f"Candidate ID:     {receipt.candidate_id}")
        typer.echo(f"Artifact SHA-256: {receipt.artifact_sha256}")
        typer.echo(f"Gate Decision:    {receipt.gate_decision}")
        typer.echo(receipt.to_canonical_json())


@release_app.command("sign")
def sign_receipt_cmd(
    release_id: Annotated[str, typer.Argument(help="Release identifier whose receipt to sign.")],
    key_id: Annotated[str, typer.Option("--key-id", help="Signing key identifier.")],
    keys_dir: Annotated[
        Path | None,
        typer.Option("--keys-dir", help="Keys directory override."),
    ] = None,
    output_dir: Annotated[
        Path | None,
        typer.Option("--output-dir", help="Root releases directory override."),
    ] = None,
    signer_mode: Annotated[
        str,
        typer.Option("--signer-mode", help="Signer mode ('local' or 'ci')."),
    ] = "local",
    trust_policy_path: Annotated[
        Path | None,
        typer.Option("--trust-policy", help="Optional TrustPolicy JSON path."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print SignatureEnvelope JSON."),
    ] = False,
) -> None:
    """Sign a release's canonical receipt using a local Ed25519 signing key."""
    try:
        effective_trust_policy = trust_policy_path
        if effective_trust_policy is None:
            candidate_tp = default_trust_policy_path(None)
            if candidate_tp.is_file():
                effective_trust_policy = candidate_tp
        envelope = sign_receipt(
            release_id,
            key_id=key_id,
            keys_dir=keys_dir,
            output_dir=output_dir,
            signer_mode=signer_mode,
            trust_policy_path=effective_trust_policy,
        )
    except ModelShipError as exc:
        typer.echo(f"Signing failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(json.dumps(envelope.model_dump(mode="python"), indent=2, sort_keys=True))
    else:
        typer.echo(
            f"Signed release '{release_id}' with key '{envelope.key_id}' "
            f"(mode={envelope.signer_mode}, receipt_sha256={envelope.receipt_sha256})"
        )


@release_app.command("verify")
def verify_release_cmd(
    release_id: Annotated[str, typer.Argument(help="Release identifier to verify.")],
    output_dir: Annotated[
        Path | None,
        typer.Option("--output-dir", help="Root releases directory override."),
    ] = None,
    candidate_dir: Annotated[
        Path | None,
        typer.Option("--candidate-dir", help="Optional override candidate directory path."),
    ] = None,
    keys_dir: Annotated[
        Path | None,
        typer.Option("--keys-dir", help="Optional keys directory for public key lookup."),
    ] = None,
    trust_policy_path: Annotated[
        Path | None,
        typer.Option("--trust-policy", help="Optional TrustPolicy JSON path."),
    ] = None,
    require_signature: Annotated[
        bool,
        typer.Option("--require-signature", help="Require a valid trusted signature."),
    ] = False,
    require_attestation: Annotated[
        bool,
        typer.Option("--require-attestation", help="Require GitHub artifact attestation policy."),
    ] = False,
    verify_attestation: Annotated[
        bool,
        typer.Option(
            "--verify-attestation",
            help="Run live GitHub CLI attestation verification instead of cached summaries.",
        ),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print structured verification JSON."),
    ] = False,
) -> None:
    """Independently verify a release receipt, its artifacts, and signature/attestation."""
    try:
        policy, att_verifier = _resolve_trust_policy(
            trust_policy_path,
            require_signature=require_signature,
            require_attestation=require_attestation,
            verify_attestation=verify_attestation,
        )
        record, result = verify_release(
            release_id,
            output_dir=output_dir,
            candidate_dir=candidate_dir,
            keys_dir=keys_dir,
            trust_policy=policy,
            attestation_verifier=att_verifier,
        )
    except ModelShipError as exc:
        typer.echo(f"Verification error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        payload = {
            "release": record.model_dump(mode="python"),
            "verification": result.model_dump(mode="python"),
        }
        typer.echo(json.dumps(payload, indent=2, sort_keys=True))
    else:
        typer.echo(
            f"Verification {result.status} for release '{release_id}' "
            f"(release_status={record.status}, sig_valid={result.signature_valid}, "
            f"sig_trusted={result.signature_trusted})"
        )
        for check in result.checks:
            typer.echo(f"  [{check.status}] {check.check_id}: {check.message}")

    if result.status != "VALID":
        raise typer.Exit(code=1)


@release_app.command("activate")
def activate_release_cmd(
    release_id: Annotated[str, typer.Argument(help="VERIFIED release ID to activate.")],
    environment: Annotated[
        str,
        typer.Option("--environment", help="Target environment (e.g. staging or production)."),
    ] = "staging",
    confirm: Annotated[
        bool,
        typer.Option("--confirm", help="Explicit operator confirmation to activate."),
    ] = False,
    output_dir: Annotated[
        Path | None,
        typer.Option("--output-dir", help="Root releases directory override."),
    ] = None,
    candidate_dir: Annotated[
        Path | None,
        typer.Option("--candidate-dir", help="Optional override candidate directory path."),
    ] = None,
    keys_dir: Annotated[
        Path | None,
        typer.Option("--keys-dir", help="Optional keys directory for signature check."),
    ] = None,
    trust_policy_path: Annotated[
        Path | None,
        typer.Option("--trust-policy", help="Optional TrustPolicy JSON path."),
    ] = None,
    require_signature: Annotated[
        bool,
        typer.Option("--require-signature", help="Require a valid trusted signature."),
    ] = False,
    require_attestation: Annotated[
        bool,
        typer.Option("--require-attestation", help="Require GitHub artifact attestation policy."),
    ] = False,
    verify_attestation: Annotated[
        bool,
        typer.Option("--verify-attestation", help="Run live GitHub CLI attestation verification."),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print updated ReleaseRecord JSON."),
    ] = False,
) -> None:
    """Activate a verified release for a target environment."""
    confirmed = _resolve_confirmation(
        confirm,
        f"Confirm activating release '{release_id}' in '{environment}'?",
    )
    try:
        policy, att_verifier = _resolve_trust_policy(
            trust_policy_path,
            require_signature=require_signature,
            require_attestation=require_attestation,
            verify_attestation=verify_attestation,
        )
        record = activate_release(
            release_id,
            environment=environment,
            confirm=confirmed,
            output_dir=output_dir,
            candidate_dir=candidate_dir,
            keys_dir=keys_dir,
            trust_policy=policy,
            attestation_verifier=att_verifier,
        )
    except ModelShipError as exc:
        typer.echo(f"Activation failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(json.dumps(record.model_dump(mode="python"), indent=2, sort_keys=True))
    else:
        typer.echo(
            f"Activated release '{record.release_id}' in '{environment}' "
            f"(status={record.status}, previous={record.previous_release_id or 'none'})"
        )


@release_app.command("active")
def active_release_cmd(
    environment: Annotated[
        str,
        typer.Option("--environment", help="Environment pointer to inspect."),
    ] = "staging",
    output_dir: Annotated[
        Path | None,
        typer.Option("--output-dir", help="Root releases directory override."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print active release pointer JSON."),
    ] = False,
) -> None:
    """Show the currently active release for an environment."""
    try:
        info = get_active_release(environment, output_dir=output_dir)
    except ModelShipError as exc:
        typer.echo(f"Failed to query active release: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if info is None:
        if json_output:
            typer.echo("null")
        else:
            typer.echo(f"No active release for environment '{environment}'.")
        raise typer.Exit(code=1)

    if json_output:
        typer.echo(json.dumps(info, indent=2, sort_keys=True))
    else:
        typer.echo(
            f"Active release in '{environment}': {info.get('active_release_id')} "
            f"(version={info.get('release_version')}, updated_at={info.get('updated_at')})"
        )


@release_app.command("promote")
def promote_release_cmd(
    release_id: Annotated[str, typer.Argument(help="Verified release ID to promote.")],
    environment: Annotated[
        str,
        typer.Option("--environment", help="Target environment (e.g. staging or production)."),
    ] = "staging",
    reason: Annotated[
        str,
        typer.Option("--reason", help="Audit justification for promotion."),
    ] = ...,
    requested_by: Annotated[
        str,
        typer.Option("--requested-by", help="Actor requesting promotion."),
    ] = "solo-operator",
    approved_by: Annotated[
        str | None,
        typer.Option("--approved-by", help="Optional approver identity (team mode)."),
    ] = None,
    executed_by: Annotated[
        str | None,
        typer.Option("--executed-by", help="Optional executor identity."),
    ] = None,
    confirm: Annotated[
        bool,
        typer.Option("--confirm", help="Explicit operator confirmation."),
    ] = False,
    activate: Annotated[
        bool,
        typer.Option("--activate/--no-activate", help="Also activate release after authorization."),
    ] = False,
    output_dir: Annotated[
        Path | None,
        typer.Option("--output-dir", help="Root releases directory override."),
    ] = None,
    candidate_dir: Annotated[
        Path | None,
        typer.Option("--candidate-dir", help="Optional override candidate directory path."),
    ] = None,
    keys_dir: Annotated[
        Path | None,
        typer.Option("--keys-dir", help="Optional keys directory for signature verification."),
    ] = None,
    trust_policy_path: Annotated[
        Path | None,
        typer.Option("--trust-policy", help="Optional TrustPolicy JSON path."),
    ] = None,
    require_signature: Annotated[
        bool,
        typer.Option("--require-signature", help="Require a valid trusted signature."),
    ] = False,
    require_attestation: Annotated[
        bool,
        typer.Option("--require-attestation", help="Require GitHub artifact attestation policy."),
    ] = False,
    verify_attestation: Annotated[
        bool,
        typer.Option("--verify-attestation", help="Run live GitHub CLI attestation verification."),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print PromotionAuthorization JSON."),
    ] = False,
) -> None:
    """Create a promotion authorization record (and optionally activate) for a verified release."""
    confirmed = _resolve_confirmation(
        confirm,
        f"Confirm promoting release '{release_id}' to '{environment}'?",
    )
    try:
        policy, att_verifier = _resolve_trust_policy(
            trust_policy_path,
            require_signature=require_signature,
            require_attestation=require_attestation,
            verify_attestation=verify_attestation,
        )
        auth = authorize_promotion(
            release_id,
            target_environment=environment,
            reason=reason,
            requested_by=requested_by,
            approved_by=approved_by,
            executed_by=executed_by,
            confirm=confirmed,
            policy=AuthorizationPolicy(),
            activate=activate,
            output_dir=output_dir,
            candidate_dir=candidate_dir,
            keys_dir=keys_dir,
            trust_policy=policy,
            attestation_verifier=att_verifier,
        )
    except ModelShipError as exc:
        typer.echo(f"Promotion authorization failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(json.dumps(auth.model_dump(mode="python"), indent=2, sort_keys=True))
    else:
        typer.echo(
            f"Promotion {auth.decision}: {auth.promotion_id} "
            f"(release={auth.release_id}, env={auth.target_environment}, "
            f"solo_mode={auth.solo_mode}, activated={activate})"
        )


@release_app.command("revoke")
def revoke_release_cmd(
    release_id: Annotated[str, typer.Argument(help="Release identifier to revoke.")],
    reason: Annotated[
        str,
        typer.Option("--reason", help="Audit justification for revoking the release."),
    ] = ...,
    output_dir: Annotated[
        Path | None,
        typer.Option("--output-dir", help="Root releases directory override."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print updated ReleaseRecord JSON."),
    ] = False,
) -> None:
    """Revoke a release while keeping its historical receipt immutable."""
    try:
        record = revoke_release(release_id, reason=reason, output_dir=output_dir)
    except ModelShipError as exc:
        typer.echo(f"Revocation failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(json.dumps(record.model_dump(mode="python"), indent=2, sort_keys=True))
    else:
        typer.echo(f"Release '{record.release_id}' revoked (reason={record.revoked_reason})")


@rollback_app.command("authorize")
def authorize_rollback_cmd(
    target_release_id: Annotated[str, typer.Argument(help="Target historical release ID.")],
    environment: Annotated[
        str,
        typer.Option("--environment", help="Target environment (e.g. staging or production)."),
    ] = "staging",
    reason: Annotated[
        str,
        typer.Option("--reason", help="Operational incident/reason for rollback."),
    ] = ...,
    requested_by: Annotated[
        str,
        typer.Option("--requested-by", help="Actor requesting rollback."),
    ] = "solo-operator",
    approved_by: Annotated[
        str | None,
        typer.Option("--approved-by", help="Optional approver identity (team mode)."),
    ] = None,
    executed_by: Annotated[
        str | None,
        typer.Option("--executed-by", help="Optional executor identity."),
    ] = None,
    confirm: Annotated[
        bool,
        typer.Option("--confirm", help="Explicit operator confirmation for rollback."),
    ] = False,
    output_dir: Annotated[
        Path | None,
        typer.Option("--output-dir", help="Root releases directory override."),
    ] = None,
    candidate_dir: Annotated[
        Path | None,
        typer.Option("--candidate-dir", help="Optional override candidate directory path."),
    ] = None,
    keys_dir: Annotated[
        Path | None,
        typer.Option("--keys-dir", help="Optional keys directory for signature check."),
    ] = None,
    trust_policy_path: Annotated[
        Path | None,
        typer.Option("--trust-policy", help="Optional TrustPolicy JSON path."),
    ] = None,
    require_signature: Annotated[
        bool,
        typer.Option("--require-signature", help="Require a valid trusted signature."),
    ] = False,
    require_attestation: Annotated[
        bool,
        typer.Option("--require-attestation", help="Require GitHub artifact attestation policy."),
    ] = False,
    verify_attestation: Annotated[
        bool,
        typer.Option("--verify-attestation", help="Run live GitHub CLI attestation verification."),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print RollbackAuthorization JSON."),
    ] = False,
) -> None:
    """Create a durable rollback authorization record without executing live rollback."""
    confirmed = _resolve_confirmation(
        confirm,
        f"Confirm authorizing rollback in '{environment}' to '{target_release_id}'?",
    )
    try:
        policy, att_verifier = _resolve_trust_policy(
            trust_policy_path,
            require_signature=require_signature,
            require_attestation=require_attestation,
            verify_attestation=verify_attestation,
        )
        rb = authorize_rollback(
            target_release_id,
            target_environment=environment,
            reason=reason,
            requested_by=requested_by,
            approved_by=approved_by,
            executed_by=executed_by,
            confirm=confirmed,
            output_dir=output_dir,
            candidate_dir=candidate_dir,
            keys_dir=keys_dir,
            trust_policy=policy,
            attestation_verifier=att_verifier,
        )
    except ModelShipError as exc:
        typer.echo(f"Rollback authorization failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(json.dumps(rb.model_dump(mode="python"), indent=2, sort_keys=True))
    else:
        typer.echo(
            f"Rollback {rb.decision}: {rb.rollback_id} "
            f"(env={rb.target_environment}, target={rb.target_release_id}, "
            f"current_active={rb.current_active_release_id or 'none'})"
        )


@rollback_app.command("show")
def show_rollback_cmd(
    rollback_id: Annotated[str, typer.Argument(help="Rollback authorization identifier.")],
    output_dir: Annotated[
        Path | None,
        typer.Option("--output-dir", help="Root releases directory override."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print RollbackAuthorization JSON."),
    ] = False,
) -> None:
    """Inspect a stored RollbackAuthorization record."""
    try:
        rb = load_rollback_authorization(rollback_id, output_dir=output_dir)
    except ModelShipError as exc:
        typer.echo(f"Failed to load rollback authorization: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(json.dumps(rb.model_dump(mode="python"), indent=2, sort_keys=True))
    else:
        typer.echo(
            f"Rollback {rb.rollback_id}: env={rb.target_environment}, "
            f"target={rb.target_release_id}, decision={rb.decision}, reason={rb.reason}"
        )


@keys_app.command("generate")
def generate_key_cmd(
    key_id: Annotated[str, typer.Argument(help="Unique signing key identifier.")],
    keys_dir: Annotated[
        Path | None,
        typer.Option("--keys-dir", help="Keys directory override."),
    ] = None,
    trust_policy_path: Annotated[
        Path | None,
        typer.Option("--trust-policy", help="TrustPolicy JSON path override."),
    ] = None,
    trust: Annotated[
        bool,
        typer.Option("--trust/--no-trust", help="Immediately trust public key in TrustPolicy."),
    ] = False,
    note: Annotated[
        str | None,
        typer.Option("--note", help="Optional descriptive note for key metadata."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print KeyMetadata JSON (never prints private key)."),
    ] = False,
) -> None:
    """Generate a local Ed25519 keypair (never outputs private key material)."""
    try:
        meta = generate_signing_keypair(
            key_id,
            keys_dir=keys_dir,
            trust_policy_path=trust_policy_path,
            trust_key=trust,
            note=note,
        )
    except ModelShipError as exc:
        typer.echo(f"Key generation failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(json.dumps(meta.model_dump(mode="python"), indent=2, sort_keys=True))
    else:
        typer.echo(
            f"Generated Ed25519 key '{meta.key_id}' "
            f"(public_key_sha256={meta.public_key_sha256[:16]}..., trusted={trust})"
        )


@keys_app.command("list")
def list_keys_cmd(
    keys_dir: Annotated[
        Path | None,
        typer.Option("--keys-dir", help="Keys directory override."),
    ] = None,
    trust_policy_path: Annotated[
        Path | None,
        typer.Option("--trust-policy", help="TrustPolicy JSON path override."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print KeyMetadata list JSON."),
    ] = False,
) -> None:
    """List local signing keys and whether each is currently trusted."""
    try:
        keys = list_keys(keys_dir=keys_dir)
        policy = load_trust_policy(trust_policy_path=trust_policy_path)
    except ModelShipError as exc:
        typer.echo(f"Failed to list keys: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        payload = [
            {
                **k.model_dump(mode="python"),
                "trusted": (
                    k.key_id in policy.trusted_keys
                    and policy.trusted_keys[k.key_id].status == "active"
                ),
            }
            for k in keys
        ]
        typer.echo(json.dumps(payload, indent=2, sort_keys=True))
        return

    if not keys:
        typer.echo("No signing keys found.")
        return

    for k in keys:
        trusted = (
            k.key_id in policy.trusted_keys and policy.trusted_keys[k.key_id].status == "active"
        )
        typer.echo(
            f"{k.key_id} | status={k.status} | trusted={trusted} | "
            f"pub_sha256={k.public_key_sha256[:16]}..."
        )


@keys_app.command("verify")
def verify_key_cmd(
    key_id: Annotated[str, typer.Argument(help="Key identifier to verify.")],
    keys_dir: Annotated[
        Path | None,
        typer.Option("--keys-dir", help="Keys directory override."),
    ] = None,
    trust_policy_path: Annotated[
        Path | None,
        typer.Option("--trust-policy", help="TrustPolicy JSON path override."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print key verification summary JSON."),
    ] = False,
) -> None:
    """Verify Ed25519 keypair integrity and TrustPolicy status."""
    try:
        summary = verify_keypair_integrity(
            key_id,
            keys_dir=keys_dir,
            trust_policy_path=trust_policy_path,
        )
    except ModelShipError as exc:
        typer.echo(f"Key verification failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(json.dumps(summary, indent=2, sort_keys=True))
    else:
        typer.echo(
            f"Key '{summary['key_id']}' valid={summary['keypair_valid']} "
            f"trusted={summary['trusted']} (trust_status={summary['trust_status']})"
        )


@keys_app.command("trust")
def trust_key_cmd(
    key_id: Annotated[str, typer.Argument(help="Key identifier to trust in TrustPolicy.")],
    keys_dir: Annotated[
        Path | None,
        typer.Option("--keys-dir", help="Keys directory override."),
    ] = None,
    trust_policy_path: Annotated[
        Path | None,
        typer.Option("--trust-policy", help="TrustPolicy JSON path override."),
    ] = None,
) -> None:
    """Add or re-activate a public key in TrustPolicy."""
    try:
        root = default_keys_dir(keys_dir)
        keys = {k.key_id: k for k in list_keys(keys_dir=root)}
        if key_id not in keys:
            typer.echo(f"Key metadata not found for '{key_id}' in {root}.", err=True)
            raise typer.Exit(code=1)
        trust_public_key(keys[key_id], trust_policy_path=trust_policy_path)
    except ModelShipError as exc:
        typer.echo(f"Failed to trust key: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(f"Public key '{key_id}' is now trusted in TrustPolicy.")


@keys_app.command("revoke")
def revoke_key_cmd(
    key_id: Annotated[str, typer.Argument(help="Key identifier to retire or revoke.")],
    status: Annotated[
        str,
        typer.Option("--status", help="New key status ('revoked' or 'retired')."),
    ] = "revoked",
    keys_dir: Annotated[
        Path | None,
        typer.Option("--keys-dir", help="Keys directory override."),
    ] = None,
    trust_policy_path: Annotated[
        Path | None,
        typer.Option("--trust-policy", help="TrustPolicy JSON path override."),
    ] = None,
) -> None:
    """Revoke or retire a signing key in TrustPolicy and local key metadata."""
    try:
        set_key_status(
            key_id,
            status,
            keys_dir=keys_dir,
            trust_policy_path=trust_policy_path,
        )
    except ModelShipError as exc:
        typer.echo(f"Failed to update key status: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(f"Key '{key_id}' updated to status='{status}'.")
