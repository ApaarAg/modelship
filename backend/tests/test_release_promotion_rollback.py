"""Tests for Stage 5 promotion authorization and rollback authorization."""

from pathlib import Path

import pytest

from modelship.exceptions import AuthorizationError
from modelship.receipts.authorization import (
    activate_release,
    authorize_promotion,
    authorize_rollback,
    load_rollback_authorization,
)
from modelship.receipts.lifecycle import (
    create_release,
    load_release_receipt,
    revoke_release,
    verify_release,
)
from modelship.receipts.models import AuthorizationPolicy
from tests.test_release_creation import _make_evaluated_candidate


def test_promotion_solo_mode_and_newer_active_protection(tmp_path: Path) -> None:
    cand_v1 = _make_evaluated_candidate(tmp_path, candidate_id="cand-v1")
    cand_v2 = _make_evaluated_candidate(tmp_path, candidate_id="cand-v2")
    releases_dir = tmp_path / "releases"

    rel_v1 = create_release(
        cand_v1,
        release_version="1.0.0",
        output_dir=releases_dir,
        created_at="2026-12-02T10:00:00+00:00",
    )
    rel_v2 = create_release(
        cand_v2,
        release_version="2.0.0",
        output_dir=releases_dir,
        created_at="2026-12-02T11:00:00+00:00",
    )
    verify_release(rel_v1.release_id, output_dir=releases_dir)
    verify_release(rel_v2.release_id, output_dir=releases_dir)

    # Missing confirmation fails
    with pytest.raises(AuthorizationError, match="Explicit operator confirmation"):
        authorize_promotion(
            rel_v2.release_id,
            target_environment="staging",
            reason="Deploy v2",
            confirm=False,
            output_dir=releases_dir,
        )

    # Team policy enforces separation of duties
    team_policy = AuthorizationPolicy(mode="team", require_distinct_approver=True)
    with pytest.raises(AuthorizationError, match="distinct from requested_by"):
        authorize_promotion(
            rel_v2.release_id,
            target_environment="staging",
            reason="Deploy v2",
            requested_by="alice",
            approved_by="alice",
            confirm=True,
            policy=team_policy,
            output_dir=releases_dir,
        )

    # Solo mode represents identical actor honestly and activates v2
    promo = authorize_promotion(
        rel_v2.release_id,
        target_environment="staging",
        reason="Promote v2 baseline",
        requested_by="apaar",
        confirm=True,
        activate=True,
        output_dir=releases_dir,
    )
    assert promo.solo_mode is True
    assert promo.separation_of_duties_enforced is False
    assert promo.requested_by == "apaar"
    assert promo.approved_by == "apaar"
    assert promo.executed_by == "apaar"

    # Duplicate promotion of already active v2 rejected
    with pytest.raises(AuthorizationError, match="must be in VERIFIED state"):
        authorize_promotion(
            rel_v2.release_id,
            target_environment="staging",
            reason="Promote again",
            confirm=True,
            output_dir=releases_dir,
        )

    # Older v1 cannot silently replace newer active v2
    with pytest.raises(AuthorizationError, match="Older release"):
        authorize_promotion(
            rel_v1.release_id,
            target_environment="staging",
            reason="Try to downgrade via promote",
            confirm=True,
            output_dir=releases_dir,
        )


def test_rollback_authorization_preserves_receipts_and_rejects_revoked(tmp_path: Path) -> None:
    cand_v1 = _make_evaluated_candidate(tmp_path, candidate_id="cand-rb-v1")
    cand_v2 = _make_evaluated_candidate(tmp_path, candidate_id="cand-rb-v2")
    releases_dir = tmp_path / "releases"

    rel_v1 = create_release(
        cand_v1,
        release_version="1.0.0",
        output_dir=releases_dir,
        created_at="2026-12-02T10:00:00+00:00",
    )
    rel_v2 = create_release(
        cand_v2,
        release_version="2.0.0",
        output_dir=releases_dir,
        created_at="2026-12-02T11:00:00+00:00",
    )
    verify_release(rel_v1.release_id, output_dir=releases_dir)
    verify_release(rel_v2.release_id, output_dir=releases_dir)
    activate_release(
        rel_v2.release_id, environment="staging", confirm=True, output_dir=releases_dir
    )

    receipt_v1_before = load_release_receipt(rel_v1.release_id, output_dir=releases_dir)

    # Missing confirmation rejected
    with pytest.raises(AuthorizationError, match="Explicit confirmation"):
        authorize_rollback(
            rel_v1.release_id,
            target_environment="staging",
            reason="Latency spike",
            confirm=False,
            output_dir=releases_dir,
        )

    # Valid rollback authorization
    rb = authorize_rollback(
        rel_v1.release_id,
        target_environment="staging",
        reason="v2 regression in staging",
        requested_by="apaar",
        confirm=True,
        output_dir=releases_dir,
    )
    assert rb.target_release_id == rel_v1.release_id
    assert rb.current_active_release_id == rel_v2.release_id
    assert rb.decision == "APPROVED"
    assert load_rollback_authorization(rb.rollback_id, output_dir=releases_dir) == rb

    # Historical receipt unchanged
    assert load_release_receipt(rel_v1.release_id, output_dir=releases_dir) == receipt_v1_before

    # Duplicate rollback rejected cleanly
    with pytest.raises(AuthorizationError, match="Duplicate rollback authorization"):
        authorize_rollback(
            rel_v1.release_id,
            target_environment="staging",
            reason="Duplicate attempt",
            confirm=True,
            output_dir=releases_dir,
        )

    # Revoked target cannot be rolled back to
    revoke_release(rel_v1.release_id, reason="Broken weights", output_dir=releases_dir)
    with pytest.raises(AuthorizationError, match="revoked release"):
        authorize_rollback(
            rel_v1.release_id,
            target_environment="staging",
            reason="Try revoked",
            confirm=True,
            output_dir=releases_dir,
        )
