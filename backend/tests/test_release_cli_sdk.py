"""Tests for Milestone 6 `mship release` CLI commands and public Python SDK."""

import json
from pathlib import Path

from typer.testing import CliRunner

import modelship
from modelship.cli.app import app
from modelship.receipts.store import atomic_write_text
from tests.test_release_creation import _make_evaluated_candidate

runner = CliRunner()


def test_release_cli_end_to_end_and_security(tmp_path: Path) -> None:
    cand1 = _make_evaluated_candidate(tmp_path, candidate_id="cand-cli-1")
    cand2 = _make_evaluated_candidate(tmp_path, candidate_id="cand-cli-2")
    releases_dir = tmp_path / "releases"
    keys_dir = tmp_path / "keys"
    trust_policy = tmp_path / "trust" / "trust_policy.json"

    # 1. Generate keypair cleanly without exposing private key material
    res = runner.invoke(
        app,
        [
            "release",
            "keys",
            "generate",
            "op-key-1",
            "--keys-dir",
            str(keys_dir),
            "--trust-policy",
            str(trust_policy),
            "--trust",
            "--json",
        ],
    )
    assert res.exit_code == 0, res.output
    assert "PRIVATE KEY" not in res.output
    key_meta = json.loads(res.stdout)
    assert key_meta["key_id"] == "op-key-1"

    res_list = runner.invoke(
        app,
        [
            "release",
            "keys",
            "list",
            "--keys-dir",
            str(keys_dir),
            "--trust-policy",
            str(trust_policy),
            "--json",
        ],
    )
    assert res_list.exit_code == 0, res_list.output
    assert json.loads(res_list.stdout)[0]["trusted"] is True

    res_kver = runner.invoke(
        app,
        [
            "release",
            "keys",
            "verify",
            "op-key-1",
            "--keys-dir",
            str(keys_dir),
            "--trust-policy",
            str(trust_policy),
            "--json",
        ],
    )
    assert res_kver.exit_code == 0, res_kver.output
    assert json.loads(res_kver.stdout)["keypair_valid"] is True

    # 2. Create release v1 & v2, verify, inspect
    r1_create = runner.invoke(
        app,
        [
            "release",
            "create",
            str(cand1),
            "--version",
            "1.0.0",
            "--release-id",
            "rel-cli-1",
            "--output-dir",
            str(releases_dir),
            "--json",
        ],
    )
    assert r1_create.exit_code == 0, r1_create.output
    assert json.loads(r1_create.stdout)["status"] == "CREATED"

    r1_show = runner.invoke(
        app,
        ["release", "show", "rel-cli-1", "--output-dir", str(releases_dir)],
    )
    assert r1_show.exit_code == 0, r1_show.output
    assert "rel-cli-1" in r1_show.output

    r1_receipt = runner.invoke(
        app,
        ["release", "receipt", "rel-cli-1", "--output-dir", str(releases_dir), "--json"],
    )
    assert r1_receipt.exit_code == 0, r1_receipt.output
    assert json.loads(r1_receipt.stdout)["candidate_id"] == "cand-cli-1"

    # 3. Sign receipt & verify with --require-signature
    r1_sign = runner.invoke(
        app,
        [
            "release",
            "sign",
            "rel-cli-1",
            "--key-id",
            "op-key-1",
            "--keys-dir",
            str(keys_dir),
            "--output-dir",
            str(releases_dir),
            "--trust-policy",
            str(trust_policy),
            "--json",
        ],
    )
    assert r1_sign.exit_code == 0, r1_sign.output
    assert "PRIVATE KEY" not in r1_sign.output

    r1_verify = runner.invoke(
        app,
        [
            "release",
            "verify",
            "rel-cli-1",
            "--output-dir",
            str(releases_dir),
            "--keys-dir",
            str(keys_dir),
            "--trust-policy",
            str(trust_policy),
            "--require-signature",
            "--json",
        ],
    )
    assert r1_verify.exit_code == 0, r1_verify.output
    ver_payload = json.loads(r1_verify.stdout)
    assert ver_payload["release"]["status"] == "VERIFIED"
    assert ver_payload["verification"]["signature_valid"] is True
    assert ver_payload["verification"]["signature_trusted"] is True

    # 4. Promote without --confirm is rejected cleanly
    no_confirm = runner.invoke(
        app,
        [
            "release",
            "promote",
            "rel-cli-1",
            "--environment",
            "staging",
            "--reason",
            "Initial rollout",
            "--output-dir",
            str(releases_dir),
        ],
    )
    assert no_confirm.exit_code == 1
    assert "Explicit operator confirmation" in no_confirm.output

    # Promote with --confirm --activate
    r1_promo = runner.invoke(
        app,
        [
            "release",
            "promote",
            "rel-cli-1",
            "--environment",
            "staging",
            "--reason",
            "Initial rollout",
            "--confirm",
            "--activate",
            "--output-dir",
            str(releases_dir),
            "--keys-dir",
            str(keys_dir),
            "--trust-policy",
            str(trust_policy),
            "--json",
        ],
    )
    assert r1_promo.exit_code == 0, r1_promo.output
    assert json.loads(r1_promo.stdout)["decision"] == "APPROVED"

    active_res = runner.invoke(
        app,
        [
            "release",
            "active",
            "--environment",
            "staging",
            "--output-dir",
            str(releases_dir),
            "--json",
        ],
    )
    assert active_res.exit_code == 0, active_res.output
    assert json.loads(active_res.stdout)["active_release_id"] == "rel-cli-1"

    # 5. Create, verify, activate v2 -> authorize rollback to v1
    assert (
        runner.invoke(
            app,
            [
                "release",
                "create",
                str(cand2),
                "--version",
                "2.0.0",
                "--release-id",
                "rel-cli-2",
                "--output-dir",
                str(releases_dir),
            ],
        ).exit_code
        == 0
    )
    assert (
        runner.invoke(
            app,
            ["release", "verify", "rel-cli-2", "--output-dir", str(releases_dir)],
        ).exit_code
        == 0
    )
    assert (
        runner.invoke(
            app,
            [
                "release",
                "activate",
                "rel-cli-2",
                "--environment",
                "staging",
                "--confirm",
                "--output-dir",
                str(releases_dir),
            ],
        ).exit_code
        == 0
    )

    rb_auth = runner.invoke(
        app,
        [
            "release",
            "rollback",
            "authorize",
            "rel-cli-1",
            "--environment",
            "staging",
            "--reason",
            "v2 degraded",
            "--confirm",
            "--output-dir",
            str(releases_dir),
            "--keys-dir",
            str(keys_dir),
            "--trust-policy",
            str(trust_policy),
            "--json",
        ],
    )
    assert rb_auth.exit_code == 0, rb_auth.output
    rb_payload = json.loads(rb_auth.stdout)
    assert rb_payload["target_release_id"] == "rel-cli-1"

    rb_show = runner.invoke(
        app,
        [
            "release",
            "rollback",
            "show",
            rb_payload["rollback_id"],
            "--output-dir",
            str(releases_dir),
            "--json",
        ],
    )
    assert rb_show.exit_code == 0, rb_show.output
    assert json.loads(rb_show.stdout)["rollback_id"] == rb_payload["rollback_id"]

    # 6. Revoke key -> require_signature fails closed with exit code 1
    assert (
        runner.invoke(
            app,
            [
                "release",
                "keys",
                "revoke",
                "op-key-1",
                "--keys-dir",
                str(keys_dir),
                "--trust-policy",
                str(trust_policy),
            ],
        ).exit_code
        == 0
    )
    revoked_verify = runner.invoke(
        app,
        [
            "release",
            "verify",
            "rel-cli-1",
            "--output-dir",
            str(releases_dir),
            "--keys-dir",
            str(keys_dir),
            "--trust-policy",
            str(trust_policy),
            "--require-signature",
        ],
    )
    assert revoked_verify.exit_code == 1
    assert "INVALID" in revoked_verify.output

    # 7. Tampered receipt exits 1 with INVALID
    receipt_file = releases_dir / "rel-cli-2" / "receipt.json"
    tampered = json.loads(receipt_file.read_text(encoding="utf-8"))
    tampered["release_version"] = "9.9.9"
    atomic_write_text(receipt_file, json.dumps(tampered))
    tampered_verify = runner.invoke(
        app,
        ["release", "verify", "rel-cli-2", "--output-dir", str(releases_dir)],
    )
    assert tampered_verify.exit_code == 1
    assert "INVALID" in tampered_verify.output


def test_release_python_sdk_workflow(tmp_path: Path) -> None:
    cand = _make_evaluated_candidate(tmp_path, candidate_id="cand-sdk-1")
    releases_dir = tmp_path / "releases"
    keys_dir = tmp_path / "keys"
    trust_path = tmp_path / "trust" / "policy.json"

    key_meta = modelship.generate_signing_keypair(
        "sdk-key",
        keys_dir=keys_dir,
        trust_policy_path=trust_path,
        trust_key=True,
    )
    assert key_meta.key_id == "sdk-key"

    record = modelship.create_release(
        cand,
        release_version="1.2.3",
        release_id="rel-sdk-1",
        output_dir=releases_dir,
    )
    assert record.status == "CREATED"

    env = modelship.sign_receipt(
        "rel-sdk-1",
        key_id="sdk-key",
        keys_dir=keys_dir,
        output_dir=releases_dir,
    )
    assert env.key_id == "sdk-key"

    policy = modelship.load_trust_policy(trust_policy_path=trust_path).model_copy(
        update={"require_signature": True}
    )
    verified_rec, ver_res = modelship.verify_release(
        "rel-sdk-1",
        output_dir=releases_dir,
        keys_dir=keys_dir,
        trust_policy=policy,
    )
    assert verified_rec.status == "VERIFIED"
    assert ver_res.status == "VALID"

    promo = modelship.authorize_promotion(
        "rel-sdk-1",
        target_environment="production",
        reason="SDK verified",
        confirm=True,
        activate=True,
        output_dir=releases_dir,
        keys_dir=keys_dir,
        trust_policy=policy,
    )
    assert promo.decision == "APPROVED"

    active = modelship.get_active_release("production", output_dir=releases_dir)
    assert active is not None
    assert active["active_release_id"] == "rel-sdk-1"

    revoked = modelship.revoke_release("rel-sdk-1", reason="Retire", output_dir=releases_dir)
    assert revoked.status == "REVOKED"
