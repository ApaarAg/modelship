"""Tests for Stage 5 release state transitions, atomic writes, and file locks."""

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from modelship.exceptions import ModelShipError, ReleaseError
from modelship.receipts.authorization import activate_release, authorize_promotion
from modelship.receipts.lifecycle import (
    create_release,
    get_active_release,
    load_release,
    revoke_release,
    verify_release,
)
from modelship.receipts.store import atomic_write_text, exclusive_file_lock
from tests.test_release_creation import _make_evaluated_candidate


def test_release_state_transitions_and_revoked_blocking(tmp_path: Path) -> None:
    cand_dir = _make_evaluated_candidate(tmp_path)
    releases_dir = tmp_path / "releases"

    rec = create_release(cand_dir, release_version="1.0.0", output_dir=releases_dir)
    assert rec.status == "CREATED"

    # CREATED cannot be activated directly without verification
    with pytest.raises(ReleaseError, match="must be VERIFIED before activation"):
        activate_release(rec.release_id, confirm=True, output_dir=releases_dir)

    # Verify -> VERIFIED
    verified_rec, ver_res = verify_release(rec.release_id, output_dir=releases_dir)
    assert ver_res.status == "VALID"
    assert verified_rec.status == "VERIFIED"

    # Activate -> ACTIVE
    active_rec = activate_release(
        rec.release_id,
        environment="staging",
        confirm=True,
        output_dir=releases_dir,
    )
    assert active_rec.status == "ACTIVE"
    active_ptr = get_active_release("staging", output_dir=releases_dir)
    assert active_ptr is not None
    assert active_ptr["active_release_id"] == rec.release_id

    # Revoke -> REVOKED; clears active pointer and blocks reactivation
    revoked_rec = revoke_release(
        rec.release_id,
        reason="Regression found",
        output_dir=releases_dir,
    )
    assert revoked_rec.status == "REVOKED"
    active_after_revoke = get_active_release("staging", output_dir=releases_dir)
    assert active_after_revoke is not None
    assert active_after_revoke["active_release_id"] is None

    with pytest.raises(ReleaseError, match="cannot be activated"):
        activate_release(rec.release_id, confirm=True, output_dir=releases_dir)
    with pytest.raises(ReleaseError, match="Cannot verify revoked release"):
        verify_release(rec.release_id, output_dir=releases_dir)


def test_atomic_write_and_concurrent_file_lock_safety(tmp_path: Path) -> None:
    target = tmp_path / "state.json"
    atomic_write_text(target, json.dumps({"count": 0}))
    lock_file = tmp_path / ".state.lock"

    def _increment() -> None:
        for _ in range(10):
            with exclusive_file_lock(lock_file, timeout_seconds=5.0):
                cur = json.loads(target.read_text(encoding="utf-8"))
                cur["count"] += 1
                atomic_write_text(target, json.dumps(cur))

    threads = [threading.Thread(target=_increment) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    final = json.loads(target.read_text(encoding="utf-8"))
    assert final["count"] == 40
    assert load_release.__name__ == "load_release"


def test_concurrent_promotion_and_activation_under_lock(tmp_path: Path) -> None:
    cand_a = _make_evaluated_candidate(tmp_path, candidate_id="cand-conc-a")
    cand_b = _make_evaluated_candidate(tmp_path, candidate_id="cand-conc-b")
    releases_dir = tmp_path / "releases"

    rel_a = create_release(
        cand_a,
        release_version="1.0.0",
        output_dir=releases_dir,
        created_at="2026-12-02T10:00:00+00:00",
    )
    rel_b = create_release(
        cand_b,
        release_version="1.0.1",
        output_dir=releases_dir,
        created_at="2026-12-02T10:00:00+00:00",
    )
    verify_release(rel_a.release_id, output_dir=releases_dir)
    verify_release(rel_b.release_id, output_dir=releases_dir)

    def _promote(rel_id: str) -> str:
        try:
            promo = authorize_promotion(
                rel_id,
                target_environment="staging",
                reason="Concurrent rollout",
                confirm=True,
                activate=True,
                output_dir=releases_dir,
            )
            return f"ok:{promo.release_id}"
        except ModelShipError as exc:
            return f"err:{exc}"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(_promote, [rel_a.release_id, rel_b.release_id]))

    assert all(r.startswith("ok:") for r in results)
    active_ptr = get_active_release("staging", output_dir=releases_dir)
    assert active_ptr is not None
    active_id = active_ptr["active_release_id"]
    assert active_id in (rel_a.release_id, rel_b.release_id)
    other_id = rel_b.release_id if active_id == rel_a.release_id else rel_a.release_id
    assert load_release(active_id, output_dir=releases_dir).status == "ACTIVE"
    assert load_release(other_id, output_dir=releases_dir).status == "SUPERSEDED"
