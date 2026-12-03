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
    assert (
        client.post(
            f"/v1/releases/{release_id}/promotions",
            headers=ah,
            json={
                "target_environment": "staging",
                "reason": f"Promote {release_id} to staging",
                "requested_by": "operator_user",
                "approved_by": "approver_user",
                "policy_mode": "team",
                "require_distinct_approver": True,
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

        # Approver authorizes rollback back to rel-rb-1 with SoD
        auth_rb = client.post(
            "/v1/rollbacks/authorize",
            headers=ah,
            json={
                "target_release_id": "rel-rb-1",
                "target_environment": "staging",
                "reason": "Accuracy degraded after deploying v2",
                "requested_by": "operator_user",
                "approved_by": "approver_user",
                "policy_mode": "team",
                "require_distinct_approver": True,
                "confirm": True,
            },
        )
        assert auth_rb.status_code == 201, auth_rb.text
        rb_id = auth_rb.json()["rollback_id"]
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
        auth_rb = client.post(
            "/v1/rollbacks/authorize",
            headers=ah,
            json={
                "target_release_id": "rel-t1",
                "target_environment": "staging",
                "reason": "Safety test rollback",
                "requested_by": "operator_user",
                "approved_by": "approver_user",
                "policy_mode": "team",
                "require_distinct_approver": True,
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
        revoked_auth = client.post(
            "/v1/rollbacks/authorize",
            headers=ah,
            json={
                "target_release_id": "rel-t1",
                "target_environment": "staging",
                "reason": "Should fail because revoked",
                "requested_by": "operator_user",
                "approved_by": "approver_user",
                "policy_mode": "team",
                "require_distinct_approver": True,
                "confirm": True,
            },
        )
        assert revoked_auth.status_code in (400, 403, 422)
    finally:
        client.__exit__(None, None, None)
        _ = TrustPolicy  # explicit reference check
