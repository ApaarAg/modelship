"""Tests for Stage 7-8 Control Plane APIs: deployments, predictions, monitoring, drift, alerts."""

import socket
import urllib.request
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from tests.control_plane.test_experiments_candidates_api import _seed_run

from modelship.contracts import ArtifactMetadata, DatasetMetadata
from modelship.control_plane.app import create_control_plane_app
from modelship.control_plane.config import ControlPlaneSettings
from modelship.control_plane.repositories.auth_repo import AuthRepository
from modelship.control_plane.schemas.deployments import CreateDeploymentRequest
from modelship.control_plane.schemas.rollbacks import ExecuteRollbackRequest
from modelship.control_plane.security.authentication import hash_password
from modelship.deploy.db import create_db_engine, run_migrations
from modelship.deploy.manager import deploy_start, stop_local_deployment
from modelship.deploy.models import DeploymentRecord, PersistenceMode
from modelship.deploy.package import verify_deployment_package
from modelship.deploy.repository import SQLAlchemyPersistenceAdapter
from modelship.hashing import hash_file
from modelship.monitor.models import (
    DeploymentMetricsSummary,
    InputBatchSummary,
    LatencyPercentiles,
    MonitoringSnapshotRecord,
    NumericFeatureSummary,
    PredictionBatchSummary,
    PredictionOutcomeItem,
    ReferenceProfile,
)
from modelship.monitor.repository import MonitoringRepository
from modelship.receipts.models import TrustPolicy
from modelship.receipts.signing import generate_signing_keypair, save_trust_policy
from modelship.serve.config import ServingSettings


class _FakeRuntimeController:
    """In-memory RuntimeController activating verified packages cleanly in HTTP tests."""

    def __init__(self) -> None:
        self.started_ids: list[str] = []
        self.stopped_ids: list[str] = []
        self.started_persistence_modes: dict[str, str] = {}

    def start(
        self,
        *,
        package_dir: Path,
        environment: str,
        deployment_id: str | None,
        database_url: str,
        mode: str,
        host: str,
        port: int,
        persistence_mode: str,
        keys_dir: Path,
        trust_policy: TrustPolicy,
        trust_policy_path: Path | None = None,
        require_signature: bool = False,
    ) -> DeploymentRecord:
        manifest = verify_deployment_package(
            package_dir,
            keys_dir=keys_dir,
            trust_policy=trust_policy,
        )
        dep_id = deployment_id or f"dep-{environment}-{uuid.uuid4().hex[:8]}"
        adapter = SQLAlchemyPersistenceAdapter(database_url)
        try:
            adapter.deployments.create_deployment(
                deployment_id=dep_id,
                release_id=manifest.release_id,
                export_id=manifest.export_id,
                promotion_id=manifest.promotion_id,
                environment=environment,
                package_digest_sha256=hash_file(package_dir / "manifest.json"),
                runtime_backend=manifest.serving_config.runtime_backend,
                runtime_version="onnxruntime-test",
                status="PENDING",
                deployment_metadata={
                    "package_id": manifest.package_id,
                    "package_dir": str(package_dir),
                    "mode": mode,
                    "host": host,
                    "port": port,
                    "persistence_mode": persistence_mode,
                    "task": manifest.model_metadata.task,
                    "class_labels": ["abyssinian", "beagle"],
                },
            )
            adapter.deployments.mark_deploying(dep_id)
            rec = adapter.deployments.mark_active(dep_id)
        finally:
            adapter.close()
        self.started_ids.append(dep_id)
        self.started_persistence_modes[dep_id] = persistence_mode
        return rec

    def stop(self, deployment_id: str) -> dict[str, object]:
        self.stopped_ids.append(deployment_id)
        return {"deployment_id": deployment_id, "stopped": True, "mode": "fake"}


def _setup_stage78(
    tmp_path: Path,
) -> tuple[TestClient, dict[str, str], str, Path, _FakeRuntimeController]:
    db_path = tmp_path / "cp_stage78.db"
    db_url = f"sqlite:///{db_path.as_posix()}"
    run_migrations(db_url)

    engine = create_db_engine(db_url)
    from sqlalchemy.orm import sessionmaker

    sf = sessionmaker(bind=engine, expire_on_commit=False)
    auth_repo = AuthRepository(sf)
    auth_repo.create_user(
        username="viewer_user",
        password_hash=hash_password("ViewerPass#123"),
        role="viewer",
    )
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
        "key-stage78",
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
        jwt_secret="test-secret-stage78-minimum-32-chars!!",
    )
    app = create_control_plane_app(settings)
    runtime_ctl = _FakeRuntimeController()
    app.state.cp_state.runtime_controller = runtime_ctl
    client = TestClient(app)
    client.__enter__()

    tokens: dict[str, str] = {}
    for role_name, uname, pwd in (
        ("viewer", "viewer_user", "ViewerPass#123"),
        ("operator", "operator_user", "OperatorPass#123"),
        ("approver", "approver_user", "ApproverPass#123"),
    ):
        tokens[role_name] = client.post(
            "/v1/auth/login",
            json={"username": uname, "password": pwd},
        ).json()["access_token"]

    return client, tokens, db_url, tmp_path, runtime_ctl


def _prepare_verified_package(
    client: TestClient,
    tokens: dict[str, str],
    root: Path,
    *,
    suffix: str,
) -> str:
    oh = {"Authorization": f"Bearer {tokens['operator']}"}
    ah = {"Authorization": f"Bearer {tokens['approver']}"}
    cand_id = f"cand-{suffix}"
    rel_id = f"rel-{suffix}"
    exp_id = f"exp-{suffix}"
    pkg_id = f"pkg-{suffix}"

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

    assert (
        client.post(
            "/v1/candidates",
            headers=oh,
            json={
                "run_id": "run-tiny-001",
                "candidate_id": cand_id,
                "dataset_metadata": custom_ds,
            },
        ).status_code
        == 201
    )
    assert (
        client.post(
            f"/v1/candidates/{cand_id}/evaluate",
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
                "candidate_id": cand_id,
                "release_id": rel_id,
                "release_version": "1.0.0",
            },
        ).status_code
        == 201
    )
    assert (
        client.post(
            f"/v1/releases/{rel_id}/sign",
            headers=ah,
            json={"key_id": "key-stage78"},
        ).status_code
        == 200
    )
    assert client.post(f"/v1/releases/{rel_id}/verify", headers=oh).status_code == 200
    apr = client.post(
        f"/v1/releases/{rel_id}/promotion-requests",
        headers=oh,
        json={
            "target_environment": "staging",
            "reason": "Operator requests staging promotion",
        },
    )
    assert apr.status_code == 201, apr.text
    assert (
        client.post(
            f"/v1/releases/{rel_id}/promotions",
            headers=ah,
            json={
                "target_environment": "staging",
                "reason": "Staging promotion for deployment test",
                "approval_request_id": apr.json()["request_id"],
                "confirm": True,
            },
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/v1/exports",
            headers=oh,
            json={"release_id": rel_id, "export_id": exp_id},
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/v1/packages",
            headers=oh,
            json={
                "release_id": rel_id,
                "environment": "staging",
                "export_id": exp_id,
                "package_id": pkg_id,
            },
        ).status_code
        == 201
    )
    return pkg_id


def test_deployments_predictions_and_monitoring_flow(tmp_path: Path) -> None:
    client, tokens, db_url, root, runtime_ctl = _setup_stage78(tmp_path)
    try:
        vh = {"Authorization": f"Bearer {tokens['viewer']}"}
        oh = {"Authorization": f"Bearer {tokens['operator']}"}

        # Prepare verified release + ONNX export + deployment package
        pkg_id = _prepare_verified_package(client, tokens, root, suffix="78")

        # 1. Viewer denied deployment creation (403)
        assert (
            client.post(
                "/v1/deployments",
                headers=vh,
                json={"package_id": pkg_id, "environment": "staging"},
            ).status_code
            == 403
        )

        # 2. Operator deploys verified package -> 201
        dep_resp = client.post(
            "/v1/deployments",
            headers=oh,
            json={"package_id": pkg_id, "environment": "staging", "deployment_id": "dep-78"},
        )
        assert dep_resp.status_code == 201, dep_resp.text
        dep_json = dep_resp.json()
        assert dep_json["deployment_id"] == "dep-78"
        assert dep_json["status"] == "ACTIVE"
        assert runtime_ctl.started_persistence_modes["dep-78"] == "serve_unrecorded"
        assert str(tmp_path) not in dep_resp.text

        active_resp = client.get("/v1/deployments/active?environment=staging", headers=vh)
        assert active_resp.status_code == 200
        assert active_resp.json()["deployment_id"] == "dep-78"

        # 3. Record synthetic predictions + snapshot in DB (simulating ONNX serving node)
        now = datetime.now(tz=UTC)
        adapter = SQLAlchemyPersistenceAdapter(db_url)
        try:
            for idx in range(2):
                adapter.record_prediction(
                    prediction_id=f"pred-{idx}",
                    deployment_id="dep-78",
                    release_id="rel-78",
                    model_version="1.0.0",
                    request_id=f"req-{idx}",
                    requested_at=now - timedelta(seconds=5 - idx),
                    completed_at=now - timedelta(seconds=5 - idx) + timedelta(milliseconds=25),
                    latency_ms=25.0,
                    status="SUCCESS",
                    batch_size=1,
                    predicted_outcomes=[
                        PredictionOutcomeItem(
                            sample_index=0,
                            task="classification",
                            predicted_value="abyssinian" if idx == 0 else "beagle",
                            confidence=0.9,
                        )
                    ],
                )
        finally:
            adapter.close()

        mon_repo = MonitoringRepository(db_url)
        mon_repo.record_snapshot(
            MonitoringSnapshotRecord(
                snapshot_id="snap-78-1",
                deployment_id="dep-78",
                release_id="rel-78",
                environment="staging",
                captured_at=now.isoformat(),
                metrics=DeploymentMetricsSummary(
                    deployment_id="dep-78",
                    release_id="rel-78",
                    environment="staging",
                    model_version="1.0.0",
                    task="classification",
                    total_requests=2,
                    successful_predictions=2,
                    failed_predictions=0,
                    total_items=2,
                    persistence_failures=0,
                    error_rate=0.0,
                    throughput_rps=0.5,
                    latency=LatencyPercentiles(
                        sample_count=2,
                        p50_ms=25.0,
                        p95_ms=25.0,
                        p99_ms=25.0,
                        mean_ms=25.0,
                    ),
                    deployment_available=True,
                    captured_at=now.isoformat(),
                ),
            )
        )

        # Predictions API returns paginated metadata
        preds = client.get("/v1/predictions?deployment_id=dep-78", headers=vh)
        assert preds.status_code == 200
        assert preds.json()["pagination"]["total"] == 2
        pred_one = client.get("/v1/predictions/pred-0", headers=vh)
        assert pred_one.status_code == 200
        assert pred_one.json()["latency_ms"] == 25.0

        # 4. Ingest delayed labels (Viewer rejected, Operator succeeds)
        assert (
            client.post(
                "/v1/monitoring/labels",
                headers=vh,
                json={"labels": [{"prediction_id": "pred-0", "true_label": "abyssinian"}]},
            ).status_code
            == 403
        )
        lbl_resp = client.post(
            "/v1/monitoring/labels",
            headers=oh,
            json={
                "labels": [
                    {"prediction_id": "pred-0", "true_label": "abyssinian"},
                    {"prediction_id": "pred-1", "true_label": "abyssinian"},
                ]
            },
        )
        assert lbl_resp.status_code == 200, lbl_resp.text
        assert lbl_resp.json()["ingested_count"] == 2

        # Evaluate delayed performance (accuracy = 0.5 -> triggers PERFORMANCE_DEGRADATION alert!)
        perf_resp = client.post(
            "/v1/monitoring/performance/evaluate",
            headers=oh,
            json={
                "deployment_id": "dep-78",
                "task": "classification",
                "min_samples": 1,
                "evaluate_alerts": True,
            },
        )
        assert perf_resp.status_code == 200, perf_resp.text
        assert perf_resp.json()["performance"]["metrics"]["accuracy"] == 0.5
        assert len(perf_resp.json()["alerts_evaluated"]) >= 1

        # 5. Evaluate input & prediction drift -> WARNING/CRITICAL alerts persisted
        ref_profile = ReferenceProfile(
            reference_id="ref-78",
            release_id="rel-78",
            model_name="generic-vision-classifier",
            model_version="1.0.0",
            task="classification",
            input_summary=InputBatchSummary(
                adapter_name="vision",
                sample_count=100,
                features={
                    "brightness": NumericFeatureSummary(
                        feature_name="brightness",
                        sample_count=100,
                        valid_count=100,
                        missing_count=0,
                        non_finite_count=0,
                        min_value=0.0,
                        max_value=1.0,
                        mean=0.5,
                        std=0.1,
                        bin_edges=[0.0, 0.5, 1.0],
                        bin_counts=[50, 50],
                    )
                },
            ),
            prediction_summary=PredictionBatchSummary(
                adapter_name="classification",
                task="classification",
                sample_count=100,
                valid_count=100,
                missing_count=0,
                non_finite_count=0,
                predicted_class_counts={"abyssinian": 50, "beagle": 50},
            ),
            created_at=now.isoformat(),
        )
        cur_in = InputBatchSummary(
            adapter_name="vision",
            sample_count=40,
            features={
                "brightness": NumericFeatureSummary(
                    feature_name="brightness",
                    sample_count=40,
                    valid_count=40,
                    missing_count=0,
                    non_finite_count=0,
                    min_value=0.0,
                    max_value=1.0,
                    mean=0.9,
                    std=0.05,
                    bin_edges=[0.0, 0.5, 1.0],
                    bin_counts=[2, 38],
                )
            },
        )
        cur_pred = PredictionBatchSummary(
            adapter_name="classification",
            task="classification",
            sample_count=40,
            valid_count=40,
            missing_count=0,
            non_finite_count=0,
            predicted_class_counts={"abyssinian": 39, "beagle": 1},
        )

        drift_resp = client.post(
            "/v1/monitoring/drift/evaluate",
            headers=oh,
            json={
                "deployment_id": "dep-78",
                "scope": "both",
                "reference_profile": ref_profile.model_dump(mode="json"),
                "current_input": cur_in.model_dump(mode="json"),
                "current_prediction": cur_pred.model_dump(mode="json"),
                "drift_thresholds": {"min_samples": 10},
                "evaluate_alerts": True,
            },
        )
        assert drift_resp.status_code == 200, drift_resp.text
        assert drift_resp.json()["input_drift"]["status"] == "CRITICAL"
        assert drift_resp.json()["prediction_drift"]["status"] == "CRITICAL"

        # 6. Monitoring status, alerts listing, resolution
        status_resp = client.get("/v1/monitoring/status?deployment_id=dep-78", headers=vh)
        assert status_resp.status_code == 200
        assert status_resp.json()["overall_health"] == "CRITICAL"
        assert status_resp.json()["open_alert_count"] >= 1

        alerts_resp = client.get(
            "/v1/monitoring/alerts?deployment_id=dep-78&status=OPEN",
            headers=vh,
        )
        assert alerts_resp.status_code == 200
        alert_items = alerts_resp.json()["items"]
        assert len(alert_items) >= 1
        first_alert_id = alert_items[0]["alert_id"]

        resolved = client.post(
            f"/v1/monitoring/alerts/{first_alert_id}/resolve",
            headers=oh,
            json={"note": "Acknowledged by SRE operator"},
        )
        assert resolved.status_code == 200
        assert resolved.json()["status"] == "RESOLVED"

        # Snapshots, drift, performance paginated list endpoints
        snaps_resp = client.get("/v1/monitoring/snapshots?deployment_id=dep-78", headers=vh)
        assert snaps_resp.status_code == 200
        drifts_resp = client.get("/v1/monitoring/drift?deployment_id=dep-78", headers=vh)
        assert drifts_resp.status_code == 200
        perfs_resp = client.get("/v1/monitoring/performance?deployment_id=dep-78", headers=vh)
        assert perfs_resp.status_code == 200

        # 7. Stop deployment -> runtime stopped + SUPERSEDED in DB
        stopped = client.post("/v1/deployments/dep-78/stop", headers=oh)
        assert stopped.status_code == 200
        assert stopped.json()["stopped"] is True
        assert stopped.json()["status"] == "SUPERSEDED"
        assert "dep-78" in runtime_ctl.stopped_ids
    finally:
        client.__exit__(None, None, None)


def test_p01_persistence_mode_contract_and_live_startup(tmp_path: Path, monkeypatch) -> None:
    """Default & explicit persistence_mode contracts must match ServingSettings and start live."""
    default_dep = CreateDeploymentRequest(package_id="pkg-demo")
    default_rb = ExecuteRollbackRequest(confirm=True)
    assert default_dep.persistence_mode == "serve_unrecorded"
    assert default_rb.persistence_mode == "serve_unrecorded"

    for valid_mode in ("serve_unrecorded", "fail_closed"):
        d_req = CreateDeploymentRequest(package_id="pkg-demo", persistence_mode=valid_mode)
        r_req = ExecuteRollbackRequest(confirm=True, persistence_mode=valid_mode)
        assert d_req.persistence_mode == valid_mode
        assert r_req.persistence_mode == valid_mode
        settings = ServingSettings(
            package_dir=tmp_path,
            persistence_mode=d_req.persistence_mode,
        )
        assert settings.persistence_mode == valid_mode

    assert PersistenceMode == CreateDeploymentRequest.model_fields["persistence_mode"].annotation
    assert PersistenceMode == ExecuteRollbackRequest.model_fields["persistence_mode"].annotation

    client, tokens, _db_url, root, runtime_ctl = _setup_stage78(tmp_path)
    try:
        oh = {"Authorization": f"Bearer {tokens['operator']}"}
        ah = {"Authorization": f"Bearer {tokens['approver']}"}

        # Invalid modes (including removed "serve_with_outcomes") are rejected with 422
        for bad_mode in ("serve_with_outcomes", "serve_persist_best_effort", "invalid"):
            bad_dep = client.post(
                "/v1/deployments",
                headers=oh,
                json={"package_id": "pkg-demo", "persistence_mode": bad_mode},
            )
            assert bad_dep.status_code == 422, bad_dep.text

            bad_rb = client.post(
                "/v1/rollbacks/rb-nonexistent/execute",
                headers=ah,
                json={"confirm": True, "persistence_mode": bad_mode},
            )
            assert bad_rb.status_code == 422, bad_rb.text

        # Verify Control Plane forwards omitted (default) & explicit "fail_closed" to runtime
        pkg_p01_id = _prepare_verified_package(client, tokens, root, suffix="p01")

        dep_omit = client.post(
            "/v1/deployments",
            headers=oh,
            json={
                "package_id": pkg_p01_id,
                "environment": "staging",
                "deployment_id": "dep-p01-default",
            },
        )
        assert dep_omit.status_code == 201, dep_omit.text
        assert runtime_ctl.started_persistence_modes["dep-p01-default"] == "serve_unrecorded"
        assert client.post("/v1/deployments/dep-p01-default/stop", headers=oh).status_code == 200

        dep_fc = client.post(
            "/v1/deployments",
            headers=oh,
            json={
                "package_id": pkg_p01_id,
                "environment": "staging",
                "deployment_id": "dep-p01-fail-closed",
                "persistence_mode": "fail_closed",
            },
        )
        assert dep_fc.status_code == 201, dep_fc.text
        assert runtime_ctl.started_persistence_modes["dep-p01-fail-closed"] == "fail_closed"
    finally:
        client.__exit__(None, None, None)

    # Start a real serving process using the default Control Plane persistence_mode
    from tests.test_deployment_package import _setup_promoted_export

    live_root = tmp_path / "live_p01"
    ctx = _setup_promoted_export(live_root, environment="staging")
    pkgs_dir = live_root / "packages"
    trust_path = live_root / "trust" / "policy.json"
    db_path = live_root / "deploy_live.db"
    live_db_url = f"sqlite+pysqlite:///{db_path.as_posix()}"
    run_migrations(live_db_url)

    save_trust_policy(ctx["trust_policy"], trust_policy_path=trust_path)

    from modelship.deploy.package import create_deployment_package

    pkg_dir, _manifest = create_deployment_package(
        ctx["rel"].release_id,
        environment="staging",
        package_id="pkg-live-p01",
        output_dir=pkgs_dir,
        releases_dir=ctx["releases_dir"],
        exports_dir=ctx["exports_dir"],
        keys_dir=ctx["keys_dir"],
        trust_policy=ctx["trust_policy"],
    )
    monkeypatch.setenv("MODELSHIP_WORK_DIR", str(live_root))
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        free_port = int(s.getsockname()[1])

    rec = deploy_start(
        pkg_dir,
        environment="staging",
        mode="local-uvicorn",
        database_url=live_db_url,
        host="127.0.0.1",
        port=free_port,
        persistence_mode=default_dep.persistence_mode,
        keys_dir=ctx["keys_dir"],
        trust_policy_path=trust_path,
        require_signature=True,
        deployment_id="dep-live-p01",
    )
    try:
        assert rec.status == "ACTIVE"
        with urllib.request.urlopen(
            f"http://127.0.0.1:{free_port}/health/ready", timeout=3
        ) as resp:
            assert resp.status == 200
    finally:
        stop_local_deployment("dep-live-p01")
