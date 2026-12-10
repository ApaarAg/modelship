"""Tests for Stage 9 Safe Rollback Execution Engine and full HTTP Control Plane lifecycle E2E."""

from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.orm import sessionmaker
from tests.control_plane.test_deployments_monitoring_api import (
    _FakeRuntimeController,
    _setup_stage78,
)
from tests.control_plane.test_experiments_candidates_api import _seed_run

from modelship.contracts import ArtifactMetadata, DatasetMetadata
from modelship.control_plane.db import ControlPlaneRollbackORM
from modelship.deploy.db import create_db_engine
from modelship.deploy.models import DeploymentRecord
from modelship.deploy.repository import SQLAlchemyPersistenceAdapter
from modelship.exceptions import ServingError
from modelship.hashing import hash_file
from modelship.monitor.models import PredictionOutcomeItem
from modelship.receipts.models import TrustPolicy


class _FailingRuntimeController(_FakeRuntimeController):
    """RuntimeController double that fails target startup cleanly for safety tests."""

    def start(self, **kwargs) -> DeploymentRecord:  # type: ignore[override]
        raise ServingError("Simulated target runtime health check timeout.")


def _custom_dataset_payload(root: Path) -> dict:
    split_train_path = root / "data" / "pets" / "splits" / "train.json"
    return DatasetMetadata(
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


def _build_and_deploy_release(
    client: TestClient,
    *,
    oh: dict[str, str],
    ah: dict[str, str],
    root: Path,
    run_id: str,
    candidate_id: str,
    release_id: str,
    release_version: str,
    export_id: str,
    package_id: str,
    deployment_id: str,
) -> None:
    ds_payload = _custom_dataset_payload(root)
    assert (
        client.post(
            "/v1/candidates",
            headers=oh,
            json={
                "run_id": run_id,
                "candidate_id": candidate_id,
                "model_version": release_version,
                "dataset_metadata": ds_payload,
            },
        ).status_code
        == 201
    )
    assert (
        client.post(
            f"/v1/candidates/{candidate_id}/evaluate",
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
                "candidate_id": candidate_id,
                "release_id": release_id,
                "release_version": release_version,
            },
        ).status_code
        == 201
    )
    assert (
        client.post(
            f"/v1/releases/{release_id}/sign",
            headers=ah,
            json={"key_id": "key-stage78"},
        ).status_code
        == 200
    )
    assert client.post(f"/v1/releases/{release_id}/verify", headers=oh).status_code == 200
    apr = client.post(
        f"/v1/releases/{release_id}/promotion-requests",
        headers=oh,
        json={"target_environment": "staging", "reason": f"Request promotion of {release_id}"},
    )
    assert apr.status_code == 201, apr.text
    assert (
        client.post(
            f"/v1/releases/{release_id}/promotions",
            headers=ah,
            json={
                "target_environment": "staging",
                "reason": f"Promote {release_id} to staging",
                "approval_request_id": apr.json()["request_id"],
                "confirm": True,
                "activate": True,
            },
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/v1/exports",
            headers=oh,
            json={"release_id": release_id, "export_id": export_id},
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/v1/packages",
            headers=oh,
            json={
                "release_id": release_id,
                "environment": "staging",
                "export_id": export_id,
                "package_id": package_id,
            },
        ).status_code
        == 201
    )
    dep = client.post(
        "/v1/deployments",
        headers=oh,
        json={
            "package_id": package_id,
            "environment": "staging",
            "deployment_id": deployment_id,
        },
    )
    assert dep.status_code == 201, dep.text


def test_full_http_lifecycle_and_safe_rollback_execution(tmp_path: Path) -> None:
    client, tokens, db_url, root, runtime_ctl = _setup_stage78(tmp_path)
    try:
        vh = {"Authorization": f"Bearer {tokens['viewer']}"}
        oh = {"Authorization": f"Bearer {tokens['operator']}"}
        ah = {"Authorization": f"Bearer {tokens['approver']}"}

        # Seed a second run v2
        _seed_run(root / "artifacts", root / "data", run_id="run-tiny-002")

        # Deploy release v1 then supersede with v2 over HTTP
        _build_and_deploy_release(
            client,
            oh=oh,
            ah=ah,
            root=root,
            run_id="run-tiny-001",
            candidate_id="cand-rb-1",
            release_id="rel-rb-1",
            release_version="1.0.0",
            export_id="exp-rb-1",
            package_id="pkg-rb-1",
            deployment_id="dep-rb-v1",
        )
        _build_and_deploy_release(
            client,
            oh=oh,
            ah=ah,
            root=root,
            run_id="run-tiny-002",
            candidate_id="cand-rb-2",
            release_id="rel-rb-2",
            release_version="2.0.0",
            export_id="exp-rb-2",
            package_id="pkg-rb-2",
            deployment_id="dep-rb-v2",
        )

        # Record a prediction + degraded delayed accuracy on v2 -> alert raised
        now = datetime.now(tz=UTC)
        adapter = SQLAlchemyPersistenceAdapter(db_url)
        try:
            adapter.record_prediction(
                prediction_id="pred-v2-1",
                deployment_id="dep-rb-v2",
                release_id="rel-rb-2",
                model_version="2.0.0",
                request_id="req-v2-1",
                requested_at=now,
                completed_at=now,
                latency_ms=42.0,
                status="SUCCESS",
                batch_size=1,
                predicted_outcomes=[
                    PredictionOutcomeItem(
                        sample_index=0,
                        task="classification",
                        predicted_value="beagle",
                        confidence=0.88,
                    )
                ],
            )
        finally:
            adapter.close()

        assert (
            client.post(
                "/v1/monitoring/labels",
                headers=oh,
                json={"labels": [{"prediction_id": "pred-v2-1", "true_label": "abyssinian"}]},
            ).status_code
            == 200
        )
        perf_eval = client.post(
            "/v1/monitoring/performance/evaluate",
            headers=oh,
            json={"deployment_id": "dep-rb-v2", "min_samples": 1, "evaluate_alerts": True},
        )
        assert perf_eval.status_code == 200
        assert perf_eval.json()["performance"]["metrics"]["accuracy"] == 0.0

        # Active deployment is v2
        assert (
            client.get("/v1/deployments/active?environment=staging", headers=vh).json()[
                "release_id"
            ]
            == "rel-rb-2"
        )

        # Operator cannot authorize rollback (403)
        assert (
            client.post(
                "/v1/rollbacks/authorize",
                headers=oh,
                json={
                    "target_release_id": "rel-rb-1",
                    "target_environment": "staging",
                    "reason": "Latency regression on v2",
                    "confirm": True,
                },
            ).status_code
            == 403
        )

        # Operator requests rollback; approver authorizes back to rel-rb-1 with server SoD
        rb_req = client.post(
            "/v1/rollbacks/requests",
            headers=oh,
            json={
                "target_release_id": "rel-rb-1",
                "target_environment": "staging",
                "reason": "Accuracy degraded after deploying v2",
            },
        )
        assert rb_req.status_code == 201, rb_req.text
        auth_rb = client.post(
            "/v1/rollbacks/authorize",
            headers=ah,
            json={
                "target_release_id": "rel-rb-1",
                "target_environment": "staging",
                "reason": "Accuracy degraded after deploying v2",
                "approval_request_id": rb_req.json()["request_id"],
                "confirm": True,
            },
        )
        assert auth_rb.status_code == 201, auth_rb.text
        rb_id = auth_rb.json()["rollback_id"]
        assert auth_rb.json()["requested_by"] == "operator_user"
        assert auth_rb.json()["approved_by"] == "approver_user"
        assert auth_rb.json()["execution_status"] == "NOT_EXECUTED"

        # Execute without confirm=True rejected cleanly
        unconfirmed = client.post(
            f"/v1/rollbacks/{rb_id}/execute",
            headers=ah,
            json={"confirm": False},
        )
        assert unconfirmed.status_code in (400, 403, 422)

        # Operator cannot execute rollback (403)
        assert (
            client.post(
                f"/v1/rollbacks/{rb_id}/execute",
                headers=oh,
                json={"confirm": True},
            ).status_code
            == 403
        )

        # Failed runtime check preserves v2 ACTIVE and marks rollback FAILED
        app = client.app
        app.state.cp_state.runtime_controller = _FailingRuntimeController()  # type: ignore[attr-defined]
        failed_exec = client.post(
            f"/v1/rollbacks/{rb_id}/execute",
            headers=ah,
            json={"confirm": True},
        )
        assert failed_exec.status_code >= 400
        assert (
            client.get("/v1/deployments/active?environment=staging", headers=vh).json()[
                "deployment_id"
            ]
            == "dep-rb-v2"
        )
        rb_after_fail = client.get(f"/v1/rollbacks/{rb_id}", headers=vh).json()
        assert rb_after_fail["execution_status"] == "FAILED"

        # Restore working runtime controller and execute rollback cleanly
        app.state.cp_state.runtime_controller = runtime_ctl  # type: ignore[attr-defined]
        executed = client.post(
            f"/v1/rollbacks/{rb_id}/execute",
            headers=ah,
            json={"confirm": True},
        )
        assert executed.status_code == 200, executed.text
        rb_done = executed.json()
        assert rb_done["auth_status"] == "CONSUMED"
        assert rb_done["execution_status"] == "SUCCEEDED"
        assert rb_done["previous_deployment_id"] == "dep-rb-v2"
        new_dep_id = rb_done["executed_deployment_id"]
        assert new_dep_id is not None
        assert "dep-rb-v2" in runtime_ctl.stopped_ids

        # Active deployment & active release now reflect rel-rb-1
        active_now = client.get("/v1/deployments/active?environment=staging", headers=vh).json()
        assert active_now["deployment_id"] == new_dep_id
        assert active_now["release_id"] == "rel-rb-1"

        rel1 = client.get("/v1/releases/rel-rb-1", headers=vh).json()
        rel2 = client.get("/v1/releases/rel-rb-2", headers=vh).json()
        assert rel1["status"] == "ACTIVE"
        assert rel2["status"] == "SUPERSEDED"

        # Replay of CONSUMED rollback rejected with 409 Conflict
        replay = client.post(
            f"/v1/rollbacks/{rb_id}/execute",
            headers=ah,
            json={"confirm": True},
        )
        assert replay.status_code == 409

        # Audit log contains authorize + failed + succeeded rollback events
        audit_resp = client.get("/v1/audit-logs?resource_type=rollback", headers=ah)
        assert audit_resp.status_code == 200
        actions = [(row["action"], row["outcome"]) for row in audit_resp.json()["items"]]
        assert ("rollback.authorize", "SUCCESS") in actions
        assert ("rollback.execute", "FAILED") in actions
        assert ("rollback.execute", "SUCCESS") in actions
    finally:
        client.__exit__(None, None, None)


def test_rollback_blocks_tampered_auth_revoked_release_and_concurrency(tmp_path: Path) -> None:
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
            candidate_id="cand-t1",
            release_id="rel-t1",
            release_version="1.0.0",
            export_id="exp-t1",
            package_id="pkg-t1",
            deployment_id="dep-t1",
        )
        _build_and_deploy_release(
            client,
            oh=oh,
            ah=ah,
            root=root,
            run_id="run-tiny-002",
            candidate_id="cand-t2",
            release_id="rel-t2",
            release_version="2.0.0",
            export_id="exp-t2",
            package_id="pkg-t2",
            deployment_id="dep-t2",
        )

        # Authorize rollback to rel-t1
        rb_req = client.post(
            "/v1/rollbacks/requests",
            headers=oh,
            json={
                "target_release_id": "rel-t1",
                "target_environment": "staging",
                "reason": "Operator rollback request",
            },
        )
        assert rb_req.status_code == 201
        auth_rb = client.post(
            "/v1/rollbacks/authorize",
            headers=ah,
            json={
                "target_release_id": "rel-t1",
                "target_environment": "staging",
                "reason": "Safety test rollback",
                "approval_request_id": rb_req.json()["request_id"],
                "confirm": True,
            },
        )
        assert auth_rb.status_code == 201
        rb_id = auth_rb.json()["rollback_id"]

        # Tamper rollback receipt JSON on disk -> execution fails safely
        rb_file = root / "artifacts" / "releases" / "rollbacks" / f"{rb_id}.json"
        rb_file.write_text(rb_file.read_text(encoding="utf-8") + " ", encoding="utf-8")
        tamper_resp = client.post(
            f"/v1/rollbacks/{rb_id}/execute",
            headers=ah,
            json={"confirm": True},
        )
        assert tamper_resp.status_code in (400, 403, 422)

        # Simulate concurrent IN_PROGRESS lock -> 409 Conflict
        engine = create_db_engine(db_url)
        sf = sessionmaker(bind=engine, expire_on_commit=False)
        with sf() as session, session.begin():
            session.execute(
                update(ControlPlaneRollbackORM)
                .where(ControlPlaneRollbackORM.rollback_id == rb_id)
                .values(execution_status="IN_PROGRESS")
            )
        engine.dispose()

        busy_resp = client.post(
            f"/v1/rollbacks/{rb_id}/execute",
            headers=ah,
            json={"confirm": True},
        )
        assert busy_resp.status_code == 409

        # Revoke rel-t1 -> attempting new rollback authorization fails cleanly
        assert (
            client.post(
                "/v1/releases/rel-t1/revoke",
                headers=ah,
                json={"reason": "Compromised weights"},
            ).status_code
            == 200
        )
        rev_req = client.post(
            "/v1/rollbacks/requests",
            headers=oh,
            json={
                "target_release_id": "rel-t1",
                "target_environment": "staging",
                "reason": "Should fail after release revocation",
            },
        )
        assert rev_req.status_code == 201
        revoked_auth = client.post(
            "/v1/rollbacks/authorize",
            headers=ah,
            json={
                "target_release_id": "rel-t1",
                "target_environment": "staging",
                "reason": "Should fail because revoked",
                "approval_request_id": rev_req.json()["request_id"],
                "confirm": True,
            },
        )
        assert revoked_auth.status_code in (400, 403, 422)
    finally:
        client.__exit__(None, None, None)
        _ = TrustPolicy  # explicit reference check


def test_p03_authoritative_db_state_overrides_stale_env_file(tmp_path: Path) -> None:
    """Rollback authorization must observe authoritative DB ACTIVE deployment, not stale JSON."""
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
            candidate_id="cand-sb-1",
            release_id="rel-sb-1",
            release_version="1.0.0",
            export_id="exp-sb-1",
            package_id="pkg-sb-1",
            deployment_id="dep-sb-1",
        )
        _build_and_deploy_release(
            client,
            oh=oh,
            ah=ah,
            root=root,
            run_id="run-tiny-002",
            candidate_id="cand-sb-2",
            release_id="rel-sb-2",
            release_version="2.0.0",
            export_id="exp-sb-2",
            package_id="pkg-sb-2",
            deployment_id="dep-sb-2",
        )

        # Corrupt legacy environments/staging.json with stale rel-sb-1 pointer
        env_file = root / "artifacts" / "releases" / "environments" / "staging.json"
        env_file.write_text(
            '{"environment": "staging", "active_release_id": "rel-sb-1"}',
            encoding="utf-8",
        )

        rb_req = client.post(
            "/v1/rollbacks/requests",
            headers=oh,
            json={
                "target_release_id": "rel-sb-1",
                "target_environment": "staging",
                "reason": "Verify DB overrides stale env file",
            },
        )
        assert rb_req.status_code == 201
        auth_rb = client.post(
            "/v1/rollbacks/authorize",
            headers=ah,
            json={
                "target_release_id": "rel-sb-1",
                "target_environment": "staging",
                "reason": "Rollback from DB active rel-sb-2 to rel-sb-1",
                "approval_request_id": rb_req.json()["request_id"],
                "confirm": True,
            },
        )
        assert auth_rb.status_code == 201, auth_rb.text
        assert auth_rb.json()["current_active_release_id"] == "rel-sb-2"
    finally:
        client.__exit__(None, None, None)


def test_p05b_real_local_rollback_non_colliding_handoff_and_failure_preservation(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """Real live local-uvicorn rollback avoids port collisions and preserves active on failure."""
    import socket
    import urllib.request

    from modelship.control_plane.app import create_control_plane_app
    from modelship.control_plane.config import ControlPlaneSettings
    from modelship.control_plane.repositories.auth_repo import AuthRepository
    from modelship.control_plane.security.authentication import hash_password
    from modelship.deploy.db import run_migrations
    from modelship.deploy.manager import stop_local_deployment
    from modelship.receipts.models import TrustPolicy
    from modelship.receipts.signing import generate_signing_keypair, save_trust_policy

    monkeypatch.setenv("MODELSHIP_WORK_DIR", str(tmp_path / "work"))
    db_path = tmp_path / "cp_live_rb.db"
    db_url = f"sqlite+pysqlite:///{db_path.as_posix()}"
    run_migrations(db_url)
    _seed_run(tmp_path / "artifacts", tmp_path / "data", run_id="run-tiny-001")
    _seed_run(tmp_path / "artifacts", tmp_path / "data", run_id="run-tiny-002")

    from modelship.contracts import PreprocessSpec, PreprocessStep

    valid_pp = PreprocessSpec(
        pipeline_name="pets-resnet18-imagenet-224",
        steps=[
            PreprocessStep(
                name="exif_and_rgb",
                kind="image_decode",
                params={"color_mode": "RGB", "exif_transpose": True},
            ),
            PreprocessStep(name="resize_shorter_side", kind="resize", params={"shorter_side": 256}),
            PreprocessStep(name="center_crop", kind="crop", params={"width": 224, "height": 224}),
            PreprocessStep(
                name="imagenet_normalize",
                kind="normalize",
                params={"preset": "IMAGENET1K_V1", "rescale_0_1": True},
            ),
        ],
    )
    for rid in ("run-tiny-001", "run-tiny-002"):
        (tmp_path / "artifacts" / "runs" / rid / "preprocess_spec.json").write_text(
            valid_pp.to_canonical_json(), encoding="utf-8"
        )

    eng = create_db_engine(db_url)
    sf = sessionmaker(bind=eng, expire_on_commit=False)
    try:
        auth_repo = AuthRepository(sf)
        auth_repo.create_user(
            username="op_live", password_hash=hash_password("OperatorPass#123"), role="operator"
        )
        auth_repo.create_user(
            username="ap_live", password_hash=hash_password("ApproverPass#123"), role="approver"
        )
    finally:
        eng.dispose()

    keys_dir = tmp_path / "keys"
    trust_path = tmp_path / "trust" / "trust_policy.json"
    generate_signing_keypair(
        "k-live", keys_dir=keys_dir, trust_policy_path=trust_path, trust_key=True
    )
    from modelship.receipts.signing import load_trust_policy

    save_trust_policy(
        load_trust_policy(trust_policy_path=trust_path).model_copy(
            update={"require_signature": True}
        ),
        trust_policy_path=trust_path,
    )
    _ = TrustPolicy

    app = create_control_plane_app(
        ControlPlaneSettings(
            environment="test",
            database_url=db_url,
            work_dir=tmp_path / "work",
            artifacts_dir=tmp_path / "artifacts",
            data_dir=tmp_path / "data",
            keys_dir=keys_dir,
            trust_policy_path=trust_path,
            jwt_secret="live-rollback-test-secret-32-chars!!",
        )
    )

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        live_port = int(s.getsockname()[1])

    client = TestClient(app)
    client.__enter__()
    created_deps: list[str] = []
    try:
        oh = {
            "Authorization": "Bearer "
            + client.post(
                "/v1/auth/login", json={"username": "op_live", "password": "OperatorPass#123"}
            ).json()["access_token"]
        }
        ah = {
            "Authorization": "Bearer "
            + client.post(
                "/v1/auth/login", json={"username": "ap_live", "password": "ApproverPass#123"}
            ).json()["access_token"]
        }
        ds_payload = _custom_dataset_payload(tmp_path)

        # Build release v1 and v2; package both
        for idx, run_id in ((1, "run-tiny-001"), (2, "run-tiny-002")):
            cid = f"cand-live-{idx}"
            rid = f"rel-live-{idx}"
            eid = f"exp-live-{idx}"
            pid = f"pkg-live-{idx}"
            client.post(
                "/v1/candidates",
                headers=oh,
                json={"run_id": run_id, "candidate_id": cid, "dataset_metadata": ds_payload},
            )
            client.post(
                f"/v1/candidates/{cid}/evaluate",
                headers=oh,
                json={
                    "gate_config": {"min_accuracy": 0.0, "min_sample_count": 1},
                    "async_mode": False,
                },
            )
            client.post(
                "/v1/releases",
                headers=oh,
                json={"candidate_id": cid, "release_id": rid, "release_version": f"{idx}.0.0"},
            )
            client.post(f"/v1/releases/{rid}/sign", headers=ah, json={"key_id": "k-live"})
            client.post(f"/v1/releases/{rid}/verify", headers=oh)
            apr = client.post(
                f"/v1/releases/{rid}/promotion-requests",
                headers=oh,
                json={"target_environment": "staging", "reason": f"Promote v{idx}"},
            ).json()["request_id"]
            client.post(
                f"/v1/releases/{rid}/promotions",
                headers=ah,
                json={
                    "target_environment": "staging",
                    "reason": f"Approve v{idx}",
                    "approval_request_id": apr,
                    "confirm": True,
                    "activate": True,
                },
            )
            client.post("/v1/exports", headers=oh, json={"release_id": rid, "export_id": eid})
            client.post(
                "/v1/packages",
                headers=oh,
                json={
                    "release_id": rid,
                    "environment": "staging",
                    "export_id": eid,
                    "package_id": pid,
                },
            )

        # Start REAL local-uvicorn deployment v2 on live_port
        dep2 = client.post(
            "/v1/deployments",
            headers=oh,
            json={
                "package_id": "pkg-live-2",
                "environment": "staging",
                "deployment_id": "dep-live-v2",
                "mode": "local-uvicorn",
                "host": "127.0.0.1",
                "port": live_port,
            },
        )
        assert dep2.status_code == 201, dep2.text
        created_deps.append("dep-live-v2")
        with urllib.request.urlopen(f"http://127.0.0.1:{live_port}/health/ready", timeout=3) as r:
            assert r.status == 200

        # Execute REAL rollback to v1 passing the ALREADY OCCUPIED live_port -> automatic handoff!
        rb_req = client.post(
            "/v1/rollbacks/requests",
            headers=oh,
            json={
                "target_release_id": "rel-live-1",
                "target_environment": "staging",
                "reason": "Roll back v2 on occupied port",
            },
        ).json()["request_id"]
        rb_auth = client.post(
            "/v1/rollbacks/authorize",
            headers=ah,
            json={
                "target_release_id": "rel-live-1",
                "target_environment": "staging",
                "reason": "Authorize real handoff rollback",
                "approval_request_id": rb_req,
                "confirm": True,
            },
        )
        assert rb_auth.status_code == 201, rb_auth.text
        rb_id = rb_auth.json()["rollback_id"]

        # Real-runtime replacement startup failure (invalid serving config in child env) must
        # fail execution cleanly while keeping v2 ACTIVE and serving on live_port.
        with monkeypatch.context() as mp:
            mp.setenv("MODELSHIP_SERVE_MAX_REQUEST_BYTES", "1")
            failed_exec = client.post(
                f"/v1/rollbacks/{rb_id}/execute",
                headers=ah,
                json={
                    "confirm": True,
                    "mode": "local-uvicorn",
                    "host": "127.0.0.1",
                    "port": live_port,
                },
            )
        assert failed_exec.status_code >= 400
        assert (
            client.get(f"/v1/rollbacks/{rb_id}", headers=ah).json()["execution_status"] == "FAILED"
        )
        active_after_fail = client.get(
            "/v1/deployments/active?environment=staging", headers=ah
        ).json()
        assert active_after_fail["deployment_id"] == "dep-live-v2"
        assert active_after_fail["release_id"] == "rel-live-2"
        with urllib.request.urlopen(
            f"http://127.0.0.1:{live_port}/health/ready", timeout=3
        ) as r_stay:
            assert r_stay.status == 200
            r_stay_data = __import__("json").loads(r_stay.read().decode("utf-8"))
            assert r_stay_data["deployment_id"] == "dep-live-v2"

        # Now execute REAL rollback to v1 passing occupied live_port -> automatic handoff!
        rb_exec = client.post(
            f"/v1/rollbacks/{rb_id}/execute",
            headers=ah,
            json={"confirm": True, "mode": "local-uvicorn", "host": "127.0.0.1", "port": live_port},
        )
        assert rb_exec.status_code == 200, rb_exec.text
        rb_data = rb_exec.json()
        assert rb_data["execution_status"] == "SUCCEEDED"
        new_dep_id = rb_data["executed_deployment_id"]
        created_deps.append(new_dep_id)

        active = client.get("/v1/deployments/active?environment=staging", headers=ah).json()
        assert active["deployment_id"] == new_dep_id
        assert active["release_id"] == "rel-live-1"
        handoff_port = active["deployment_metadata"]["port"]
        assert handoff_port != live_port
        with urllib.request.urlopen(
            f"http://127.0.0.1:{handoff_port}/health/ready", timeout=3
        ) as r2:
            assert r2.status == 200
            r2_data = __import__("json").loads(r2.read().decode("utf-8"))
            assert r2_data["release_id"] == "rel-live-1"
    finally:
        import contextlib

        for dep_id in created_deps:
            with contextlib.suppress(Exception):
                stop_local_deployment(dep_id)
        client.__exit__(None, None, None)
