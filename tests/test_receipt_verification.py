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
