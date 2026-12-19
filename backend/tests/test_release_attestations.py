"""Tests for Stage 4 GitHub artifact attestation verification and policy enforcement."""

import json
import subprocess
from pathlib import Path

import pytest

from modelship.receipts.attestations import (
    AttestationPolicy,
    GitHubCLIAttestationProvider,
    save_attestation_evidence,
)
from modelship.receipts.lifecycle import create_release
from modelship.receipts.models import AttestationEvidence, TrustPolicy
from modelship.receipts.verification import verify_release_receipt
from tests.test_release_creation import _make_evaluated_candidate


def test_github_cli_attestation_provider_parses_valid_and_mismatched_outputs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cand_dir = _make_evaluated_candidate(tmp_path)
    releases_dir = tmp_path / "releases"
    rec = create_release(cand_dir, release_version="1.0.0", output_dir=releases_dir)
    receipt_path = releases_dir / rec.release_id / "receipt.json"

    monkeypatch.setattr("shutil.which", lambda name: "gh")

    valid_json = json.dumps(
        [
            {
                "verificationResult": {
                    "statement": {
                        "subject": [{"digest": {"sha256": rec.receipt_sha256}}],
                    },
                    "signature": {
                        "certificate": {
                            "sourceRepositoryURI": "https://github.com/ApaarAg/modelship",
                            "workflowRef": (
                                "ApaarAg/modelship/.github/workflows/release.yml@refs/heads/main"
                            ),
                        }
                    },
                }
            }
        ]
    )
    monkeypatch.setattr(
        "subprocess.run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args[0], 0, stdout=valid_json, stderr=""
        ),
    )

    provider = GitHubCLIAttestationProvider()
    policy = AttestationPolicy(
        required=True,
        expected_repository="ApaarAg/modelship",
        expected_workflow=".github/workflows/release.yml",
    )
    ev = provider.verify_subject(
        subject_path=receipt_path,
        subject_sha256=rec.receipt_sha256,
        policy=policy,
    )
    assert ev.status == "VALID"

    # Wrong repository identity fails
    wrong_repo_ev = provider.verify_subject(
        subject_path=receipt_path,
        subject_sha256=rec.receipt_sha256,
        policy=policy.model_copy(update={"expected_repository": "someone/else"}),
    )
    assert wrong_repo_ev.status == "INVALID"
    assert "repository mismatch" in wrong_repo_ev.message

    # Wrong workflow identity fails
    wrong_wf_ev = provider.verify_subject(
        subject_path=receipt_path,
        subject_sha256=rec.receipt_sha256,
        policy=policy.model_copy(update={"expected_workflow": ".github/workflows/other.yml"}),
    )
    assert wrong_wf_ev.status == "INVALID"
    assert "workflow mismatch" in wrong_wf_ev.message

    # Wrong subject digest fails
    wrong_sha_ev = provider.verify_subject(
        subject_path=receipt_path,
        subject_sha256="0" * 64,
        policy=policy,
    )
    assert wrong_sha_ev.status == "INVALID"


def test_attestation_missing_gh_and_policy_enforcement(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cand_dir = _make_evaluated_candidate(tmp_path)
    releases_dir = tmp_path / "releases"
    rec = create_release(cand_dir, release_version="1.0.0", output_dir=releases_dir)
    receipt_path = releases_dir / rec.release_id / "receipt.json"

    monkeypatch.setattr("shutil.which", lambda name: None)
    provider = GitHubCLIAttestationProvider()

    # Optional unavailable -> INCOMPLETE
    opt_ev = provider.verify_subject(
        subject_path=receipt_path,
        subject_sha256=rec.receipt_sha256,
        policy=AttestationPolicy(required=False, expected_repository="ApaarAg/modelship"),
    )
    assert opt_ev.status == "INCOMPLETE"

    # Required unavailable -> INVALID (fail closed)
    req_ev = provider.verify_subject(
        subject_path=receipt_path,
        subject_sha256=rec.receipt_sha256,
        policy=AttestationPolicy(required=True, expected_repository="ApaarAg/modelship"),
    )
    assert req_ev.status == "INVALID"

    # Missing required attestation file during verify_release_receipt -> INVALID
    trust_req = TrustPolicy(
        require_attestation=True,
        attestation_repo="ApaarAg/modelship",
        attestation_workflow=".github/workflows/release.yml",
    )
    res_missing = verify_release_receipt(
        rec.release_id,
        output_dir=releases_dir,
        trust_policy=trust_req,
    )
    assert res_missing.status == "INVALID"

    # Forged local attestation.json MUST fail strict verification even without provider
    save_attestation_evidence(
        releases_dir / rec.release_id,
        AttestationEvidence(
            provider="github-cli",
            status="VALID",
            subject_sha256=rec.receipt_sha256,
            repository="ApaarAg/modelship",
            workflow=".github/workflows/release.yml",
            verified_at="2026-12-02T12:00:00+00:00",
            message="Verified",
        ),
    )
    assert trust_req.allow_cached_attestation is False
    res_forged_default = verify_release_receipt(
        rec.release_id,
        output_dir=releases_dir,
        trust_policy=trust_req,
    )
    assert res_forged_default.status == "INVALID"
    assert res_forged_default.attestation_status == "INVALID"

    # Even with allow_cached_attestation=True, require_attestation=True must fail closed
    strict_cached_flagged = trust_req.model_copy(update={"allow_cached_attestation": True})
    res_cached_still_blocked = verify_release_receipt(
        rec.release_id,
        output_dir=releases_dir,
        trust_policy=strict_cached_flagged,
    )
    assert res_cached_still_blocked.status == "INVALID"
    assert res_cached_still_blocked.attestation_status == "INVALID"

    # Explicit advisory non-strict mode validates cached metadata AND enforces attestation_owner
    advisory_ok = TrustPolicy(
        require_attestation=False,
        allow_cached_attestation=True,
        attestation_repo="ApaarAg/modelship",
        attestation_owner="ApaarAg",
        attestation_workflow=".github/workflows/release.yml",
    )
    assert (
        verify_release_receipt(
            rec.release_id,
            output_dir=releases_dir,
            trust_policy=advisory_ok,
        ).status
        == "VALID"
    )
    advisory_wrong_owner = advisory_ok.model_copy(update={"attestation_owner": "OtherOrg"})
    assert (
        verify_release_receipt(
            rec.release_id,
            output_dir=releases_dir,
            trust_policy=advisory_wrong_owner,
        ).status
        == "INVALID"
    )


def test_attestation_rejects_prefix_spoofed_repo_and_missing_cert_fields(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cand_dir = _make_evaluated_candidate(tmp_path, candidate_id="cand-att-spoof")
    releases_dir = tmp_path / "releases"
    rec = create_release(cand_dir, release_version="1.0.0", output_dir=releases_dir)
    receipt_path = releases_dir / rec.release_id / "receipt.json"

    monkeypatch.setattr("shutil.which", lambda name: "gh")
    spoof_json = json.dumps(
        [
            {
                "verificationResult": {
                    "statement": {
                        "subject": [{"digest": {"sha256": rec.receipt_sha256}}],
                    },
                    "signature": {
                        "certificate": {
                            "sourceRepositoryURI": "https://github.com/evil-ApaarAg/modelship",
                            "workflowRef": (
                                "evil-ApaarAg/modelship/.github/workflows/release.yml@refs/heads/main"
                            ),
                        }
                    },
                }
            }
        ]
    )
    monkeypatch.setattr(
        "subprocess.run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args[0], 0, stdout=spoof_json, stderr=""
        ),
    )

    provider = GitHubCLIAttestationProvider()
    policy = AttestationPolicy(
        required=True,
        expected_repository="ApaarAg/modelship",
        expected_workflow=".github/workflows/release.yml",
    )
    spoof_ev = provider.verify_subject(
        subject_path=receipt_path,
        subject_sha256=rec.receipt_sha256,
        policy=policy,
    )
    assert spoof_ev.status == "INVALID"
    assert "repository mismatch" in spoof_ev.message

    # Missing certificate repo/workflow must also fail when expected_repository/workflow is set
    missing_cert_json = json.dumps(
        [
            {
                "verificationResult": {
                    "statement": {"subject": [{"digest": {"sha256": rec.receipt_sha256}}]},
                    "signature": {"certificate": {}},
                }
            }
        ]
    )
    monkeypatch.setattr(
        "subprocess.run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args[0], 0, stdout=missing_cert_json, stderr=""
        ),
    )
    missing_cert_ev = provider.verify_subject(
        subject_path=receipt_path,
        subject_sha256=rec.receipt_sha256,
        policy=policy,
    )
    assert missing_cert_ev.status == "INVALID"


def test_p04a_owner_enforcement_workflow_spoof_and_live_provider(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Owner mismatches and suffix-spoofed workflows fail; valid trusted attestation passes."""
    cand_dir = _make_evaluated_candidate(tmp_path, candidate_id="cand-att-p04")
    releases_dir = tmp_path / "releases"
    rec = create_release(cand_dir, release_version="1.0.0", output_dir=releases_dir)
    monkeypatch.setattr("shutil.which", lambda name: "gh")

    # Suffix-spoofed workflow path from another repo or nested subdir must fail
    spoof_wf_json = json.dumps(
        [
            {
                "verificationResult": {
                    "statement": {"subject": [{"digest": {"sha256": rec.receipt_sha256}}]},
                    "signature": {
                        "certificate": {
                            "sourceRepositoryURI": "https://github.com/ApaarAg/modelship",
                            "sourceRepositoryOwnerURI": "https://github.com/ApaarAg",
                            "workflowRef": (
                                "attacker/evil/.github/workflows/release.yml@refs/heads/main"
                            ),
                        }
                    },
                }
            }
        ]
    )
    monkeypatch.setattr(
        "subprocess.run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args[0], 0, stdout=spoof_wf_json, stderr=""
        ),
    )
    provider = GitHubCLIAttestationProvider()
    policy = TrustPolicy(
        require_attestation=True,
        attestation_repo="ApaarAg/modelship",
        attestation_owner="ApaarAg",
        attestation_workflow="release.yml",
    )
    res_bad_wf = verify_release_receipt(
        rec.release_id,
        output_dir=releases_dir,
        trust_policy=policy,
        attestation_verifier=provider,
    )
    assert res_bad_wf.status == "INVALID"

    # Valid owner, repo, workflow, and exact receipt digest passes
    valid_json = json.dumps(
        [
            {
                "verificationResult": {
                    "statement": {"subject": [{"digest": {"sha256": rec.receipt_sha256}}]},
                    "signature": {
                        "certificate": {
                            "sourceRepositoryURI": "https://github.com/ApaarAg/modelship",
                            "sourceRepositoryOwnerURI": "https://github.com/ApaarAg",
                            "workflowRef": (
                                "ApaarAg/modelship/.github/workflows/release.yml@refs/heads/main"
                            ),
                        }
                    },
                }
            }
        ]
    )
    monkeypatch.setattr(
        "subprocess.run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args[0], 0, stdout=valid_json, stderr=""
        ),
    )
    res_good = verify_release_receipt(
        rec.release_id,
        output_dir=releases_dir,
        trust_policy=policy,
        attestation_verifier=provider,
    )
    assert res_good.status == "VALID"

    # Wrong owner fails even if certificate lacks sourceRepositoryOwnerURI
    res_wrong_owner = verify_release_receipt(
        rec.release_id,
        output_dir=releases_dir,
        trust_policy=policy.model_copy(update={"attestation_owner": "WrongOrg"}),
        attestation_verifier=provider,
    )
    assert res_wrong_owner.status == "INVALID"
