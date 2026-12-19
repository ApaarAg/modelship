"""Tests for Stage 2 independent release receipt verification."""

import json
from pathlib import Path

from modelship.receipts.lifecycle import create_release
from modelship.receipts.verification import verify_release_receipt
from tests.test_release_creation import _make_evaluated_candidate


def test_verify_release_receipt_valid(tmp_path: Path) -> None:
    cand_dir = _make_evaluated_candidate(tmp_path)
    releases_dir = tmp_path / "releases"
    rec = create_release(cand_dir, release_version="1.0.0", output_dir=releases_dir)

    res = verify_release_receipt(rec.release_id, output_dir=releases_dir)
    assert res.status == "VALID"
    assert res.receipt_sha256 == rec.receipt_sha256
    assert all(c.status == "VALID" for c in res.checks)


def test_verify_release_receipt_detects_tampering_and_missing_files(tmp_path: Path) -> None:
    cand_dir = _make_evaluated_candidate(tmp_path)
    releases_dir = tmp_path / "releases"
    rec = create_release(cand_dir, release_version="1.0.0", output_dir=releases_dir)

    # 1. Tamper with artifact -> INVALID
    ckpt = cand_dir / "artifacts" / "cand-rel-001_weights.safetensors"
    original_bytes = ckpt.read_bytes()
    ckpt.write_bytes(b"tampered-model-bytes")
    res_tampered_art = verify_release_receipt(rec.release_id, output_dir=releases_dir)
    assert res_tampered_art.status == "INVALID"
    ckpt.write_bytes(original_bytes)

    # 2. Tamper with receipt JSON -> INVALID
    receipt_path = releases_dir / rec.release_id / "receipt.json"
    original_receipt = receipt_path.read_text(encoding="utf-8")
    raw_receipt = json.loads(original_receipt)
    raw_receipt["gate_sample_count"] = 999
    receipt_path.write_text(json.dumps(raw_receipt), encoding="utf-8")
    res_tampered_rec = verify_release_receipt(rec.release_id, output_dir=releases_dir)
    assert res_tampered_rec.status == "INVALID"
    receipt_path.write_text(original_receipt, encoding="utf-8")

    # 3. Tamper with gate_report.json -> INVALID
    gate_path = cand_dir / "gate_report.json"
    original_gate = gate_path.read_text(encoding="utf-8")
    gate_path.write_text(original_gate.replace('"PASS"', '"FAIL"', 1), encoding="utf-8")
    res_bad_gate = verify_release_receipt(rec.release_id, output_dir=releases_dir)
    assert res_bad_gate.status == "INVALID"
    gate_path.write_text(original_gate, encoding="utf-8")

    # 4. Missing gate evidence -> INCOMPLETE
    gate_path.unlink()
    res_missing_gate = verify_release_receipt(rec.release_id, output_dir=releases_dir)
    assert res_missing_gate.status == "INCOMPLETE"
    gate_path.write_text(original_gate, encoding="utf-8")

    # 5. Path traversal in manifest.json -> INVALID
    manifest_path = cand_dir / "manifest.json"
    raw_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    raw_manifest["checkpoint"]["relative_path"] = "../escape.safetensors"
    manifest_path.write_text(json.dumps(raw_manifest), encoding="utf-8")
    res_traversal = verify_release_receipt(rec.release_id, output_dir=releases_dir)
    assert res_traversal.status == "INVALID"


def test_p04b_release_metadata_and_gate_integrity_tampering_detected(tmp_path: Path) -> None:
    """Tampering release.json metadata or gate_report/quality_decision fails verification."""
    from modelship.candidate import verify_candidate

    cand_dir = _make_evaluated_candidate(tmp_path, candidate_id="cand-tamper-04")
    releases_dir = tmp_path / "releases"
    rec = create_release(cand_dir, release_version="1.0.0", output_dir=releases_dir)

    # 1. Tampering release.json immutable metadata (model_metadata, size, timestamps)
    rel_file = releases_dir / rec.release_id / "release.json"
    orig_rel = rel_file.read_text(encoding="utf-8")
    bad_rel = json.loads(orig_rel)
    bad_rel["artifact_size_bytes"] = bad_rel["artifact_size_bytes"] + 1
    bad_rel["model_metadata"]["name"] = "tampered-model"
    rel_file.write_text(json.dumps(bad_rel), encoding="utf-8")
    res_rel_tamper = verify_release_receipt(rec.release_id, output_dir=releases_dir)
    assert res_rel_tamper.status == "INVALID"
    rel_file.write_text(orig_rel, encoding="utf-8")

    # 2. Tampering quality_decision.json (or deleting gate_integrity.json) fails both verifiers
    dec_file = cand_dir / "quality_decision.json"
    orig_dec = dec_file.read_text(encoding="utf-8")
    bad_dec = json.loads(orig_dec)
    bad_dec["summary"] = "tampered-summary"
    dec_file.write_text(json.dumps(bad_dec), encoding="utf-8")
    assert verify_candidate(cand_dir, write_report=False).passed is False
    assert verify_release_receipt(rec.release_id, output_dir=releases_dir).status == "INVALID"
    dec_file.write_text(orig_dec, encoding="utf-8")

    # Restored -> passes
    assert verify_candidate(cand_dir, write_report=False).passed is True
    assert verify_release_receipt(rec.release_id, output_dir=releases_dir).status == "VALID"

    # Deleting gate_integrity.json fails candidate & release verification
    int_file = cand_dir / "gate_integrity.json"
    orig_int = int_file.read_text(encoding="utf-8")
    int_file.unlink()
    assert verify_candidate(cand_dir, write_report=False).passed is False
    assert verify_release_receipt(rec.release_id, output_dir=releases_dir).status == "INVALID"
    int_file.write_text(orig_int, encoding="utf-8")
