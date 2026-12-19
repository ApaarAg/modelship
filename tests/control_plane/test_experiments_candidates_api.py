"""Tests for Stage 4-5 Control Plane APIs: experiments, runs, models, candidates, gates, jobs."""

import json
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from modelship.contracts import (
    ArtifactMetadata,
    DatasetMetadata,
    FeatureSpec,
    ModelIOSpec,
    ModelMetadata,
    PreprocessSpec,
    PreprocessStep,
)
from modelship.control_plane.app import create_control_plane_app
from modelship.control_plane.config import ControlPlaneSettings
from modelship.control_plane.repositories.auth_repo import AuthRepository
from modelship.control_plane.security.authentication import hash_password
from modelship.deploy.db import create_db_engine, run_migrations
from modelship.hashing import hash_file
from modelship.train.architectures import build_architecture
from modelship.train.checkpoint import save_checkpoint_safetensors


def _seed_sample_dataset(data_dir: Path) -> dict[str, str]:
    img_dir = data_dir / "pets" / "extracted" / "images"
    splits_dir = data_dir / "pets" / "splits"
    img_dir.mkdir(parents=True, exist_ok=True)
    splits_dir.mkdir(parents=True, exist_ok=True)

    train_items = []
    test_items = []
    for idx, label_name in enumerate(["abyssinian", "beagle", "abyssinian", "beagle"]):
        label_idx = 0 if label_name == "abyssinian" else 1
        img_path = img_dir / f"sample_{idx}.jpg"
        Image.new("RGB", (64, 64), color=(idx * 50, 80, 120)).save(img_path, format="JPEG")
        entry = {
            "sample_id": f"sample_{idx}",
            "relative_path": f"images/sample_{idx}.jpg",
            "label_idx": label_idx,
            "class_name": label_name,
        }
        train_items.append(entry)
        test_items.append(entry)

    digests: dict[str, str] = {}
    for split_name, rows in (
        ("train", train_items),
        ("val", test_items),
        ("test", test_items),
        ("gate", test_items),
    ):
        split_file = splits_dir / f"{split_name}.json"
        split_file.write_text(
            json.dumps({"split": split_name, "samples": rows}, indent=2),
            encoding="utf-8",
        )
        digests[split_name] = hash_file(split_file)
    return digests


def _seed_run(artifacts_dir: Path, data_dir: Path, run_id: str = "run-tiny-001") -> None:
    digests = _seed_sample_dataset(data_dir)
    run_dir = artifacts_dir / "runs" / run_id
    ckpt_dir = run_dir / "checkpoints"
    ckpt_dir.mkdir(parents=True, exist_ok=True)

    model = build_architecture("custom_cnn", num_classes=2, pretrained=False)
    ckpt_path = ckpt_dir / "best.safetensors"
    save_checkpoint_safetensors(
        model,
        ckpt_path,
        metadata={"run_id": run_id, "architecture": "custom_cnn", "num_classes": "2"},
    )
    ckpt_sha = hash_file(ckpt_path)

    model_meta = ModelMetadata(
        name="generic-vision-classifier",
        model_version="0.1.0",
        framework="pytorch",
        task="classification",
        io_spec=ModelIOSpec(
            inputs=[FeatureSpec(name="pixel_values", dtype="float32", shape=[-1, 3, 224, 224])],
            outputs=[FeatureSpec(name="logits", dtype="float32", shape=[-1, 2])],
        ),
    )
    (run_dir / "model_metadata.json").write_text(model_meta.to_canonical_json(), encoding="utf-8")

    preprocess_spec = PreprocessSpec(
        pipeline_name="standard_rgb_224",
        steps=[
            PreprocessStep(name="resize_shorter_side", kind="vision", params={"shorter_side": 256}),
            PreprocessStep(name="center_crop", kind="vision", params={"width": 224, "height": 224}),
            PreprocessStep(
                name="imagenet_normalize", kind="vision", params={"preset": "IMAGENET1K_V1"}
            ),
        ],
    )
    (run_dir / "preprocess_spec.json").write_text(
        preprocess_spec.to_canonical_json(), encoding="utf-8"
    )
    (run_dir / "class_to_idx.json").write_text(
        json.dumps({"abyssinian": 0, "beagle": 1}, indent=2),
        encoding="utf-8",
    )
    (run_dir / "training_config.json").write_text(
        json.dumps(
            {
                "experiment_name": "vision-baseline",
                "architecture": "custom_cnn",
                "epochs": 1,
                "lr": 0.001,
                "data_dir": str(data_dir),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (run_dir / "run_summary.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "experiment_name": "vision-baseline",
                "architecture": "custom_cnn",
                "mlflow_run_id": "mlflow-run-123",
                "checkpoint_sha256": ckpt_sha,
                "best_epoch": 1,
                "best_val_accuracy": 0.75,
                "best_val_loss": 0.42,
                "duration_seconds": 3.5,
                "started_at": "2026-04-10T10:00:00+00:00",
                "completed_at": "2026-04-10T10:00:03+00:00",
                "hyperparameters": {"lr": 0.001, "epochs": 1},
                "eval_val": {"accuracy": 0.75, "macro_f1": 0.71},
                "split_manifest_digests": digests,
                "checkpoints": {
                    "best": {
                        "path": str(ckpt_path),
                        "relative_path": "checkpoints/best.safetensors",
                        "sha256": ckpt_sha,
                    }
                },
                "files": {"best_checkpoint": str(ckpt_path)},
            },
            indent=2,
        ),
        encoding="utf-8",
    )


def _setup_client(tmp_path: Path) -> tuple[TestClient, dict[str, str], Path]:
    db_path = tmp_path / "cp_stage45.db"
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
    engine.dispose()

    artifacts_dir = tmp_path / "artifacts"
    data_dir = tmp_path / "data"
    _seed_run(artifacts_dir, data_dir)

    settings = ControlPlaneSettings(
        environment="test",
        database_url=db_url,
        work_dir=tmp_path / "work",
        data_dir=data_dir,
        artifacts_dir=artifacts_dir,
        jwt_secret="test-secret-stage45-minimum-32-chars!!",
    )
    app = create_control_plane_app(settings)
    client = TestClient(app)
    client.__enter__()

    viewer_tok = client.post(
        "/v1/auth/login",
        json={"username": "viewer_user", "password": "ViewerPass#123"},
    ).json()["access_token"]
    op_tok = client.post(
        "/v1/auth/login",
        json={"username": "operator_user", "password": "OperatorPass#123"},
    ).json()["access_token"]

    return client, {"viewer": viewer_tok, "operator": op_tok}, artifacts_dir


def test_experiments_models_candidates_and_gate_job_flow(tmp_path: Path) -> None:
    client, tokens, _artifacts_dir = _setup_client(tmp_path)
    try:
        vh = {"Authorization": f"Bearer {tokens['viewer']}"}
        oh = {"Authorization": f"Bearer {tokens['operator']}"}

        # 1. Experiments & runs discovery without host filesystem leaks
        exp_resp = client.get("/v1/experiments", headers=vh)
        assert exp_resp.status_code == 200
        exp_items = exp_resp.json()["items"]
        assert len(exp_items) == 1
        assert exp_items[0]["experiment_id"] == "vision-baseline"

        exp_detail = client.get("/v1/experiments/vision-baseline", headers=vh)
        assert exp_detail.status_code == 200
        assert exp_detail.json()["run_count"] == 1

        runs_resp = client.get("/v1/experiments/vision-baseline/runs", headers=vh)
        assert runs_resp.status_code == 200
        assert runs_resp.json()["items"][0]["run_id"] == "run-tiny-001"
        assert runs_resp.json()["items"][0]["artifact_uri"] == "artifact://runs/run-tiny-001"

        metrics_resp = client.get("/v1/runs/run-tiny-001/metrics", headers=vh)
        assert metrics_resp.status_code == 200
        assert metrics_resp.json()["metrics"]["best_val_accuracy"] == 0.75

        artifacts_resp = client.get("/v1/runs/run-tiny-001/artifacts", headers=vh)
        assert artifacts_resp.status_code == 200
        artifact_uris = [item["artifact_uri"] for item in artifacts_resp.json()["items"]]
        assert "artifact://runs/run-tiny-001/checkpoints/best.safetensors" in artifact_uris
        # Ensure host tmp_path is never exposed
        assert str(tmp_path) not in artifacts_resp.text

        models_resp = client.get("/v1/models", headers=vh)
        assert models_resp.status_code == 200
        assert models_resp.json()["items"][0]["model_id"] == "generic-vision-classifier"

        model_detail = client.get("/v1/models/generic-vision-classifier", headers=vh)
        assert model_detail.status_code == 200
        assert len(model_detail.json()["recent_runs"]) == 1

        # 2. Viewer cannot create candidate or evaluate gate (403)
        split_train_path = _artifacts_dir.parent / "data" / "pets" / "splits" / "train.json"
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

        denied = client.post(
            "/v1/candidates",
            headers=vh,
            json={
                "run_id": "run-tiny-001",
                "candidate_id": "cand-001",
                "dataset_metadata": custom_ds,
            },
        )
        assert denied.status_code == 403

        # Path traversal attempt rejected safely
        bad_id = client.post(
            "/v1/candidates",
            headers=oh,
            json={"run_id": "../etc", "candidate_id": "cand-bad"},
        )
        assert bad_id.status_code in (400, 422)

        # 3. Operator creates candidate -> 201
        created = client.post(
            "/v1/candidates",
            headers=oh,
            json={
                "run_id": "run-tiny-001",
                "candidate_id": "cand-001",
                "model_version": "0.2.0",
                "dataset_metadata": custom_ds,
            },
        )
        assert created.status_code == 201, created.text
        cand_body = created.json()
        assert cand_body["candidate_id"] == "cand-001"
        assert cand_body["artifact_uri"] == "artifact://candidates/cand-001"
        assert cand_body["verification_passed"] is True

        # Duplicate candidate returns 409
        dup = client.post(
            "/v1/candidates",
            headers=oh,
            json={
                "run_id": "run-tiny-001",
                "candidate_id": "cand-001",
                "dataset_metadata": custom_ds,
            },
        )
        assert dup.status_code == 409

        # Verification endpoint
        ver_resp = client.get("/v1/candidates/cand-001/verification", headers=vh)
        assert ver_resp.status_code == 200
        assert ver_resp.json()["verification_passed"] is True

        # 4. Async gate evaluation -> 202 (QUEUED persisted) + independent durable worker -> polling
        eval_resp = client.post(
            "/v1/candidates/cand-001/evaluate",
            headers=oh,
            json={
                "gate_config": {"min_accuracy": 0.0, "min_sample_count": 1},
                "device": "cpu",
                "batch_size": 2,
                "async_mode": True,
            },
        )
        assert eval_resp.status_code == 202, eval_resp.text
        assert eval_resp.json()["status"] == "QUEUED"
        job_id = eval_resp.json()["job_id"]

        # Independent durable worker executes the queued job
        from sqlalchemy.orm import sessionmaker

        from modelship.control_plane.jobs import JobWorker, build_default_handler_registry
        from modelship.deploy.db import create_db_engine

        cp_state = client.app.state.cp_state  # type: ignore[attr-defined]
        w_eng = create_db_engine(cp_state.database_url)
        w_sf = sessionmaker(bind=w_eng, expire_on_commit=False)
        try:
            worker = JobWorker(
                session_factory=w_sf,
                registry=build_default_handler_registry(
                    session_factory=w_sf,
                    artifacts_dir=cp_state.artifacts_dir,
                    data_dir=cp_state.data_dir,
                ),
            )
            assert worker.run_once() == 1
        finally:
            w_eng.dispose()

        job_resp = client.get(f"/v1/jobs/{job_id}", headers=vh)
        assert job_resp.status_code == 200
        job_state = job_resp.json()
        assert job_state["status"] == "SUCCEEDED", job_state
        assert job_state["result_payload"]["decision"] == "PASS"

        metrics_resp = client.get("/v1/jobs/metrics", headers=vh)
        assert metrics_resp.status_code == 200
        assert "modelship_job_queue_depth" in metrics_resp.text

        # 5. Candidate and gate report reflect PASS decision
        gate_report_resp = client.get("/v1/candidates/cand-001/gate-report", headers=vh)
        assert gate_report_resp.status_code == 200
        assert gate_report_resp.json()["gate_decision"] == "PASS"
        assert gate_report_resp.json()["report"]["quality_decision"]["decision"] == "PASS"

        # Filter candidates by gate_decision
        filtered = client.get("/v1/candidates?gate_decision=PASS", headers=vh)
        assert filtered.status_code == 200
        assert filtered.json()["pagination"]["total"] == 1

        # Verify no host tmp_path leaks in candidate/verification/gate responses
        assert str(tmp_path) not in created.text
        assert str(tmp_path) not in ver_resp.text
        assert str(tmp_path) not in gate_report_resp.text
    finally:
        client.__exit__(None, None, None)


def test_job_orphan_recovery_and_duplicate_guard(tmp_path: Path) -> None:
    from sqlalchemy.orm import sessionmaker

    from modelship.control_plane.repositories.job_repo import JobRepository

    client, tokens, artifacts_dir = _setup_client(tmp_path)
    db_url = client.app.state.cp_state.database_url  # type: ignore[attr-defined]
    oh = {"Authorization": f"Bearer {tokens['operator']}"}
    vh = {"Authorization": f"Bearer {tokens['viewer']}"}
    try:
        split_train_path = artifacts_dir.parent / "data" / "pets" / "splits" / "train.json"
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
        created = client.post(
            "/v1/candidates",
            headers=oh,
            json={
                "run_id": "run-tiny-001",
                "candidate_id": "cand-job-guard",
                "dataset_metadata": custom_ds,
            },
        )
        assert created.status_code == 201

        # Inject a RUNNING job with an expired worker lease to simulate a crashed worker
        from datetime import UTC, datetime, timedelta

        from sqlalchemy import update

        from modelship.control_plane.db import ControlPlaneJobORM

        eng = create_db_engine(db_url)
        sf = sessionmaker(bind=eng, expire_on_commit=False)
        stuck = JobRepository(sf).create_job(
            job_type="candidate_gate_evaluation",
            resource_id="cand-job-guard",
            actor_id="operator_user",
        )
        JobRepository(sf).mark_running(stuck["job_id"], worker_id="crashed-worker")
        with sf() as session, session.begin():
            session.execute(
                update(ControlPlaneJobORM)
                .where(ControlPlaneJobORM.job_id == stuck["job_id"])
                .values(lease_expires_at=datetime.now(tz=UTC) - timedelta(seconds=10))
            )
        eng.dispose()

        # Concurrent duplicate evaluation blocked with 409 Conflict
        dup_eval = client.post(
            "/v1/candidates/cand-job-guard/evaluate",
            headers=oh,
            json={"device": "cpu", "async_mode": True},
        )
        assert dup_eval.status_code == 409
    finally:
        client.__exit__(None, None, None)

    # Booting a fresh Control Plane API instance preserves active/queued jobs (no destructive abort)
    restarted_app = create_control_plane_app(
        ControlPlaneSettings(
            environment="test",
            database_url=db_url,
            work_dir=tmp_path / "work",
            data_dir=tmp_path / "data",
            artifacts_dir=artifacts_dir,
            jwt_secret="test-secret-stage45-minimum-32-chars!!",
        )
    )
    with TestClient(restarted_app) as c2:
        job_still_running = c2.get(f"/v1/jobs/{stuck['job_id']}", headers=vh)
        assert job_still_running.status_code == 200
        assert job_still_running.json()["status"] == "RUNNING"

        # Worker lease recovery re-queues expired lease cleanly for retry
        eng_rec = create_db_engine(db_url)
        sf_rec = sessionmaker(bind=eng_rec, expire_on_commit=False)
        try:
            requeued, failed = JobRepository(sf_rec).recover_expired_leases(base_backoff_seconds=0)
            assert (requeued, failed) == (1, 0)
        finally:
            eng_rec.dispose()

        job_after = c2.get(f"/v1/jobs/{stuck['job_id']}", headers=vh)
        assert job_after.status_code == 200
        assert job_after.json()["status"] == "QUEUED"
        assert job_after.json()["error_code"] == "lease_expired"
