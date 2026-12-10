"""Tests for Stage 6 Control Plane APIs: releases, signing, promotions, exports, packages."""

from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker
from tests.control_plane.test_experiments_candidates_api import _seed_run

from modelship.contracts import ArtifactMetadata, DatasetMetadata
from modelship.control_plane.app import create_control_plane_app
from modelship.control_plane.config import ControlPlaneSettings
from modelship.control_plane.repositories.auth_repo import AuthRepository
from modelship.control_plane.security.authentication import hash_password
from modelship.deploy.db import create_db_engine, run_migrations
from modelship.hashing import hash_file
from modelship.receipts.models import TrustPolicy
from modelship.receipts.signing import generate_signing_keypair, save_trust_policy


def _setup_stage6(tmp_path: Path) -> tuple[TestClient, dict[str, str], Path]:
    db_path = tmp_path / "cp_stage6.db"
    db_url = f"sqlite:///{db_path.as_posix()}"
    run_migrations(db_url)

    engine = create_db_engine(db_url)
    sf = sessionmaker(bind=engine, expire_on_commit=False)
    auth_repo = AuthRepository(sf)
    auth_repo.create_user(
        username="operator_user",
        password_hash=hash_password("OperatorPass#123"),
        role="operator",
    )
    auth_repo.create_user(
        username="approver_user",
        password_hash=hash_password("ApproverPass#123"),
        role="approver",
    )
    engine.dispose()

    artifacts_dir = tmp_path / "artifacts"
    data_dir = tmp_path / "data"
    work_dir = tmp_path / "work"
    keys_dir = work_dir / "keys"
    trust_policy_path = work_dir / "trust" / "trust_policy.json"

    _seed_run(artifacts_dir, data_dir)

    save_trust_policy(TrustPolicy(require_signature=True), trust_policy_path=trust_policy_path)
    generate_signing_keypair(
        "release-key-1",
        keys_dir=keys_dir,
        trust_policy_path=trust_policy_path,
        trust_key=True,
    )

    settings = ControlPlaneSettings(
        environment="test",
        database_url=db_url,
        work_dir=work_dir,
        data_dir=data_dir,
        artifacts_dir=artifacts_dir,
        keys_dir=keys_dir,
        trust_policy_path=trust_policy_path,
        jwt_secret="test-secret-stage6-minimum-32-chars!!",
    )
    app = create_control_plane_app(settings)
    client = TestClient(app)
    client.__enter__()

    op_tok = client.post(
        "/v1/auth/login",
        json={"username": "operator_user", "password": "OperatorPass#123"},
    ).json()["access_token"]
    app_tok = client.post(
        "/v1/auth/login",
        json={"username": "approver_user", "password": "ApproverPass#123"},
    ).json()["access_token"]

    return client, {"operator": op_tok, "approver": app_tok}, tmp_path


def test_release_signing_promotion_export_package_and_revocation(tmp_path: Path) -> None:
    client, tokens, root = _setup_stage6(tmp_path)
    try:
        oh = {"Authorization": f"Bearer {tokens['operator']}"}
        ah = {"Authorization": f"Bearer {tokens['approver']}"}

        split_train_path = root / "data" / "pets" / "splits" / "train.json"
        custom_ds = DatasetMetadata(
            name="generic-vision-dataset",
            dataset_version="1.0.0",
            format="image_manifest",
            num_rows=4,
            num_columns=4,
            artifact=ArtifactMetadata(
                relative_path="splits/train.json",
                sha256=hash_file(split_train_path),
                size_bytes=split_train_path.stat().st_size,
                media_type="application/json",
            ),
        ).model_dump(mode="python")

        cand = client.post(
            "/v1/candidates",
            headers=oh,
            json={
                "run_id": "run-tiny-001",
                "candidate_id": "cand-rel-1",
                "dataset_metadata": custom_ds,
            },
        )
        assert cand.status_code == 201, cand.text

        # Run gate evaluation synchronously for deterministic PASS
        gate_job = client.post(
            "/v1/candidates/cand-rel-1/evaluate",
            headers=oh,
            json={
                "gate_config": {"min_accuracy": 0.0, "min_sample_count": 1},
                "device": "cpu",
                "batch_size": 2,
                "async_mode": False,
            },
        )
        assert gate_job.status_code == 202, gate_job.text
        assert gate_job.json()["status"] == "SUCCEEDED"

        # Create immutable release
        rel = client.post(
            "/v1/releases",
            headers=oh,
            json={
                "candidate_id": "cand-rel-1",
                "release_id": "rel-001",
                "release_version": "1.0.0",
            },
        )
        assert rel.status_code == 201, rel.text
        assert rel.json()["status"] == "CREATED"
        assert rel.json()["model_id"] == "generic-vision-classifier"
        assert str(root) not in rel.text

        receipt_resp = client.get("/v1/releases/rel-001/receipt", headers=oh)
        assert receipt_resp.status_code == 200
        assert receipt_resp.json()["receipt"]["release_id"] == "rel-001"

        # Unsigned verify fails trust policy (require_signature=True -> INCOMPLETE)
        unsigned_ver = client.post("/v1/releases/rel-001/verify", headers=oh)
        assert unsigned_ver.status_code == 200
        assert unsigned_ver.json()["verification"]["status"] == "INCOMPLETE"
        assert unsigned_ver.json()["release_status"] == "CREATED"
        assert str(root) not in unsigned_ver.text

        # Operator cannot sign (403)
        denied_sign = client.post(
            "/v1/releases/rel-001/sign",
            headers=oh,
            json={"key_id": "release-key-1"},
        )
        assert denied_sign.status_code == 403

        # Approver signs release -> no private key material returned
        signed = client.post(
            "/v1/releases/rel-001/sign",
            headers=ah,
            json={"key_id": "release-key-1"},
        )
        assert signed.status_code == 200, signed.text
        assert signed.json()["key_id"] == "release-key-1"
        assert "PRIVATE KEY" not in signed.text

        # Verify succeeds and moves status CREATED -> VERIFIED
        verified = client.post("/v1/releases/rel-001/verify", headers=oh)
        assert verified.status_code == 200, verified.text
        assert verified.json()["verification"]["status"] == "VALID"
        assert verified.json()["verification"]["signature_trusted"] is True
        assert verified.json()["release_status"] == "VERIFIED"

        # Separation of duties enforced by server policy: missing or self-approved request rejected
        self_req = client.post(
            "/v1/releases/rel-001/promotion-requests",
            headers=ah,
            json={"target_environment": "staging", "reason": "Self-requested promotion"},
        )
        assert self_req.status_code == 201
        bad_promo = client.post(
            "/v1/releases/rel-001/promotions",
            headers=ah,
            json={
                "target_environment": "staging",
                "reason": "Promote to staging",
                "approval_request_id": self_req.json()["request_id"],
                "confirm": True,
            },
        )
        assert bad_promo.status_code in (400, 403)

        # Operator requests promotion; missing confirm still rejected
        op_req = client.post(
            "/v1/releases/rel-001/promotion-requests",
            headers=oh,
            json={"target_environment": "staging", "reason": "Operator promotion request"},
        )
        assert op_req.status_code == 201
        op_apr_id = op_req.json()["request_id"]

        unconfirmed = client.post(
            "/v1/releases/rel-001/promotions",
            headers=ah,
            json={
                "target_environment": "staging",
                "reason": "Promote to staging",
                "approval_request_id": op_apr_id,
                "confirm": False,
            },
        )
        assert unconfirmed.status_code in (400, 403)

        # Valid promotion with distinct server-authenticated requester/approver succeeds -> 201
        promo = client.post(
            "/v1/releases/rel-001/promotions",
            headers=ah,
            json={
                "target_environment": "staging",
                "reason": "Validated quality gates passed for staging",
                "approval_request_id": op_apr_id,
                "confirm": True,
            },
        )
        assert promo.status_code == 201, promo.text
        promo_id = promo.json()["promotion_id"]
        assert promo.json()["requested_by"] == "operator_user"
        assert promo.json()["approved_by"] == "approver_user"

        # Export to ONNX
        exported = client.post(
            "/v1/exports",
            headers=oh,
            json={"release_id": "rel-001", "export_id": "exp-001"},
        )
        assert exported.status_code == 201, exported.text
        assert exported.json()["validation_status"] == "VALID"

        # Package deployment bundle
        pkg = client.post(
            "/v1/packages",
            headers=oh,
            json={
                "release_id": "rel-001",
                "environment": "staging",
                "export_id": "exp-001",
                "promotion_id": promo_id,
                "package_id": "pkg-001",
            },
        )
        assert pkg.status_code == 201, pkg.text
        assert pkg.json()["environment"] == "staging"

        pkg_ver = client.post("/v1/packages/pkg-001/verify", headers=oh)
        assert pkg_ver.status_code == 200, pkg_ver.text
        assert pkg_ver.json()["verified"] is True

        # Revoke release blocks further export/promotion
        revoked = client.post(
            "/v1/releases/rel-001/revoke",
            headers=ah,
            json={"reason": "Security regression discovered post-staging check"},
        )
        assert revoked.status_code == 200, revoked.text
        assert revoked.json()["status"] == "REVOKED"

        prod_req = client.post(
            "/v1/releases/rel-001/promotion-requests",
            headers=oh,
            json={"target_environment": "production", "reason": "Request production promotion"},
        )
        assert prod_req.status_code == 201
        blocked_promo = client.post(
            "/v1/releases/rel-001/promotions",
            headers=ah,
            json={
                "target_environment": "production",
                "reason": "Should fail after revocation",
                "approval_request_id": prod_req.json()["request_id"],
                "confirm": True,
            },
        )
        assert blocked_promo.status_code in (400, 403, 409)
    finally:
        client.__exit__(None, None, None)


def test_p03_server_enforced_sod_blocks_spoofing_and_supports_solo_config(
    tmp_path: Path,
) -> None:
    """Callers cannot spoof actors/policy; team mode enforces SoD; solo works via server cfg."""
    from tests.control_plane.test_deployments_monitoring_api import _setup_stage78

    client, tokens, _db_url, root, _runtime_ctl = _setup_stage78(tmp_path)
    try:
        vh = {"Authorization": f"Bearer {tokens['viewer']}"}
        oh = {"Authorization": f"Bearer {tokens['operator']}"}
        ah = {"Authorization": f"Bearer {tokens['approver']}"}

        from modelship.contracts import ArtifactMetadata, DatasetMetadata
        from modelship.hashing import hash_file

        split_train = root / "data" / "pets" / "splits" / "train.json"
        ds = DatasetMetadata(
            name="generic-ds",
            dataset_version="1.0.0",
            format="image_manifest",
            num_rows=4,
            num_columns=4,
            artifact=ArtifactMetadata(
                relative_path="splits/train.json",
                sha256=hash_file(split_train),
                size_bytes=split_train.stat().st_size,
                media_type="application/json",
            ),
        ).model_dump(mode="python")

        assert (
            client.post(
                "/v1/candidates",
                headers=oh,
                json={"run_id": "run-tiny-001", "candidate_id": "cand-sod", "dataset_metadata": ds},
            ).status_code
            == 201
        )
        assert (
            client.post(
                "/v1/candidates/cand-sod/evaluate",
                headers=oh,
                json={
                    "gate_config": {"min_accuracy": 0.0, "min_sample_count": 1},
                    "device": "cpu",
                    "async_mode": False,
                },
            ).status_code
            == 202
        )
        assert (
            client.post(
                "/v1/releases",
                headers=oh,
                json={
                    "candidate_id": "cand-sod",
                    "release_id": "rel-sod",
                    "release_version": "1.0.0",
                },
            ).status_code
            == 201
        )
        assert (
            client.post(
                "/v1/releases/rel-sod/sign",
                headers=ah,
                json={"key_id": "key-stage78"},
            ).status_code
            == 200
        )
        assert client.post("/v1/releases/rel-sod/verify", headers=oh).status_code == 200

        # 1. Viewer cannot request or approve promotion / rollback
        assert (
            client.post(
                "/v1/releases/rel-sod/promotion-requests",
                headers=vh,
                json={"target_environment": "staging", "reason": "Viewer forbidden"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/v1/releases/rel-sod/promotions",
                headers=vh,
                json={
                    "target_environment": "staging",
                    "reason": "Viewer forbidden",
                    "confirm": True,
                },
            ).status_code
            == 403
        )

        # 2. Operator cannot approve promotion directly
        op_apr = client.post(
            "/v1/releases/rel-sod/promotion-requests",
            headers=oh,
            json={"target_environment": "staging", "reason": "Operator request"},
        ).json()["request_id"]
        assert (
            client.post(
                "/v1/releases/rel-sod/promotions",
                headers=oh,
                json={
                    "target_environment": "staging",
                    "reason": "Operator cannot approve",
                    "approval_request_id": op_apr,
                    "confirm": True,
                },
            ).status_code
            == 403
        )

        # 3. Callers cannot inject policy_mode, require_distinct_approver, requested_by, approved_by
        for field_name, field_val in (
            ("policy_mode", "solo"),
            ("require_distinct_approver", False),
            ("requested_by", "spoofed_op"),
            ("approved_by", "spoofed_ap"),
        ):
            spoof_resp = client.post(
                "/v1/releases/rel-sod/promotions",
                headers=ah,
                json={
                    "target_environment": "staging",
                    "reason": "Attempt policy downgrade or spoofing",
                    "confirm": True,
                    field_name: field_val,
                },
            )
            assert spoof_resp.status_code == 422, f"{field_name}: {spoof_resp.text}"

        # 4. Omitting approval_request_id fails in server team mode
        no_req = client.post(
            "/v1/releases/rel-sod/promotions",
            headers=ah,
            json={
                "target_environment": "staging",
                "reason": "Missing approval request",
                "confirm": True,
            },
        )
        assert no_req.status_code == 403

        # 5. Distinct authenticated actors succeed and consume the approval request (no replay)
        ok_promo = client.post(
            "/v1/releases/rel-sod/promotions",
            headers=ah,
            json={
                "target_environment": "staging",
                "reason": "Valid distinct actors",
                "approval_request_id": op_apr,
                "confirm": True,
            },
        )
        assert ok_promo.status_code == 201, ok_promo.text
        replay = client.post(
            "/v1/releases/rel-sod/promotions",
            headers=ah,
            json={
                "target_environment": "staging",
                "reason": "Replay consumed request",
                "approval_request_id": op_apr,
                "confirm": True,
            },
        )
        assert replay.status_code == 409
    finally:
        client.__exit__(None, None, None)

    # 6. Server-configured solo mode explicitly allows single approver without approval_request_id
    solo_dir = tmp_path / "solo_cp"
    from fastapi.testclient import TestClient as TC
    from sqlalchemy.orm import sessionmaker
    from tests.control_plane.test_experiments_candidates_api import _seed_run

    from modelship.control_plane.app import create_control_plane_app
    from modelship.control_plane.config import ControlPlaneSettings
    from modelship.control_plane.repositories.auth_repo import AuthRepository
    from modelship.control_plane.security.authentication import hash_password
    from modelship.deploy.db import create_db_engine, run_migrations

    solo_db = f"sqlite+pysqlite:///{(solo_dir / 'solo.db').as_posix()}"
    solo_dir.mkdir(parents=True, exist_ok=True)
    run_migrations(solo_db)
    _seed_run(solo_dir / "artifacts", solo_dir / "data", run_id="run-solo-001")
    eng = create_db_engine(solo_db)
    sf = sessionmaker(bind=eng, expire_on_commit=False)
    try:
        AuthRepository(sf).create_user(
            username="solo_approver",
            password_hash=hash_password("SoloApprover#123"),
            role="approver",
        )
    finally:
        eng.dispose()

    solo_app = create_control_plane_app(
        ControlPlaneSettings(
            environment="test",
            database_url=solo_db,
            work_dir=solo_dir / "work",
            artifacts_dir=solo_dir / "artifacts",
            data_dir=solo_dir / "data",
            jwt_secret="solo-test-secret-key-at-least-32chars",
            authorization_policy_mode="solo",
            require_distinct_approver=False,
        )
    )
    with TC(solo_app) as sc:
        ah_solo = {
            "Authorization": "Bearer "
            + sc.post(
                "/v1/auth/login",
                json={"username": "solo_approver", "password": "SoloApprover#123"},
            ).json()["access_token"]
        }
        split_solo = solo_dir / "data" / "pets" / "splits" / "train.json"
        ds_solo = DatasetMetadata(
            name="solo-ds",
            dataset_version="1.0.0",
            format="image_manifest",
            num_rows=4,
            num_columns=4,
            artifact=ArtifactMetadata(
                relative_path="splits/train.json",
                sha256=hash_file(split_solo),
                size_bytes=split_solo.stat().st_size,
                media_type="application/json",
            ),
        ).model_dump(mode="python")
        assert (
            sc.post(
                "/v1/candidates",
                headers=ah_solo,
                json={
                    "run_id": "run-solo-001",
                    "candidate_id": "cand-s",
                    "dataset_metadata": ds_solo,
                },
            ).status_code
            == 201
        )
        assert (
            sc.post(
                "/v1/candidates/cand-s/evaluate",
                headers=ah_solo,
                json={
                    "gate_config": {"min_accuracy": 0.0, "min_sample_count": 1},
                    "async_mode": False,
                },
            ).status_code
            == 202
        )
        assert (
            sc.post(
                "/v1/releases",
                headers=ah_solo,
                json={"candidate_id": "cand-s", "release_id": "rel-s", "release_version": "1.0.0"},
            ).status_code
            == 201
        )
        assert sc.post("/v1/releases/rel-s/verify", headers=ah_solo).status_code == 200
        solo_promo = sc.post(
            "/v1/releases/rel-s/promotions",
            headers=ah_solo,
            json={"target_environment": "staging", "reason": "Solo server mode", "confirm": True},
        )
        assert solo_promo.status_code == 201, solo_promo.text
        assert solo_promo.json()["requested_by"] == "solo_approver"
        assert solo_promo.json()["approved_by"] == "solo_approver"
