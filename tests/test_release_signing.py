"""Tests for Stage 3 Ed25519 receipt signing, key separation, and trust policy."""

import json
from pathlib import Path

import pytest

from modelship.exceptions import SignatureError
from modelship.receipts.lifecycle import create_release
from modelship.receipts.models import TrustPolicy
from modelship.receipts.signing import (
    generate_signing_keypair,
    list_keys,
    set_key_status,
    sign_receipt,
    trust_public_key,
    verify_keypair_integrity,
    verify_receipt_signature,
)
from modelship.receipts.verification import verify_release_receipt
from tests.test_release_creation import _make_evaluated_candidate


def test_ed25519_sign_verify_and_trust_separation(tmp_path: Path) -> None:
    cand_dir = _make_evaluated_candidate(tmp_path)
    releases_dir = tmp_path / "releases"
    keys_dir = tmp_path / "keys"
    trust_path = tmp_path / "trust" / "trust_policy.json"

    rec = create_release(cand_dir, release_version="1.0.0", output_dir=releases_dir)

    # Generate key WITHOUT trusting it immediately -> valid signature != trusted
    meta = generate_signing_keypair("dev-key-1", keys_dir=keys_dir, trust_policy_path=trust_path)
    assert "PRIVATE" not in meta.public_key_pem
    assert "PRIVATE" not in json.dumps(meta.model_dump(mode="python"))

    probe = verify_keypair_integrity("dev-key-1", keys_dir=keys_dir, trust_policy_path=trust_path)
    assert probe["keypair_valid"] is True
    assert probe["trusted"] is False

    envelope = sign_receipt(
        rec.release_id,
        key_id="dev-key-1",
        keys_dir=keys_dir,
        output_dir=releases_dir,
    )
    assert envelope.algorithm == "ed25519"

    sig_valid, sig_trusted, _ = verify_receipt_signature(
        rec.release_id,
        output_dir=releases_dir,
        keys_dir=keys_dir,
        trust_policy_path=trust_path,
    )
    assert sig_valid is True
    assert sig_trusted is False  # Self-signed key is NOT automatically trusted!

    # Strict trust policy rejects untrusted key even when signature is valid
    strict_policy = TrustPolicy(require_signature=True)
    res_untrusted = verify_release_receipt(
        rec.release_id,
        output_dir=releases_dir,
        keys_dir=keys_dir,
        trust_policy=strict_policy,
    )
    assert res_untrusted.status == "INVALID"
    assert res_untrusted.signature_valid is True
    assert res_untrusted.signature_trusted is False

    # Trust the key explicitly -> verify_release_receipt passes as VALID & trusted
    policy = trust_public_key(meta, trust_policy_path=trust_path).model_copy(
        update={"require_signature": True}
    )
    res_trusted = verify_release_receipt(
        rec.release_id,
        output_dir=releases_dir,
        trust_policy=policy,
    )
    assert res_trusted.status == "VALID"
    assert res_trusted.signature_valid is True
    assert res_trusted.signature_trusted is True
    assert len(list_keys(keys_dir=keys_dir)) == 1


def test_tampered_payload_wrong_key_missing_key_and_revoked_key(tmp_path: Path) -> None:
    cand_dir = _make_evaluated_candidate(tmp_path)
    releases_dir = tmp_path / "releases"
    keys_dir = tmp_path / "keys"
    trust_path = tmp_path / "trust" / "trust_policy.json"

    rec = create_release(cand_dir, release_version="1.0.0", output_dir=releases_dir)
    key1 = generate_signing_keypair(
        "key-1", keys_dir=keys_dir, trust_policy_path=trust_path, trust_key=True
    )
    key2 = generate_signing_keypair("key-2", keys_dir=keys_dir, trust_policy_path=trust_path)

    sign_receipt(rec.release_id, key_id="key-1", keys_dir=keys_dir, output_dir=releases_dir)

    # Wrong public key fails
    with pytest.raises(SignatureError, match="Invalid Ed25519 signature"):
        verify_receipt_signature(
            rec.release_id,
            output_dir=releases_dir,
            public_key_pem=key2.public_key_pem,
        )

    # Missing private key fails explicitly
    with pytest.raises(SignatureError, match="Private signing key not found"):
        sign_receipt(
            rec.release_id, key_id="missing-key", keys_dir=keys_dir, output_dir=releases_dir
        )

    # Tamper receipt -> signature fails
    receipt_path = releases_dir / rec.release_id / "receipt.json"
    orig = receipt_path.read_text(encoding="utf-8")
    tampered = json.loads(orig)
    tampered["gate_sample_count"] = 12345
    receipt_path.write_text(json.dumps(tampered), encoding="utf-8")
    with pytest.raises(SignatureError, match="does not match"):
        verify_receipt_signature(rec.release_id, output_dir=releases_dir, keys_dir=keys_dir)
    receipt_path.write_text(orig, encoding="utf-8")

    # Revoke key-1 -> verify_release_receipt marks INVALID
    revoked_policy = set_key_status(
        key1.key_id,
        "revoked",
        keys_dir=keys_dir,
        trust_policy_path=trust_path,
    )
    res_revoked = verify_release_receipt(
        rec.release_id,
        output_dir=releases_dir,
        trust_policy=revoked_policy,
    )
    assert res_revoked.status == "INVALID"

    # Cannot sign with a revoked key
    with pytest.raises(SignatureError, match="Cannot sign with revoked"):
        sign_receipt(rec.release_id, key_id=key1.key_id, keys_dir=keys_dir, output_dir=releases_dir)

    # Retiring an untrusted key creates a tombstone and rejects signatures (require_signature=False)
    untrusted_sig_cand = _make_evaluated_candidate(tmp_path, candidate_id="cand-retire")
    rec_untrusted = create_release(
        untrusted_sig_cand,
        release_version="1.0.1",
        release_id="rel-retire-check",
        output_dir=releases_dir,
    )
    sign_receipt(
        rec_untrusted.release_id,
        key_id=key2.key_id,
        keys_dir=keys_dir,
        output_dir=releases_dir,
    )
    retired_policy = set_key_status(
        key2.key_id,
        "retired",
        keys_dir=keys_dir,
        trust_policy_path=trust_path,
    )
    assert (
        verify_release_receipt(
            rec_untrusted.release_id,
            output_dir=releases_dir,
            trust_policy=retired_policy,
            keys_dir=keys_dir,
        ).status
        == "INVALID"
    )


def test_p04c_retired_key_historical_verification_blocks_new_signing_and_revocation_wins(
    tmp_path: Path,
) -> None:
    """Trusted retired keys verify pre-retirement signatures, block signing, & reject revoke."""
    cand1 = _make_evaluated_candidate(tmp_path, candidate_id="cand-hist-1")
    cand2 = _make_evaluated_candidate(tmp_path, candidate_id="cand-hist-2")
    releases_dir = tmp_path / "releases"
    keys_dir = tmp_path / "keys"
    trust_path = tmp_path / "trust" / "trust_policy.json"

    k1 = generate_signing_keypair(
        "hist-k1", keys_dir=keys_dir, trust_policy_path=trust_path, trust_key=True
    )
    rel_hist = create_release(
        cand1, release_version="1.0.0", release_id="rel-hist-1", output_dir=releases_dir
    )
    sign_receipt(rel_hist.release_id, key_id=k1.key_id, keys_dir=keys_dir, output_dir=releases_dir)

    retired_policy = set_key_status(
        k1.key_id,
        "retired",
        keys_dir=keys_dir,
        trust_policy_path=trust_path,
    ).model_copy(update={"require_signature": True})

    # 1. Retired key CANNOT sign new releases
    rel_new = create_release(
        cand2, release_version="1.0.1", release_id="rel-hist-2", output_dir=releases_dir
    )
    with pytest.raises(SignatureError, match="Cannot sign with retired"):
        sign_receipt(
            rel_new.release_id, key_id=k1.key_id, keys_dir=keys_dir, output_dir=releases_dir
        )

    # 2. Retired key STILL verifies historically signed release (prior to retirement)
    res_hist = verify_release_receipt(
        rel_hist.release_id,
        output_dir=releases_dir,
        keys_dir=keys_dir,
        trust_policy=retired_policy,
    )
    assert res_hist.status == "VALID"
    assert res_hist.signature_valid is True
    assert res_hist.signature_trusted is True

    # 3. Signature timestamped AFTER retirement fails cleanly
    sig_file = releases_dir / rel_hist.release_id / "signature.json"
    orig_sig = sig_file.read_text(encoding="utf-8")
    post_ret = json.loads(orig_sig)
    post_ret["signed_at"] = "2099-01-01T00:00:00+00:00"
    sig_file.write_text(json.dumps(post_ret), encoding="utf-8")
    assert (
        verify_release_receipt(
            rel_hist.release_id,
            output_dir=releases_dir,
            keys_dir=keys_dir,
            trust_policy=retired_policy,
        ).status
        == "INVALID"
    )
    sig_file.write_text(orig_sig, encoding="utf-8")

    # 4. Revoking the retired key makes historical verification fail and cannot be un-revoked
    revoked_policy = set_key_status(
        k1.key_id,
        "revoked",
        keys_dir=keys_dir,
        trust_policy_path=trust_path,
    ).model_copy(update={"require_signature": True})
    assert (
        verify_release_receipt(
            rel_hist.release_id,
            output_dir=releases_dir,
            keys_dir=keys_dir,
            trust_policy=revoked_policy,
        ).status
        == "INVALID"
    )
    with pytest.raises(SignatureError, match="Cannot transition revoked"):
        set_key_status(k1.key_id, "retired", keys_dir=keys_dir, trust_policy_path=trust_path)
