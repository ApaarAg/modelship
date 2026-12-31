"""External artifact attestation abstraction and GitHub CLI verifier."""

import json
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict

from modelship.hashing import hash_file
from modelship.receipts.models import (
    AttestationEvidence,
    ReceiptVerificationStatus,
    TrustPolicy,
    VerificationDetail,
)
from modelship.receipts.store import atomic_write_text


class AttestationPolicy(BaseModel):
    """Policy governing external provenance attestation verification."""

    model_config = ConfigDict(extra="forbid")

    required: bool = False
    expected_repository: str | None = None
    expected_owner: str | None = None
    expected_workflow: str | None = None
    bundle_path: Path | None = None
    custom_trusted_root: Path | None = None
    source_ref: str | None = None


class AttestationProvider(Protocol):
    """Protocol for external artifact attestation verifiers."""

    provider_name: str

    def verify_subject(
        self,
        *,
        subject_path: Path,
        subject_sha256: str,
        policy: AttestationPolicy,
    ) -> AttestationEvidence:
        """Verify provenance attestation for ``subject_path`` against ``policy``."""


def _normalize_repo_slug(repo_value: str) -> str:
    cleaned = repo_value.strip().rstrip("/")
    for prefix in ("https://github.com/", "http://github.com/", "github.com/"):
        if cleaned.lower().startswith(prefix):
            cleaned = cleaned[len(prefix) :]
            break
    return cleaned.strip("/").lower()


def _workflow_matches(
    expected: str,
    actual_ref: str,
    *,
    expected_repository: str | None = None,
    expected_owner: str | None = None,
) -> bool:
    exp = expected.strip().lstrip("/").lower()
    raw = actual_ref.strip().lower()
    ref_no_tag = raw.split("@", 1)[0].strip("/")
    if not exp or not ref_no_tag:
        return False

    norm_repo = _normalize_repo_slug(expected_repository) if expected_repository else None
    norm_owner = expected_owner.strip().lower() if expected_owner else None

    if "/.github/workflows/" in exp:
        return ref_no_tag == exp

    if exp.startswith(".github/workflows/"):
        if ref_no_tag.startswith(".github/workflows/"):
            return ref_no_tag == exp
        if norm_repo:
            return ref_no_tag == f"{norm_repo}/{exp}"
        parts = ref_no_tag.split("/")
        if len(parts) < 4 or "/".join(parts[2:]) != exp:
            return False
        if norm_owner:
            return parts[0] == norm_owner
        return True

    # Short workflow filename or relative name must resolve strictly inside /.github/workflows/<exp>
    if "/.github/workflows/" not in ref_no_tag:
        return False
    repo_part, wf_part = ref_no_tag.split("/.github/workflows/", 1)
    if wf_part != exp:
        return False
    if norm_repo and _normalize_repo_slug(repo_part) != norm_repo:
        return False
    return not (norm_owner and _normalize_repo_slug(repo_part).split("/", 1)[0] != norm_owner)


def _parse_gh_attestation_json(
    payload: Any,
    *,
    expected_sha256: str,
    policy: AttestationPolicy,
) -> tuple[bool, str | None, str | None, str]:
    """Validate parsed ``gh attestation verify --format json`` output."""
    if not isinstance(payload, list) or not payload:
        return False, None, None, "Attestation response contained no verified entries."

    for entry in payload:
        vr = entry.get("verificationResult", {}) if isinstance(entry, dict) else {}
        statement = vr.get("statement", {})
        subjects = statement.get("subject", [])
        subject_digests = {
            str(s.get("digest", {}).get("sha256", "")).lower()
            for s in subjects
            if isinstance(s, dict)
        }
        if expected_sha256.lower() not in subject_digests:
            continue

        cert = vr.get("signature", {}).get("certificate", {})
        cert_repo = cert.get("sourceRepositoryURI") or cert.get("repository")
        cert_owner = cert.get("sourceRepositoryOwnerURI") or cert.get("repositoryOwner")
        cert_workflow = cert.get("workflowRef") or cert.get("jobWorkflowRef")

        if policy.expected_repository and (
            not cert_repo
            or _normalize_repo_slug(str(cert_repo))
            != _normalize_repo_slug(policy.expected_repository)
        ):
            return (
                False,
                str(cert_repo) if cert_repo else None,
                str(cert_workflow) if cert_workflow else None,
                f"Attestation repository mismatch: expected '{policy.expected_repository}', "
                f"got '{cert_repo}'.",
            )

        if policy.expected_owner:
            resolved_owner = (
                _normalize_repo_slug(str(cert_owner))
                if cert_owner
                else (_normalize_repo_slug(str(cert_repo)).split("/", 1)[0] if cert_repo else "")
            )
            if not resolved_owner or resolved_owner != policy.expected_owner.strip().lower():
                return (
                    False,
                    str(cert_repo) if cert_repo else None,
                    str(cert_workflow) if cert_workflow else None,
                    f"Attestation owner mismatch: expected '{policy.expected_owner}', "
                    f"got '{resolved_owner or None}'.",
                )

        if policy.expected_workflow and (
            not cert_workflow
            or not _workflow_matches(
                policy.expected_workflow,
                str(cert_workflow),
                expected_repository=policy.expected_repository,
                expected_owner=policy.expected_owner,
            )
        ):
            return (
                False,
                str(cert_repo) if cert_repo else None,
                str(cert_workflow) if cert_workflow else None,
                f"Attestation workflow mismatch: expected '{policy.expected_workflow}', "
                f"got '{cert_workflow}'.",
            )

        return (
            True,
            str(cert_repo) if cert_repo else policy.expected_repository,
            str(cert_workflow) if cert_workflow else policy.expected_workflow,
            "GitHub artifact attestation verified.",
        )

    return (
        False,
        None,
        None,
        f"Attestation subject digest {expected_sha256} did not match any verified subject.",
    )


class GitHubCLIAttestationProvider:
    """Verify GitHub Artifact Attestations via ``gh attestation verify``."""

    provider_name: str = "github-cli"

    def verify_subject(
        self,
        *,
        subject_path: Path,
        subject_sha256: str,
        policy: AttestationPolicy,
    ) -> AttestationEvidence:
        now = datetime.now(tz=UTC).isoformat()

        if not subject_path.is_file():
            return AttestationEvidence(
                provider=self.provider_name,
                status="INVALID" if policy.required else "INCOMPLETE",
                subject_sha256=subject_sha256,
                repository=policy.expected_repository,
                workflow=policy.expected_workflow,
                bundle_path=str(policy.bundle_path) if policy.bundle_path else None,
                verified_at=now,
                message=f"Attestation subject file missing: {subject_path}",
            )

        actual_sha = hash_file(subject_path)
        if actual_sha != subject_sha256.lower():
            return AttestationEvidence(
                provider=self.provider_name,
                status="INVALID",
                subject_sha256=subject_sha256,
                repository=policy.expected_repository,
                workflow=policy.expected_workflow,
                bundle_path=str(policy.bundle_path) if policy.bundle_path else None,
                verified_at=now,
                message=(
                    f"Subject file digest {actual_sha} disagrees with expected {subject_sha256}."
                ),
            )

        gh_bin = shutil.which("gh")
        if gh_bin is None:
            status: ReceiptVerificationStatus = "INVALID" if policy.required else "INCOMPLETE"
            return AttestationEvidence(
                provider=self.provider_name,
                status=status,
                subject_sha256=subject_sha256,
                repository=policy.expected_repository,
                workflow=policy.expected_workflow,
                bundle_path=str(policy.bundle_path) if policy.bundle_path else None,
                verified_at=now,
                message="GitHub CLI ('gh') is not available for attestation verification.",
            )

        if not policy.expected_repository and not policy.expected_owner:
            status = "INVALID" if policy.required else "INCOMPLETE"
            return AttestationEvidence(
                provider=self.provider_name,
                status=status,
                subject_sha256=subject_sha256,
                verified_at=now,
                message="Attestation policy must specify expected_repository or expected_owner.",
            )

        cmd = [gh_bin, "attestation", "verify", str(subject_path), "--format", "json"]
        if policy.expected_repository:
            cmd.extend(["--repo", policy.expected_repository])
        elif policy.expected_owner:
            cmd.extend(["--owner", policy.expected_owner])
        if policy.expected_workflow:
            cmd.extend(["--signer-workflow", policy.expected_workflow])
        if policy.bundle_path is not None:
            cmd.extend(["--bundle", str(policy.bundle_path)])
        if policy.custom_trusted_root is not None:
            cmd.extend(["--custom-trusted-root", str(policy.custom_trusted_root)])
        if policy.source_ref:
            cmd.extend(["--source-ref", policy.source_ref])

        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            err_msg = (proc.stderr or proc.stdout or "gh attestation verify failed").strip()
            unavailable_hints = ("not logged into", "network", "timed out", "could not resolve")
            is_unavailable = any(hint in err_msg.lower() for hint in unavailable_hints)
            fail_status: ReceiptVerificationStatus = (
                "INVALID" if (policy.required or not is_unavailable) else "INCOMPLETE"
            )
            return AttestationEvidence(
                provider=self.provider_name,
                status=fail_status,
                subject_sha256=subject_sha256,
                repository=policy.expected_repository,
                workflow=policy.expected_workflow,
                bundle_path=str(policy.bundle_path) if policy.bundle_path else None,
                verified_at=now,
                message=f"GitHub attestation verification failed: {err_msg}",
            )

        try:
            parsed = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            return AttestationEvidence(
                provider=self.provider_name,
                status="INVALID",
                subject_sha256=subject_sha256,
                repository=policy.expected_repository,
                workflow=policy.expected_workflow,
                verified_at=now,
                message=f"Failed to parse gh attestation JSON output: {exc}",
            )

        ok, cert_repo, cert_wf, detail = _parse_gh_attestation_json(
            parsed,
            expected_sha256=subject_sha256,
            policy=policy,
        )
        return AttestationEvidence(
            provider=self.provider_name,
            status="VALID" if ok else "INVALID",
            subject_sha256=subject_sha256,
            repository=cert_repo,
            workflow=cert_wf,
            bundle_path=str(policy.bundle_path) if policy.bundle_path else None,
            verified_at=now,
            message=detail,
        )


def save_attestation_evidence(release_dir: Path, evidence: AttestationEvidence) -> Path:
    """Persist ``attestation.json`` atomically in ``release_dir``."""
    out = release_dir / "attestation.json"
    atomic_write_text(
        out,
        json.dumps(evidence.model_dump(mode="python"), indent=2, sort_keys=True),
    )
    return out


def check_attestation_for_verification(
    *,
    receipt_path: Path,
    receipt_sha256: str,
    artifact_sha256: str,
    att_path: Path,
    trust_policy: TrustPolicy | None,
    provider: AttestationProvider | None,
) -> tuple[VerificationDetail, ReceiptVerificationStatus]:
    """Verify external attestation evidence during ``verify_release_receipt``."""
    policy_obj = trust_policy or TrustPolicy()
    att_policy = AttestationPolicy(
        required=policy_obj.require_attestation,
        expected_repository=policy_obj.attestation_repo,
        expected_owner=policy_obj.attestation_owner,
        expected_workflow=policy_obj.attestation_workflow,
    )

    if provider is not None:
        evidence = provider.verify_subject(
            subject_path=receipt_path,
            subject_sha256=receipt_sha256,
            policy=att_policy,
        )
        return (
            VerificationDetail(
                check_id="external_attestation",
                status=evidence.status,
                expected=f"{att_policy.expected_repository or 'any'} ({receipt_sha256[:12]})",
                actual=evidence.subject_sha256,
                message=evidence.message,
            ),
            evidence.status,
        )

    if not att_path.is_file():
        status: ReceiptVerificationStatus = (
            "INVALID" if policy_obj.require_attestation else "INCOMPLETE"
        )
        return (
            VerificationDetail(
                check_id="external_attestation",
                status=status,
                expected="attestation.json",
                actual="missing",
                message="External attestation evidence (attestation.json) is missing.",
            ),
            status,
        )

    try:
        evidence = AttestationEvidence.model_validate_json(att_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return (
            VerificationDetail(
                check_id="external_attestation",
                status="INVALID",
                expected="valid AttestationEvidence JSON",
                actual=None,
                message=f"Malformed attestation.json: {exc}",
            ),
            "INVALID",
        )

    if evidence.bundle_path:
        bundle = Path(evidence.bundle_path)
        if not bundle.is_file():
            return (
                VerificationDetail(
                    check_id="external_attestation",
                    status="INVALID",
                    expected="existing offline Sigstore bundle",
                    actual=str(bundle),
                    message="Referenced attestation Sigstore bundle file does not exist.",
                ),
                "INVALID",
            )
        live_ev = GitHubCLIAttestationProvider().verify_subject(
            subject_path=receipt_path,
            subject_sha256=receipt_sha256,
            policy=att_policy.model_copy(update={"bundle_path": bundle}),
        )
        return (
            VerificationDetail(
                check_id="external_attestation",
                status=live_ev.status,
                expected=f"{att_policy.expected_repository or 'any'} ({receipt_sha256[:12]})",
                actual=live_ev.subject_sha256,
                message=live_ev.message,
            ),
            live_ev.status,
        )

    if policy_obj.require_attestation or not policy_obj.allow_cached_attestation:
        return (
            VerificationDetail(
                check_id="external_attestation",
                status="INVALID",
                expected="live provider or verified offline Sigstore bundle",
                actual="unverified cached attestation.json",
                message=(
                    "Unverified local attestation.json cannot satisfy strict attestation "
                    "requirements without an AttestationProvider or signed bundle."
                ),
            ),
            "INVALID",
        )

    if evidence.subject_sha256.lower() != receipt_sha256.lower():
        return (
            VerificationDetail(
                check_id="external_attestation",
                status="INVALID",
                expected=receipt_sha256,
                actual=evidence.subject_sha256,
                message="Attestation subject_sha256 does not match receipt digest.",
            ),
            "INVALID",
        )

    if policy_obj.attestation_repo and (
        not evidence.repository
        or _normalize_repo_slug(evidence.repository)
        != _normalize_repo_slug(policy_obj.attestation_repo)
    ):
        return (
            VerificationDetail(
                check_id="external_attestation",
                status="INVALID",
                expected=policy_obj.attestation_repo,
                actual=evidence.repository,
                message="Attestation repository does not match TrustPolicy.",
            ),
            "INVALID",
        )

    if policy_obj.attestation_owner:
        ev_owner = (
            _normalize_repo_slug(evidence.repository).split("/", 1)[0]
            if evidence.repository and "/" in _normalize_repo_slug(evidence.repository)
            else ""
        )
        if not ev_owner or ev_owner != policy_obj.attestation_owner.strip().lower():
            return (
                VerificationDetail(
                    check_id="external_attestation",
                    status="INVALID",
                    expected=policy_obj.attestation_owner,
                    actual=ev_owner or None,
                    message="Attestation owner does not match TrustPolicy.",
                ),
                "INVALID",
            )

    if policy_obj.attestation_workflow and (
        not evidence.workflow
        or not _workflow_matches(
            policy_obj.attestation_workflow,
            evidence.workflow,
            expected_repository=policy_obj.attestation_repo,
            expected_owner=policy_obj.attestation_owner,
        )
    ):
        return (
            VerificationDetail(
                check_id="external_attestation",
                status="INVALID",
                expected=policy_obj.attestation_workflow,
                actual=evidence.workflow,
                message="Attestation workflow does not match TrustPolicy.",
            ),
            "INVALID",
        )

    if evidence.status != "VALID":
        eff_status: ReceiptVerificationStatus = (
            "INVALID" if policy_obj.require_attestation else evidence.status
        )
        return (
            VerificationDetail(
                check_id="external_attestation",
                status=eff_status,
                expected="VALID",
                actual=evidence.status,
                message=evidence.message,
            ),
            eff_status,
        )

    return (
        VerificationDetail(
            check_id="external_attestation",
            status="VALID",
            expected=receipt_sha256,
            actual=evidence.subject_sha256,
            message=evidence.message,
        ),
        "VALID",
    )
