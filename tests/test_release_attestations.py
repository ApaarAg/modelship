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

    # Valid saved attestation matching policy -> VALID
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
    res_ok = verify_release_receipt(
        rec.release_id,
        output_dir=releases_dir,
        trust_policy=trust_req,
    )
    assert res_ok.status == "VALID"
    assert res_ok.attestation_status == "VALID"
