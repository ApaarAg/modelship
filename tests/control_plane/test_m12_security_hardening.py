"""M12 regression tests for production security posture, headers, SoD replay, and safety."""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import update
from sqlalchemy.orm import sessionmaker

from modelship.control_plane.app import create_control_plane_app
from modelship.control_plane.config import ControlPlaneSettings
from modelship.control_plane.db import ControlPlaneApprovalRequestORM, ControlPlaneRollbackORM
from modelship.control_plane.repositories.approval_repo import ApprovalRequestRepository
from modelship.control_plane.repositories.metadata_repo import ControlPlaneMetadataRepository
from modelship.control_plane.services.artifact_store import ArtifactStore
from modelship.control_plane.services.audit_service import AuditService, _sanitize_details
from modelship.deploy.db import create_db_engine, run_migrations
from modelship.exceptions import ConflictError, PersistenceError, SignatureError
from modelship.receipts.signing import generate_signing_keypair, set_key_status, sign_receipt


def test_production_config_rejects_placeholder_secrets_and_weak_team_sod() -> None:
    for placeholder in (
        "replace-with-random-32plus-char-control-plane-secret",
        "dev-only-control-plane-jwt-secret-32chars!",
    ):
        with pytest.raises(ValidationError, match="Placeholder JWT secret"):
            ControlPlaneSettings(environment="production", jwt_secret=placeholder)

    with pytest.raises(ValidationError, match="require_distinct_approver=True"):
        ControlPlaneSettings(
            environment="production",
            jwt_secret="xK9#mP2$vL5@qR8!nW3^yT6&zB1*cD4%",
            authorization_policy_mode="team",
            require_distinct_approver=False,
        )


def test_control_plane_and_serving_emit_security_headers() -> None:
    cp_app = create_control_plane_app(ControlPlaneSettings(environment="test"))
    with TestClient(cp_app) as cp_client:
        resp = cp_client.get("/health/live")
        assert resp.status_code == 200
        assert resp.headers["x-content-type-options"] == "nosniff"
        assert resp.headers["x-frame-options"] == "DENY"
        assert resp.headers["referrer-policy"] == "no-referrer"
        assert resp.headers["cache-control"] == "no-store"

    from modelship.serve.app import create_app as create_serve_app
    from modelship.serve.config import ServingSettings

    serve_app = create_serve_app(ServingSettings())
    with TestClient(serve_app) as serve_client:
        s_resp = serve_client.get("/health/live")
        assert s_resp.status_code == 200
        assert s_resp.headers["x-content-type-options"] == "nosniff"
        assert s_resp.headers["x-frame-options"] == "DENY"
        assert s_resp.headers["referrer-policy"] == "no-referrer"
        assert s_resp.headers["cache-control"] == "no-store"


def test_audit_recursive_redaction() -> None:
    sanitized = _sanitize_details(
        {
            "nested": {
                "api_key": "k-123",
                "credential": "c-123",
                "passphrase": "p-123",
                "safe": "visible",
            },
            "items": [{"private_key": "pem"}, {"authorization": "Bearer abc"}],
        }
    )
    assert sanitized["nested"]["api_key"] == "[REDACTED]"
    assert sanitized["nested"]["credential"] == "[REDACTED]"
    assert sanitized["nested"]["passphrase"] == "[REDACTED]"
    assert sanitized["nested"]["safe"] == "visible"
    assert sanitized["items"][0]["private_key"] == "[REDACTED]"
    assert sanitized["items"][1]["authorization"] == "[REDACTED]"
    assert AuditService(None) is not None


def test_direct_symlink_exclusion(tmp_path: Path) -> None:
    db_url = f"sqlite+pysqlite:///{(tmp_path / 'sym.db').as_posix()}"
    run_migrations(db_url)
    eng = create_db_engine(db_url)
    sf = sessionmaker(bind=eng, expire_on_commit=False)
    try:
        artifacts_dir = tmp_path / "artifacts"
        run_dir = artifacts_dir / "runs" / "run-sym"
        run_dir.mkdir(parents=True)
        (run_dir / "metrics.json").write_text('{"acc": 0.9}', encoding="utf-8")
        outside = tmp_path / "outside_secret.txt"
        outside.write_text("SECRET", encoding="utf-8")
        try:
            (run_dir / "leak.txt").symlink_to(outside)
        except OSError:
            pytest.skip("OS does not allow unprivileged symlink creation.")

        store = ArtifactStore(
            artifacts_dir=artifacts_dir,
            metadata_repo=ControlPlaneMetadataRepository(sf),
        )
        listed = store.list_run_artifacts("run-sym")
        paths = [item["relative_path"] for item in listed]
        assert "metrics.json" in paths
        assert "leak.txt" not in paths
    finally:
        eng.dispose()


def test_approval_expiry_and_concurrent_rollback_authorization_no_duplicate_rows(
    tmp_path: Path,
) -> None:
    from tests.control_plane.test_deployments_monitoring_api import _setup_stage78
    from tests.control_plane.test_experiments_candidates_api import _seed_run
    from tests.control_plane.test_rollbacks_and_e2e import _build_and_deploy_release

    client, tokens, db_url, root, _runtime_ctl = _setup_stage78(tmp_path)
    try:
        oh = {"Authorization": f"Bearer {tokens['operator']}"}
        ah = {"Authorization": f"Bearer {tokens['approver']}"}
        _seed_run(root / "artifacts", root / "data", run_id="run-tiny-002")

        _build_and_deploy_release(
            client,
            oh=oh,
            ah=ah,
            root=root,
            run_id="run-tiny-001",
            candidate_id="cand-m12-1",
            release_id="rel-m12-1",
            release_version="1.0.0",
            export_id="exp-m12-1",
            package_id="pkg-m12-1",
            deployment_id="dep-m12-1",
        )
        _build_and_deploy_release(
            client,
            oh=oh,
            ah=ah,
            root=root,
            run_id="run-tiny-002",
            candidate_id="cand-m12-2",
            release_id="rel-m12-2",
            release_version="2.0.0",
            export_id="exp-m12-2",
            package_id="pkg-m12-2",
            deployment_id="dep-m12-2",
        )

        # 1. Expired approval request is rejected cleanly
        exp_req = client.post(
            "/v1/rollbacks/requests",
            headers=oh,
            json={
                "target_release_id": "rel-m12-1",
                "target_environment": "staging",
                "reason": "Expiry test",
            },
        )
        assert exp_req.status_code == 201
        exp_id = exp_req.json()["request_id"]
        eng = create_db_engine(db_url)
        sf = sessionmaker(bind=eng, expire_on_commit=False)
        try:
            with sf() as session, session.begin():
                session.execute(
                    update(ControlPlaneApprovalRequestORM)
                    .where(ControlPlaneApprovalRequestORM.request_id == exp_id)
                    .values(expires_at=datetime.now(tz=UTC) - timedelta(seconds=5))
                )
        finally:
            eng.dispose()

        expired_resp = client.post(
            "/v1/rollbacks/authorize",
            headers=ah,
            json={
                "target_release_id": "rel-m12-1",
                "target_environment": "staging",
                "reason": "Expired request attempt",
                "approval_request_id": exp_id,
                "confirm": True,
            },
        )
        assert expired_resp.status_code == 409

        # 2. Concurrent authorize_rollback with same approval_request_id creates only 1 rollback row
        conc_req = client.post(
            "/v1/rollbacks/requests",
            headers=oh,
            json={
                "target_release_id": "rel-m12-1",
                "target_environment": "staging",
                "reason": "Concurrent approval replay guard",
            },
        )
        assert conc_req.status_code == 201
        conc_id = conc_req.json()["request_id"]

        barrier = threading.Barrier(2, timeout=10.0)

        def _authorize_once() -> int:
            barrier.wait()
            res = client.post(
                "/v1/rollbacks/authorize",
                headers=ah,
                json={
                    "target_release_id": "rel-m12-1",
                    "target_environment": "staging",
                    "reason": "Concurrent authorize",
                    "approval_request_id": conc_id,
                    "confirm": True,
                },
            )
            return res.status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_authorize_once)
            f2 = pool.submit(_authorize_once)
            codes = sorted([f1.result(), f2.result()])
        assert codes[0] == 201
        assert codes[1] in (403, 409)

        eng2 = create_db_engine(db_url)
        sf2 = sessionmaker(bind=eng2, expire_on_commit=False)
        try:
            with sf2() as session:
                rb_count = session.query(ControlPlaneRollbackORM).count()
                assert rb_count == 1
        finally:
            eng2.dispose()
    finally:
        client.__exit__(None, None, None)


def test_sign_receipt_checks_trust_policy_and_approval_repo_expiry(tmp_path: Path) -> None:
    from tests.test_release_signing import _make_evaluated_candidate

    cand_dir = _make_evaluated_candidate(tmp_path, candidate_id="cand-m12-sign")
    releases_dir = tmp_path / "releases"
    keys_dir = tmp_path / "keys"
    trust_path = tmp_path / "trust" / "trust_policy.json"
    generate_signing_keypair(
        "k-m12", keys_dir=keys_dir, trust_policy_path=trust_path, trust_key=True
    )
    from modelship.receipts.lifecycle import create_release

    rel = create_release(cand_dir, release_version="1.0.0", output_dir=releases_dir)
    set_key_status("k-m12", "retired", keys_dir=keys_dir, trust_policy_path=trust_path)
    # Remove local .meta.json to ensure TrustPolicy check still blocks signing
    (keys_dir / "k-m12.meta.json").unlink()
    with pytest.raises(SignatureError, match="retired"):
        sign_receipt(
            rel.release_id,
            key_id="k-m12",
            keys_dir=keys_dir,
            output_dir=releases_dir,
            trust_policy_path=trust_path,
        )

    db_url = f"sqlite+pysqlite:///{(tmp_path / 'apr_exp.db').as_posix()}"
    run_migrations(db_url)
    eng = create_db_engine(db_url)
    sf = sessionmaker(bind=eng, expire_on_commit=False)
    try:
        meta = ControlPlaneMetadataRepository(sf)
        meta.upsert_model(
            model_id="mdl-exp",
            name="exp-m",
            framework="pytorch",
            task="image_classification",
            latest_version="1.0.0",
        )
        meta.upsert_candidate(
            candidate_id="cand-exp",
            model_id="mdl-exp",
            run_id=None,
            model_version="1.0.0",
            architecture="resnet18",
            framework="pytorch",
            checkpoint_sha256="a" * 64,
            manifest_sha256="c" * 64,
            artifact_uri="artifact://candidates/cand-exp",
            verification_passed=True,
            gate_decision="PASS",
            model_metadata_payload={},
        )
        meta.upsert_release(
            release_id="rel-exp",
            candidate_id="cand-exp",
            model_id="mdl-exp",
            release_version="1.0.0",
            status="VERIFIED",
            receipt_sha256="b" * 64,
            artifact_sha256="a" * 64,
            artifact_uri="artifact://releases/rel-exp",
            receipt_payload={},
        )
        repo = ApprovalRequestRepository(sf)
        req = repo.create_request(
            action_type="PROMOTION",
            target_release_id="rel-exp",
            target_environment="staging",
            requested_by_user_id="u1",
            requested_by_username="op",
            reason="test",
            ttl_seconds=60,
        )
        with sf() as session, session.begin():
            session.execute(
                update(ControlPlaneApprovalRequestORM)
                .where(ControlPlaneApprovalRequestORM.request_id == req["request_id"])
                .values(expires_at=datetime.now(tz=UTC) - timedelta(seconds=1))
            )
        with pytest.raises(ConflictError, match="expired"):
            repo.mark_consumed(str(req["request_id"]), consumed_resource_id="promo-1")
    finally:
        eng.dispose()


def test_rollback_and_promotion_persistence_failure_cleanup_and_no_resurrection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.control_plane.test_deployments_monitoring_api import _setup_stage78
    from tests.control_plane.test_experiments_candidates_api import _seed_run
    from tests.control_plane.test_rollbacks_and_e2e import _build_and_deploy_release

    from modelship.control_plane.repositories.rollback_repo import RollbackRepository

    client, tokens, _db_url, root, _runtime_ctl = _setup_stage78(tmp_path)
    try:
        oh = {"Authorization": f"Bearer {tokens['operator']}"}
        ah = {"Authorization": f"Bearer {tokens['approver']}"}
        _seed_run(root / "artifacts", root / "data", run_id="run-tiny-002")

        _build_and_deploy_release(
            client,
            oh=oh,
            ah=ah,
            root=root,
            run_id="run-tiny-001",
            candidate_id="cand-atom-1",
            release_id="rel-atom-1",
            release_version="1.0.0",
            export_id="exp-atom-1",
            package_id="pkg-atom-1",
            deployment_id="dep-atom-1",
        )
        _build_and_deploy_release(
            client,
            oh=oh,
            ah=ah,
            root=root,
            run_id="run-tiny-002",
            candidate_id="cand-atom-2",
            release_id="rel-atom-2",
            release_version="2.0.0",
            export_id="exp-atom-2",
            package_id="pkg-atom-2",
            deployment_id="dep-atom-2",
        )

        # 1. Rollback auth DB failure rolls back approval consumption & cleans disk
        rb_req = client.post(
            "/v1/rollbacks/requests",
            headers=oh,
            json={
                "target_release_id": "rel-atom-1",
                "target_environment": "staging",
                "reason": "Atomicity test",
            },
        )
        assert rb_req.status_code == 201
        rb_apr_id = rb_req.json()["request_id"]
        rb_reqs_list = client.get("/v1/rollbacks/requests?status=PENDING", headers=ah)
        assert rb_reqs_list.status_code == 200
        assert any(r["request_id"] == rb_apr_id for r in rb_reqs_list.json()["items"])

        def _boom_create_auth(*args: object, **kwargs: object) -> dict[str, object]:
            raise PersistenceError("simulated DB failure after mark_consumed")

        with monkeypatch.context() as mp:
            mp.setattr(RollbackRepository, "create_authorization_record", _boom_create_auth)
            fail_rb = client.post(
                "/v1/rollbacks/authorize",
                headers=ah,
                json={
                    "target_release_id": "rel-atom-1",
                    "target_environment": "staging",
                    "reason": "Should roll back",
                    "approval_request_id": rb_apr_id,
                    "confirm": True,
                },
            )
            assert fail_rb.status_code == 503

        # No orphaned rollback files on disk; list_rollbacks sync cannot resurrect anything
        rb_files = list((root / "artifacts" / "releases" / "rollbacks").glob("*.json"))
        assert rb_files == []
        listed_rb = client.get("/v1/rollbacks", headers=ah)
        assert listed_rb.status_code == 200
        assert listed_rb.json()["items"] == []
        assert listed_rb.json()["pagination"]["total"] == 0

        # Approval request is still PENDING and can be used on retry
        retry_rb = client.post(
            "/v1/rollbacks/authorize",
            headers=ah,
            json={
                "target_release_id": "rel-atom-1",
                "target_environment": "staging",
                "reason": "Retry succeeds",
                "approval_request_id": rb_apr_id,
                "confirm": True,
            },
        )
        assert retry_rb.status_code == 201

        # 2. Promotion persistence failure rolls back approval consumption & restores env file
        assert (
            client.post(
                "/v1/releases",
                headers=oh,
                json={
                    "candidate_id": "cand-atom-2",
                    "release_id": "rel-atom-3",
                    "release_version": "3.0.0",
                },
            ).status_code
            == 201
        )
        assert (
            client.post(
                "/v1/releases/rel-atom-3/sign",
                headers=ah,
                json={"key_id": "key-stage78"},
            ).status_code
            == 200
        )
        assert client.post("/v1/releases/rel-atom-3/verify", headers=oh, json={}).status_code == 200
        promo_req = client.post(
            "/v1/releases/rel-atom-3/promotion-requests",
            headers=oh,
            json={"target_environment": "production", "reason": "Promo atomicity"},
        )
        assert promo_req.status_code == 201
        promo_apr_id = promo_req.json()["request_id"]
        promo_reqs_list = client.get("/v1/promotion-requests?status=PENDING", headers=ah)
        assert promo_reqs_list.status_code == 200
        assert any(r["request_id"] == promo_apr_id for r in promo_reqs_list.json()["items"])

        def _boom_idx_promo(*args: object, **kwargs: object) -> dict[str, object] | None:
            raise PersistenceError("simulated promotion DB failure")

        with monkeypatch.context() as mp:
            mp.setattr(ArtifactStore, "index_promotion_file", _boom_idx_promo)
            fail_promo = client.post(
                "/v1/releases/rel-atom-3/promotions",
                headers=ah,
                json={
                    "target_environment": "production",
                    "reason": "Should fail cleanly",
                    "approval_request_id": promo_apr_id,
                    "activate": True,
                    "confirm": True,
                },
            )
            assert fail_promo.status_code == 503

        assert not (root / "artifacts" / "releases" / "environments" / "production.json").exists()

        # Case 2: Existing valid production.json pointer must retain its exact contents on failure
        prod_ptr = root / "artifacts" / "releases" / "environments" / "production.json"
        prod_ptr.parent.mkdir(parents=True, exist_ok=True)
        original_ptr_text = json.dumps({"release_id": "rel-prev-prod", "environment": "production"})
        prod_ptr.write_text(original_ptr_text, encoding="utf-8")

        with monkeypatch.context() as mp:
            mp.setattr(ArtifactStore, "index_promotion_file", _boom_idx_promo)
            fail_promo_existing = client.post(
                "/v1/releases/rel-atom-3/promotions",
                headers=ah,
                json={
                    "target_environment": "production",
                    "reason": "Should preserve existing production pointer",
                    "approval_request_id": promo_apr_id,
                    "activate": True,
                    "confirm": True,
                },
            )
            assert fail_promo_existing.status_code == 503

        assert prod_ptr.read_text(encoding="utf-8") == original_ptr_text

        retry_promo = client.post(
            "/v1/releases/rel-atom-3/promotions",
            headers=ah,
            json={
                "target_environment": "production",
                "reason": "Retry promo succeeds",
                "approval_request_id": promo_apr_id,
                "activate": True,
                "confirm": True,
            },
        )
        assert retry_promo.status_code == 201
    finally:
        client.__exit__(None, None, None)


def test_execute_rollback_compose_preserves_api_and_complete_execution_does_not_mask(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.control_plane.test_deployments_monitoring_api import _setup_stage78
    from tests.control_plane.test_experiments_candidates_api import _seed_run
    from tests.control_plane.test_rollbacks_and_e2e import _build_and_deploy_release

    from modelship.control_plane.repositories.rollback_repo import RollbackRepository
    from modelship.control_plane.services.rollback_service import RollbackService

    client, tokens, _db_url, root, runtime_ctl = _setup_stage78(tmp_path)
    try:
        oh = {"Authorization": f"Bearer {tokens['operator']}"}
        ah = {"Authorization": f"Bearer {tokens['approver']}"}
        _seed_run(root / "artifacts", root / "data", run_id="run-tiny-002")

        _build_and_deploy_release(
            client,
            oh=oh,
            ah=ah,
            root=root,
            run_id="run-tiny-001",
            candidate_id="cand-dc-1",
            release_id="rel-dc-1",
            release_version="1.0.0",
            export_id="exp-dc-1",
            package_id="pkg-dc-1",
            deployment_id="dep-dc-1",
        )
        _build_and_deploy_release(
            client,
            oh=oh,
            ah=ah,
            root=root,
            run_id="run-tiny-002",
            candidate_id="cand-dc-2",
            release_id="rel-dc-2",
            release_version="2.0.0",
            export_id="exp-dc-2",
            package_id="pkg-dc-2",
            deployment_id="dep-dc-2",
        )

        rb_req = client.post(
            "/v1/rollbacks/requests",
            headers=oh,
            json={
                "target_release_id": "rel-dc-1",
                "target_environment": "staging",
                "reason": "Compose safety",
            },
        )
        assert rb_req.status_code == 201
        rb_auth = client.post(
            "/v1/rollbacks/authorize",
            headers=ah,
            json={
                "target_release_id": "rel-dc-1",
                "target_environment": "staging",
                "reason": "Compose safety",
                "approval_request_id": rb_req.json()["request_id"],
                "confirm": True,
            },
        )
        assert rb_auth.status_code == 201
        rb_id = rb_auth.json()["rollback_id"]

        events: list[tuple[str, str]] = []
        started_ids: list[str] = []
        stopped_ids: list[str] = []
        orig_start = runtime_ctl.start
        orig_stop = runtime_ctl.stop

        def _track_start(*args: object, **kwargs: object) -> object:
            res = orig_start(*args, **kwargs)
            dep_id = str(getattr(res, "deployment_id", "") or kwargs.get("deployment_id") or "")
            started_ids.append(dep_id)
            events.append(("start", dep_id))
            return res

        def _track_stop(dep_id: str) -> dict[str, object]:
            stopped_ids.append(dep_id)
            events.append(("stop", dep_id))
            return orig_stop(dep_id)

        def _fail_env_write(*_a: object, **_kw: object) -> None:
            events.append(("env_write_fail", "staging"))
            raise RuntimeError("env state write failed")

        with monkeypatch.context() as mp:
            mp.setattr(runtime_ctl, "start", _track_start)
            mp.setattr(runtime_ctl, "stop", _track_stop)
            mp.setattr(
                RollbackService,
                "_update_environment_release_state",
                _fail_env_write,
            )
            mp.setattr(
                RollbackRepository,
                "complete_execution",
                lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("DB outage during cleanup")),
            )

            with pytest.raises(RuntimeError, match="env state write failed"):
                client.post(
                    f"/v1/rollbacks/{rb_id}/execute",
                    headers=ah,
                    json={"confirm": True, "mode": "docker-compose"},
                )
        # Replacement runtime must have started BEFORE the injected env-write failure
        assert len(started_ids) == 1
        assert events.index(("start", started_ids[0])) < events.index(("env_write_fail", "staging"))
        # Replacement singleton 'api' container must NOT be stopped
        assert stopped_ids == []
    finally:
        client.__exit__(None, None, None)


def test_cli_and_signing_trust_policy_malformed_and_inconsistent_metadata(tmp_path: Path) -> None:
    from tests.test_release_signing import _make_evaluated_candidate
    from typer.testing import CliRunner

    from modelship.cli.app import app as cli_app
    from modelship.receipts.lifecycle import create_release

    cand_dir = _make_evaluated_candidate(tmp_path, candidate_id="cand-cli-sign")
    releases_dir = tmp_path / "releases"
    keys_dir = tmp_path / "keys"
    trust_path = tmp_path / "trust" / "trust_policy.json"

    generate_signing_keypair(
        "k-untrusted", keys_dir=keys_dir, trust_policy_path=trust_path, trust_key=False
    )
    generate_signing_keypair(
        "k-retired", keys_dir=keys_dir, trust_policy_path=trust_path, trust_key=True
    )
    set_key_status("k-retired", "retired", keys_dir=keys_dir, trust_policy_path=trust_path)
    generate_signing_keypair(
        "k-revoked", keys_dir=keys_dir, trust_policy_path=trust_path, trust_key=True
    )
    set_key_status("k-revoked", "revoked", keys_dir=keys_dir, trust_policy_path=trust_path)
    generate_signing_keypair(
        "k-inconsistent", keys_dir=keys_dir, trust_policy_path=trust_path, trust_key=True
    )
    generate_signing_keypair(
        "k-malformed", keys_dir=keys_dir, trust_policy_path=trust_path, trust_key=True
    )

    generate_signing_keypair(
        "k-trusted", keys_dir=keys_dir, trust_policy_path=trust_path, trust_key=True
    )
    rel = create_release(cand_dir, release_version="1.0.0", output_dir=releases_dir)
    runner = CliRunner()

    expected_diag = {
        "k-untrusted": ("not trusted", "trust policy"),
        "k-retired": ("retired",),
        "k-revoked": ("revoked",),
    }
    for key_id, phrases in expected_diag.items():
        res = runner.invoke(
            cli_app,
            [
                "release",
                "sign",
                rel.release_id,
                "--key-id",
                key_id,
                "--keys-dir",
                str(keys_dir),
                "--output-dir",
                str(releases_dir),
                "--trust-policy",
                str(trust_path),
            ],
        )
        assert res.exit_code == 1
        diag_out = (res.stdout + getattr(res, "stderr", "")).lower()
        assert any(p in diag_out for p in phrases), f"Missing diagnostic for {key_id}: {diag_out}"

    # Positive CLI signing case with active trusted key & --trust-policy
    ok_res = runner.invoke(
        cli_app,
        [
            "release",
            "sign",
            rel.release_id,
            "--key-id",
            "k-trusted",
            "--keys-dir",
            str(keys_dir),
            "--output-dir",
            str(releases_dir),
            "--trust-policy",
            str(trust_path),
        ],
    )
    assert ok_res.exit_code == 0, ok_res.stdout
    assert (releases_dir / rel.release_id / "signature.json").is_file()

    # Malformed .meta.json converts cleanly to SignatureError
    (keys_dir / "k-malformed.meta.json").write_text("{not-json", encoding="utf-8")
    with pytest.raises(SignatureError, match="Malformed key metadata"):
        sign_receipt(
            rel.release_id,
            key_id="k-malformed",
            keys_dir=keys_dir,
            output_dir=releases_dir,
            trust_policy_path=trust_path,
        )

    # Inconsistent metadata (meta active vs mismatched public key) fails closed
    meta_inc = keys_dir / "k-inconsistent.meta.json"
    meta_inc.write_text(
        meta_inc.read_text(encoding="utf-8").replace(
            "-----BEGIN PUBLIC KEY-----", "-----BEGIN PUBLIC KEY-----\\nMISMATCH"
        ),
        encoding="utf-8",
    )
    with pytest.raises(SignatureError, match="Inconsistent key metadata"):
        sign_receipt(
            rel.release_id,
            key_id="k-inconsistent",
            keys_dir=keys_dir,
            output_dir=releases_dir,
            trust_policy_path=trust_path,
        )


def test_security_headers_on_413_errors_cors_streaming() -> None:
    from fastapi.responses import StreamingResponse

    cp_app = create_control_plane_app(
        ControlPlaneSettings(
            environment="test",
            max_request_bytes=1024,
            cors_origins=["https://ui.example.com"],
        )
    )

    @cp_app.get("/_test_stream")
    def _stream() -> StreamingResponse:
        return StreamingResponse(iter([b"chunk1", b"chunk2"]), media_type="text/plain")

    with TestClient(cp_app) as cp_client:
        # 413 early middleware response
        r413 = cp_client.post("/v1/auth/login", content=b"x" * 2048)
        assert r413.status_code == 413
        for hdr, val in (
            ("x-content-type-options", "nosniff"),
            ("x-frame-options", "DENY"),
            ("referrer-policy", "no-referrer"),
            ("cache-control", "no-store"),
        ):
            assert r413.headers[hdr] == val

        # Routed error (401)
        r401 = cp_client.get("/v1/experiments")
        assert r401.status_code == 401
        assert r401.headers["x-content-type-options"] == "nosniff"
        assert r401.headers["cache-control"] == "no-store"

        # CORS preflight
        rcors = cp_client.options(
            "/v1/experiments",
            headers={
                "Origin": "https://ui.example.com",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert rcors.status_code == 200
        assert rcors.headers["x-frame-options"] == "DENY"

        # Streaming response
        rstream = cp_client.get("/_test_stream")
        assert rstream.status_code == 200
        assert rstream.headers["x-content-type-options"] == "nosniff"


def test_nested_symlink_exclusion(tmp_path: Path) -> None:
    # Nested symlinked subdirectory escaping run_dir is skipped without aborting
    db_url = f"sqlite+pysqlite:///{(tmp_path / 'nested_sym.db').as_posix()}"
    run_migrations(db_url)
    eng = create_db_engine(db_url)
    sf = sessionmaker(bind=eng, expire_on_commit=False)
    try:
        artifacts_dir = tmp_path / "artifacts"
        run_dir = artifacts_dir / "runs" / "run-nested-sym"
        run_dir.mkdir(parents=True)
        (run_dir / "good.json").write_text('{"ok": true}', encoding="utf-8")
        outside_dir = tmp_path / "outside_dir"
        outside_dir.mkdir()
        (outside_dir / "secret.txt").write_text("TOP_SECRET", encoding="utf-8")
        try:
            (run_dir / "nested_link").symlink_to(outside_dir, target_is_directory=True)
        except OSError:
            pytest.skip("OS does not allow unprivileged symlink creation.")

        store = ArtifactStore(
            artifacts_dir=artifacts_dir,
            metadata_repo=ControlPlaneMetadataRepository(sf),
        )
        listed = store.list_run_artifacts("run-nested-sym")
        paths = [item["relative_path"] for item in listed]
        assert "good.json" in paths
        assert all("secret.txt" not in p for p in paths)
    finally:
        eng.dispose()


@pytest.mark.postgres
def test_pg_concurrent_rollback_authorization_at_validation_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Coordinate two concurrent rollback authorizations at validation before consumption."""
    import os

    from tests.test_release_signing import _make_evaluated_candidate

    from modelship.control_plane.repositories.approval_repo import ApprovalRequestRepository
    from modelship.control_plane.repositories.rollback_repo import RollbackRepository
    from modelship.control_plane.schemas.rollbacks import AuthorizeRollbackRequest
    from modelship.control_plane.services.audit_service import AuditService
    from modelship.control_plane.services.rollback_service import RollbackService
    from modelship.deploy.repository import DeploymentRepository
    from modelship.exceptions import AuthorizationError, ConflictError
    from modelship.receipts.lifecycle import create_release, verify_release

    pg_url = os.environ.get("MODELSHIP_TEST_POSTGRES_URL", "").strip()
    if not pg_url:
        if os.environ.get("MODELSHIP_REQUIRE_POSTGRES", "").strip() == "1":
            pytest.fail("MODELSHIP_REQUIRE_POSTGRES=1 but MODELSHIP_TEST_POSTGRES_URL is unset.")
        pytest.skip("PostgreSQL integration tests require MODELSHIP_TEST_POSTGRES_URL.")

    run_migrations(pg_url)
    eng = create_db_engine(pg_url)
    sf = sessionmaker(bind=eng, expire_on_commit=False)
    try:
        cand_dir = _make_evaluated_candidate(tmp_path, candidate_id="cand-pg-rb-val")
        releases_dir = tmp_path / "artifacts" / "releases"
        rel = create_release(cand_dir, release_version="1.0.0", output_dir=releases_dir)
        verify_release(rel.release_id, candidate_dir=cand_dir, output_dir=releases_dir)

        meta = ControlPlaneMetadataRepository(sf)
        store = ArtifactStore(artifacts_dir=tmp_path / "artifacts", metadata_repo=meta)
        store.sync_releases()

        approval_repo = ApprovalRequestRepository(sf)
        apr = approval_repo.create_request(
            action_type="ROLLBACK",
            target_release_id=rel.release_id,
            target_environment="staging",
            requested_by_user_id="usr-op-pg",
            requested_by_username="op-pg",
            reason="Concurrent PG validation test",
            ttl_seconds=120,
        )
        apr_id = str(apr["request_id"])

        svc = RollbackService(
            rollback_repo=RollbackRepository(sf),
            metadata_repo=meta,
            deployment_repo=DeploymentRepository(sf),
            artifact_store=store,
            audit_service=AuditService(None),
            database_url=pg_url,
            keys_dir=tmp_path / "keys",
            trust_policy_path=tmp_path / "trust" / "trust_policy.json",
            rollback_lock=threading.Lock(),
            runtime_controller=None,
            approval_repo=approval_repo,
        )

        orig_validate = ApprovalRequestRepository.validate_request_for_approval
        val_barrier = threading.Barrier(2, timeout=10.0)

        def _sync_validate(
            self: ApprovalRequestRepository, *args: object, **kwargs: object
        ) -> dict[str, object]:
            res = orig_validate(self, *args, **kwargs)
            val_barrier.wait()
            return res

        monkeypatch.setattr(
            ApprovalRequestRepository, "validate_request_for_approval", _sync_validate
        )

        def _run_auth(idx: int) -> tuple[str, str]:
            try:
                out = svc.authorize_rollback(
                    AuthorizeRollbackRequest(
                        target_release_id=rel.release_id,
                        target_environment="staging",
                        reason=f"Concurrent auth {idx}",
                        confirm=True,
                        approval_request_id=apr_id,
                    ),
                    actor_id=f"usr-app-{idx}",
                    actor_username=f"app-{idx}",
                    actor_role="approver",
                    request_id=f"req-pg-{idx}",
                )
                return ("ok", str(out["rollback_id"]))
            except (ConflictError, AuthorizationError) as exc:
                return ("rejected", str(exc))

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = [f.result() for f in (pool.submit(_run_auth, 1), pool.submit(_run_auth, 2))]

        ok_rows = [o for o in outcomes if o[0] == "ok"]
        rejected_rows = [o for o in outcomes if o[0] == "rejected"]
        assert len(ok_rows) == 1
        assert len(rejected_rows) == 1
        _rows, total_rb = RollbackRepository(sf).list_rollbacks(environment="staging")
        assert total_rb == 1
    finally:
        eng.dispose()
