"""Tests for Milestone 9 Stage 2: Alembic 0003 migration and Control Plane repositories."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect
from sqlalchemy.orm import sessionmaker

from modelship.control_plane.db import CONTROL_PLANE_TABLE_NAMES
from modelship.control_plane.repositories import (
    AuditLogRepository,
    AuthRepository,
    ControlPlaneMetadataRepository,
    JobRepository,
    RollbackRepository,
)
from modelship.deploy.db import create_db_engine, run_migrations
from modelship.exceptions import ConflictError, PersistenceError


def _alembic_cfg(database_url: str) -> Config:
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", database_url)
    return cfg


def test_alembic_0003_upgrade_downgrade_and_incremental(tmp_path: Path) -> None:
    # 1. Incremental migration 0002 -> 0003 -> 0002 -> 0003
    db_url = f"sqlite+pysqlite:///{(tmp_path / 'cp_mig.db').as_posix()}"
    cfg = _alembic_cfg(db_url)
    command.upgrade(cfg, "0002_monitoring_tables")
    eng = create_db_engine(db_url)
    try:
        tables_0002 = set(inspect(eng).get_table_names())
        assert "monitoring_alerts" in tables_0002
        assert CONTROL_PLANE_TABLE_NAMES.isdisjoint(tables_0002)
    finally:
        eng.dispose()

    command.upgrade(cfg, "head")
    eng2 = create_db_engine(db_url)
    try:
        tables_0003 = set(inspect(eng2).get_table_names())
        assert CONTROL_PLANE_TABLE_NAMES.issubset(tables_0003)
    finally:
        eng2.dispose()

    command.downgrade(cfg, "0002_monitoring_tables")
    eng3 = create_db_engine(db_url)
    try:
        tables_down = set(inspect(eng3).get_table_names())
        assert "monitoring_alerts" in tables_down
        assert CONTROL_PLANE_TABLE_NAMES.isdisjoint(tables_down)
    finally:
        eng3.dispose()

    # 2. Clean upgrade from empty DB directly to head
    fresh_url = f"sqlite+pysqlite:///{(tmp_path / 'cp_fresh.db').as_posix()}"
    run_migrations(fresh_url)
    eng4 = create_db_engine(fresh_url)
    try:
        tables_fresh = set(inspect(eng4).get_table_names())
        assert CONTROL_PLANE_TABLE_NAMES.issubset(tables_fresh)
        assert {"deployments", "predictions", "monitoring_alerts"}.issubset(tables_fresh)
    finally:
        eng4.dispose()


def test_control_plane_repositories_constraints_locks_and_pagination(tmp_path: Path) -> None:
    db_url = f"sqlite+pysqlite:///{(tmp_path / 'cp_repos.db').as_posix()}"
    run_migrations(db_url)
    eng = create_db_engine(db_url)
    sf = sessionmaker(bind=eng, expire_on_commit=False)

    auth_repo = AuthRepository(sf)
    meta_repo = ControlPlaneMetadataRepository(sf)
    rb_repo = RollbackRepository(sf)
    job_repo = JobRepository(sf)
    audit_repo = AuditLogRepository(sf)
    try:
        # Auth uniqueness + refresh revocation
        user = auth_repo.create_user(
            username="alice",
            password_hash="scrypt$salt$hash",
            role="approver",
            email="alice@example.com",
        )
        with pytest.raises(ConflictError):
            auth_repo.create_user(username="alice", password_hash="x", role="viewer")

        sess = auth_repo.create_refresh_session(
            user_id=user["user_id"],
            token_hash="a" * 64,
            expires_at="2099-01-01T00:00:00+00:00",
        )
        assert auth_repo.revoke_refresh_session(sess["session_id"]) is True
        assert auth_repo.revoke_refresh_session(sess["session_id"]) is False

        # Foreign key protection & release version uniqueness
        with pytest.raises(PersistenceError):
            meta_repo.upsert_run(
                run_id="run-bad-fk",
                experiment_name="exp-1",
                model_id="nonexistent-model",
                architecture="resnet18",
                status="COMPLETED",
                artifact_uri="artifact://runs/run-bad-fk",
                hyperparameters={},
                metrics={},
            )

        model = meta_repo.upsert_model(
            model_id="mdl-pets",
            name="pets-resnet",
            framework="pytorch",
            task="image_classification",
            latest_version="1.0.0",
        )
        for idx in range(3):
            meta_repo.upsert_run(
                run_id=f"run-{idx}",
                experiment_name="exp-alpha",
                model_id=model["model_id"],
                architecture="resnet18" if idx < 2 else "residual_cnn",
                status="COMPLETED",
                artifact_uri=f"artifact://runs/run-{idx}",
                hyperparameters={"lr": 0.001},
                metrics={"best_val_accuracy": 0.8 + idx * 0.02},
                created_at=f"2026-12-03T10:0{idx}:00+00:00",
            )
        runs_page, runs_total = meta_repo.list_runs(experiment_name="exp-alpha", limit=2, offset=0)
        assert runs_total == 3
        assert len(runs_page) == 2
        assert runs_page[0]["run_id"] == "run-2"

        cand = meta_repo.upsert_candidate(
            candidate_id="cand-1",
            model_id=model["model_id"],
            run_id="run-0",
            model_version="1.0.0",
            architecture="resnet18",
            framework="pytorch",
            checkpoint_sha256="b" * 64,
            manifest_sha256="c" * 64,
            artifact_uri="artifact://candidates/cand-1",
            verification_passed=True,
            gate_decision="PASS",
            model_metadata_payload={"name": "pets-resnet"},
        )
        meta_repo.upsert_release(
            release_id="rel-1",
            candidate_id=cand["candidate_id"],
            model_id=model["model_id"],
            release_version="1.0.0",
            status="VERIFIED",
            receipt_sha256="d" * 64,
            artifact_sha256="b" * 64,
            artifact_uri="artifact://releases/rel-1",
            receipt_payload={"release_id": "rel-1"},
        )
        meta_repo.upsert_release(
            release_id="rel-2",
            candidate_id=cand["candidate_id"],
            model_id=model["model_id"],
            release_version="1.0.1",
            status="ACTIVE",
            receipt_sha256="e" * 64,
            artifact_sha256="b" * 64,
            artifact_uri="artifact://releases/rel-2",
            receipt_payload={"release_id": "rel-2"},
        )
        with pytest.raises(ConflictError):
            meta_repo.upsert_release(
                release_id="rel-dup-ver",
                candidate_id=cand["candidate_id"],
                model_id=model["model_id"],
                release_version="1.0.0",
                status="CREATED",
                receipt_sha256="f" * 64,
                artifact_sha256="b" * 64,
                artifact_uri="artifact://releases/rel-dup-ver",
                receipt_payload={},
            )

        # Partial unique rollback in-progress guard per environment
        now_iso = datetime.now(tz=UTC).isoformat()
        rb_repo.create_authorization_record(
            rollback_id="rb-st-1",
            target_environment="staging",
            current_active_release_id="rel-2",
            target_release_id="rel-1",
            requested_by="alice",
            approved_by="alice",
            reason="Latency spike",
            authorization_sha256="1" * 64,
            payload={"rollback_id": "rb-st-1"},
            authorized_at=now_iso,
        )
        rb_repo.create_authorization_record(
            rollback_id="rb-st-2",
            target_environment="staging",
            current_active_release_id="rel-2",
            target_release_id="rel-1",
            requested_by="alice",
            approved_by="alice",
            reason="Concurrent attempt",
            authorization_sha256="2" * 64,
            payload={"rollback_id": "rb-st-2"},
            authorized_at=now_iso,
        )
        rb_repo.claim_execution("rb-st-1", executed_by="alice")
        with pytest.raises(ConflictError, match="already in progress"):
            rb_repo.claim_execution("rb-st-2", executed_by="alice")
        rb_repo.complete_execution("rb-st-1", succeeded=True)
        with pytest.raises(ConflictError, match="already been executed"):
            rb_repo.claim_execution("rb-st-1", executed_by="alice")

        # Background jobs & audit logs
        job = job_repo.create_job(
            job_type="gate_evaluation", resource_id="cand-1", actor_id="alice"
        )
        assert job["status"] == "QUEUED"
        job_repo.mark_running(job["job_id"])
        done = job_repo.mark_finished(job["job_id"], succeeded=True, result_payload={"ok": True})
        assert done is not None and done["status"] == "SUCCEEDED"

        audit_repo.append_event(
            actor_id="alice",
            actor_role="approver",
            action="rollback.execute",
            resource_type="rollback",
            resource_id="rb-st-1",
            outcome="SUCCESS",
            request_id="cpreq_1",
        )
        events, total_ev = audit_repo.list_events(action="rollback.execute", limit=10, offset=0)
        assert total_ev == 1
        assert events[0]["outcome"] == "SUCCESS"
    finally:
        eng.dispose()


def test_p03_partial_unique_index_enforces_single_active_deployment_per_env(
    tmp_path: Path,
) -> None:
    """Partial unique index uq_deployments_env_active allows at most one ACTIVE row per env."""
    from concurrent.futures import ThreadPoolExecutor

    from sqlalchemy.exc import IntegrityError

    from modelship.deploy.db import DeploymentORM
    from modelship.deploy.repository import DeploymentRepository

    db_url = f"sqlite+pysqlite:///{(tmp_path / 'cp_active_uniq.db').as_posix()}"
    run_migrations(db_url)
    eng = create_db_engine(db_url)
    sf = sessionmaker(bind=eng, expire_on_commit=False)
    repo = DeploymentRepository(sf)
    now = datetime.now(tz=UTC)
    try:
        # Direct conflicting ACTIVE inserts fail via DB partial unique index
        with sf() as session, session.begin():
            session.add(
                DeploymentORM(
                    deployment_id="dep-u1",
                    release_id="rel-1",
                    export_id="exp-1",
                    promotion_id="promo-1",
                    environment="staging",
                    package_digest_sha256="a" * 64,
                    runtime_backend="onnxruntime-cpu",
                    runtime_version="1.0",
                    status="ACTIVE",
                    started_at=now,
                    deployment_metadata={},
                )
            )
        with pytest.raises(IntegrityError), sf() as session, session.begin():
            session.add(
                DeploymentORM(
                    deployment_id="dep-u2",
                    release_id="rel-2",
                    export_id="exp-2",
                    promotion_id="promo-2",
                    environment="staging",
                    package_digest_sha256="b" * 64,
                    runtime_backend="onnxruntime-cpu",
                    runtime_version="1.0",
                    status="ACTIVE",
                    started_at=now,
                    deployment_metadata={},
                )
            )

        # Concurrent mark_active leaves strictly 1 ACTIVE deployment in environment
        for i in range(4):
            repo.create_deployment(
                deployment_id=f"dep-conc-{i}",
                release_id=f"rel-c{i}",
                export_id=f"exp-c{i}",
                promotion_id=f"promo-c{i}",
                environment="production",
                package_digest_sha256="c" * 64,
                runtime_backend="onnxruntime-cpu",
                runtime_version="1.0",
                status="DEPLOYING",
            )

        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = [pool.submit(repo.mark_active, f"dep-conc-{i}") for i in range(4)]
            outcomes: list[object] = []
            contention_errors: list[Exception] = []
            for fut in futs:
                try:
                    outcomes.append(fut.result())
                except (ConflictError, PersistenceError) as exc:
                    contention_errors.append(exc)
            assert len(outcomes) + len(contention_errors) == 4
            assert len(outcomes) >= 1

        prod_deps = repo.list_deployments(environment="production")
        active_prod = [d for d in prod_deps if d.status == "ACTIVE"]
        assert len(active_prod) == 1
    finally:
        eng.dispose()
