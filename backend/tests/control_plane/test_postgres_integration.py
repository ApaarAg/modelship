"""PostgreSQL 16 integration tests for migrations, concurrency, SoD, and transactions."""

from __future__ import annotations

import os
import re
import threading
from collections.abc import Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError, IntegrityError, SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from modelship.control_plane.db import CONTROL_PLANE_TABLE_NAMES
from modelship.control_plane.repositories import (
    ApprovalRequestRepository,
    ControlPlaneMetadataRepository,
    RollbackRepository,
)
from modelship.deploy.db import DeploymentORM, create_db_engine, run_migrations
from modelship.deploy.repository import DeploymentRepository
from modelship.exceptions import AuthorizationError, ConflictError, PersistenceError

pytestmark = pytest.mark.postgres

_APP_DB_ENV_VARS = (
    "MODELSHIP_CP_DATABASE_URL",
    "MODELSHIP_SERVE_DATABASE_URL",
    "DATABASE_URL",
)
_TEST_DB_NAME_RE = re.compile(r"^(?:modelship_ci|(?:test|ci)[_-].+|.+[_-](?:test|ci))$", re.I)
BARRIER_TIMEOUT_SECONDS = 10.0


def _alembic_cfg(database_url: str) -> Config:
    repo_root = Path(__file__).resolve().parents[2]
    ini_path = repo_root / "alembic.ini"
    cfg = Config(str(ini_path))
    cfg.set_main_option("sqlalchemy.url", database_url)
    return cfg


def _normalized_pg_identity(raw_url: str) -> tuple[str, int, str]:
    parsed = make_url(raw_url.strip())
    backend = parsed.get_backend_name()
    if backend != "postgresql":
        raise ValueError(
            f"Unsupported database backend {backend!r}; MODELSHIP_TEST_POSTGRES_URL must use "
            "a PostgreSQL URL (e.g. postgresql+psycopg://user:pw@localhost:5432/modelship_test)."
        )
    host = (parsed.host or "").strip().lower()
    database = (parsed.database or "").strip().lstrip("/").lower()
    if not host or not database:
        raise ValueError(
            "MODELSHIP_TEST_POSTGRES_URL must specify an explicit host and dedicated test "
            "database name (e.g. modelship_test or modelship_ci)."
        )
    port = int(parsed.port or 5432)
    return host, port, database


def validate_test_postgres_url(
    raw_url: str,
    *,
    app_urls: Mapping[str, str | None] | None = None,
) -> str:
    """Validate that a PostgreSQL test URL cannot target a non-test or application database."""
    cleaned = raw_url.strip()
    if not cleaned:
        raise ValueError("MODELSHIP_TEST_POSTGRES_URL is empty.")

    try:
        host, port, database = _normalized_pg_identity(cleaned)
    except (ArgumentError, TypeError) as exc:
        raise ValueError(
            "Malformed MODELSHIP_TEST_POSTGRES_URL; expected a valid PostgreSQL SQLAlchemy URL "
            "(e.g. postgresql+psycopg://user:pw@localhost:5432/modelship_test)."
        ) from exc

    if not _TEST_DB_NAME_RE.match(database):
        raise ValueError(
            f"Refusing destructive PostgreSQL tests against non-test database {database!r}. "
            "Configure a dedicated test database named 'modelship_ci' or matching "
            "'*_test', '*-test', '*_ci', or '*-ci' (for example 'modelship_test')."
        )

    env_map = app_urls if app_urls is not None else {k: os.environ.get(k) for k in _APP_DB_ENV_VARS}
    for var_name, app_raw in env_map.items():
        if not app_raw or not app_raw.strip():
            continue
        try:
            app_parsed = make_url(app_raw.strip())
        except (ArgumentError, TypeError):
            continue
        if app_parsed.get_backend_name() != "postgresql":
            continue
        app_host = (app_parsed.host or "").strip().lower()
        app_port = int(app_parsed.port or 5432)
        app_db = (app_parsed.database or "").strip().lstrip("/").lower()
        if (host, port, database) == (app_host, app_port, app_db):
            raise ValueError(
                f"Refusing destructive PostgreSQL tests: MODELSHIP_TEST_POSTGRES_URL targets the "
                f"same endpoint/database ({host}:{port}/{database}) as {var_name}. "
                "Use an isolated test database instead."
            )

    return cleaned


def _reset_public_schema(database_url: str) -> None:
    safe_url = validate_test_postgres_url(database_url)
    eng = create_db_engine(safe_url)
    try:
        with eng.begin() as conn:
            conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
    finally:
        eng.dispose()


def resolve_pg_test_url() -> str:
    """Resolve and fail-closed validate MODELSHIP_TEST_POSTGRES_URL before connecting."""
    url = os.environ.get("MODELSHIP_TEST_POSTGRES_URL", "").strip()
    require_pg = os.environ.get("MODELSHIP_REQUIRE_POSTGRES", "").strip().lower() in (
        "1",
        "true",
        "yes",
    )
    if not url:
        if require_pg:
            pytest.fail(
                "MODELSHIP_REQUIRE_POSTGRES is set but MODELSHIP_TEST_POSTGRES_URL is empty."
            )
        pytest.skip("MODELSHIP_TEST_POSTGRES_URL is not set; skipping PostgreSQL 16 tests.")

    try:
        return validate_test_postgres_url(url)
    except ValueError as exc:
        pytest.fail(str(exc))


@pytest.fixture
def pg_db_url() -> Iterator[str]:
    """Provide a validated, isolated PostgreSQL 16 test database URL."""
    safe_url = resolve_pg_test_url()

    eng = create_db_engine(safe_url)
    try:
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        pytest.fail(f"Configured PostgreSQL test database is unreachable: {type(exc).__name__}")
    finally:
        eng.dispose()

    _reset_public_schema(safe_url)
    try:
        yield safe_url
    finally:
        _reset_public_schema(safe_url)


def test_pg_migrations_full_sequence_and_indexes(pg_db_url: str) -> None:
    """Verify 0001->0004 upgrade, catalog FKs/types/indexes, downgrade, and re-upgrade."""
    cfg = _alembic_cfg(pg_db_url)

    for rev in (
        "0001_deployments_and_predictions",
        "0002_monitoring_tables",
        "0003_control_plane_tables",
        "0004_control_plane_sod_and_active_deployment",
        "0005_durable_job_queue",
        "0006_approval_request_expiry",
        "0007_shared_rate_limit_and_job_metrics",
    ):
        command.upgrade(cfg, rev)

    eng = create_db_engine(pg_db_url)
    try:
        insp = inspect(eng)
        tables = set(insp.get_table_names())
        assert {"deployments", "predictions", "monitoring_alerts"}.issubset(tables)
        assert CONTROL_PLANE_TABLE_NAMES.issubset(tables)

        # Foreign-key catalog verification
        pred_fks = insp.get_foreign_keys("predictions")
        assert any(
            fk["referred_table"] == "deployments" and fk["constrained_columns"] == ["deployment_id"]
            for fk in pred_fks
        )
        rel_fks = insp.get_foreign_keys("cp_releases")
        assert any(
            fk["referred_table"] == "cp_candidates"
            and fk["constrained_columns"] == ["candidate_id"]
            for fk in rel_fks
        )
        apr_fks = insp.get_foreign_keys("cp_approval_requests")
        assert any(
            fk["referred_table"] == "cp_releases"
            and fk["constrained_columns"] == ["target_release_id"]
            for fk in apr_fks
        )

        # PostgreSQL JSONB and timezone-aware timestamp column types
        dep_cols = {c["name"]: c for c in insp.get_columns("deployments")}
        assert isinstance(dep_cols["deployment_metadata"]["type"], postgresql.JSONB)
        assert getattr(dep_cols["started_at"]["type"], "timezone", False) is True

        rb_cols = {c["name"]: c for c in insp.get_columns("cp_rollback_records")}
        assert isinstance(rb_cols["payload"]["type"], postgresql.JSONB)
        assert getattr(rb_cols["authorized_at"]["type"], "timezone", False) is True

        apr_cols = {c["name"]: c for c in insp.get_columns("cp_approval_requests")}
        assert getattr(apr_cols["created_at"]["type"], "timezone", False) is True

        audit_cols = {c["name"]: c for c in insp.get_columns("cp_audit_logs")}
        assert isinstance(audit_cols["details_json"]["type"], postgresql.JSONB)

        # Partial unique and unique index inspection in PostgreSQL catalogs
        with eng.connect() as conn:
            ver_len = conn.execute(
                text(
                    "SELECT character_maximum_length FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = 'alembic_version' "
                    "AND column_name = 'version_num'"
                )
            ).scalar_one()
            recorded_rev = conn.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
            idx_rows = conn.execute(
                text(
                    "SELECT indexname, indexdef FROM pg_indexes "
                    "WHERE schemaname = 'public' "
                    "AND tablename IN ('deployments', 'cp_rollback_records', 'cp_users')"
                )
            ).fetchall()
        assert ver_len >= 128
        assert recorded_rev == "0007_shared_rate_limit_and_job_metrics"
        idx_map = {name: definition for name, definition in idx_rows}
        assert "uq_deployments_env_active" in idx_map
        assert "UNIQUE" in idx_map["uq_deployments_env_active"]
        assert "ACTIVE" in idx_map["uq_deployments_env_active"]
        assert "uq_cp_rollback_env_in_progress" in idx_map
        assert "UNIQUE" in idx_map["uq_cp_rollback_env_in_progress"]
        assert "IN_PROGRESS" in idx_map["uq_cp_rollback_env_in_progress"]
        assert any(
            "UNIQUE" in defn and "(username)" in defn
            for name, defn in idx_map.items()
            if "cp_users" in defn
        )
    finally:
        eng.dispose()

    # Downgrade 0004 -> 0003 -> 0002 and re-upgrade to head
    command.downgrade(cfg, "0003_control_plane_tables")
    eng_down = create_db_engine(pg_db_url)
    try:
        assert "cp_approval_requests" not in set(inspect(eng_down).get_table_names())
    finally:
        eng_down.dispose()

    command.downgrade(cfg, "0002_monitoring_tables")
    command.upgrade(cfg, "head")
    eng_reup = create_db_engine(pg_db_url)
    try:
        assert "cp_approval_requests" in set(inspect(eng_reup).get_table_names())
    finally:
        eng_reup.dispose()


def test_pg_upgrade_legacy_varchar32_alembic_version(pg_db_url: str) -> None:
    """Upgrading an existing VARCHAR(32) alembic_version table to 0004 widens it safely."""
    cfg = _alembic_cfg(pg_db_url)
    command.upgrade(cfg, "0003_control_plane_tables")

    eng = create_db_engine(pg_db_url)
    try:
        with eng.begin() as conn:
            conn.execute(
                text("ALTER TABLE alembic_version ALTER COLUMN version_num TYPE VARCHAR(32)")
            )
            legacy_len = conn.execute(
                text(
                    "SELECT character_maximum_length FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = 'alembic_version' "
                    "AND column_name = 'version_num'"
                )
            ).scalar_one()
        assert legacy_len == 32
    finally:
        eng.dispose()

    command.upgrade(cfg, "head")

    eng_after = create_db_engine(pg_db_url)
    try:
        with eng_after.connect() as conn:
            new_len = conn.execute(
                text(
                    "SELECT character_maximum_length FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = 'alembic_version' "
                    "AND column_name = 'version_num'"
                )
            ).scalar_one()
            recorded = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        assert new_len >= 128
        assert recorded == "0007_shared_rate_limit_and_job_metrics"
    finally:
        eng_after.dispose()

    command.downgrade(cfg, "0002_monitoring_tables")
    command.upgrade(cfg, "head")


def test_pg_concurrent_deployment_activation_and_tx_rollback(pg_db_url: str) -> None:
    """Barrier-synchronized PostgreSQL sessions enforce single ACTIVE deployment per env."""
    run_migrations(pg_db_url)
    eng = create_db_engine(pg_db_url)
    sf = sessionmaker(bind=eng, expire_on_commit=False)
    repo = DeploymentRepository(sf)
    now = datetime.now(tz=UTC)
    try:
        for i in range(4):
            repo.create_deployment(
                deployment_id=f"dep-pg-{i}",
                release_id=f"rel-pg-{i}",
                export_id=f"exp-pg-{i}",
                promotion_id=f"promo-pg-{i}",
                environment="staging",
                package_digest_sha256="a" * 64,
                runtime_backend="onnxruntime-cpu",
                runtime_version="1.0.0",
                status="DEPLOYING",
            )

        barrier = threading.Barrier(4, timeout=BARRIER_TIMEOUT_SECONDS)

        def _activate_worker(dep_id: str) -> object:
            worker_repo = DeploymentRepository(sf)
            barrier.wait()
            return worker_repo.mark_active(dep_id)

        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = [pool.submit(_activate_worker, f"dep-pg-{i}") for i in range(4)]
            outcomes: list[object] = []
            contention_errors: list[Exception] = []
            for fut in futs:
                try:
                    outcomes.append(fut.result())
                except threading.BrokenBarrierError as exc:
                    pytest.fail(f"Deployment activation barrier timed out/broke: {exc}")
                except (ConflictError, PersistenceError) as exc:
                    contention_errors.append(exc)

        assert len(outcomes) + len(contention_errors) == 4
        assert len(outcomes) >= 1

        active_rows = [
            d for d in repo.list_deployments(environment="staging") if d.status == "ACTIVE"
        ]
        assert len(active_rows) == 1

        # Direct duplicate ACTIVE insert fails via uq_deployments_env_active and rolls back cleanly
        with pytest.raises(IntegrityError), sf() as session, session.begin():
            session.add(
                DeploymentORM(
                    deployment_id="dep-pg-dup",
                    release_id="rel-pg-dup",
                    export_id="exp-pg-dup",
                    promotion_id="promo-pg-dup",
                    environment="staging",
                    package_digest_sha256="b" * 64,
                    runtime_backend="onnxruntime-cpu",
                    runtime_version="1.0.0",
                    status="ACTIVE",
                    started_at=now,
                    deployment_metadata={},
                )
            )
        assert repo.get_deployment("dep-pg-dup") is None
    finally:
        eng.dispose()


def test_pg_approval_sod_and_concurrent_rollback_claims(pg_db_url: str, tmp_path: Path) -> None:
    """Verify barrier-synchronized approval consumption, SoD, and rollback locking."""
    _ = tmp_path
    run_migrations(pg_db_url)
    eng = create_db_engine(pg_db_url)
    sf = sessionmaker(bind=eng, expire_on_commit=False)
    meta_repo = ControlPlaneMetadataRepository(sf)
    approval_repo = ApprovalRequestRepository(sf)
    rb_repo = RollbackRepository(sf)
    deploy_repo = DeploymentRepository(sf)
    try:
        meta_repo.upsert_model(
            model_id="mdl-pg",
            name="pg-model",
            framework="pytorch",
            task="image_classification",
            latest_version="1.0.0",
        )
        meta_repo.upsert_candidate(
            candidate_id="cand-pg",
            model_id="mdl-pg",
            run_id=None,
            model_version="1.0.0",
            architecture="resnet18",
            framework="pytorch",
            checkpoint_sha256="c" * 64,
            manifest_sha256="f" * 64,
            artifact_uri="artifact://candidates/cand-pg",
            verification_passed=True,
            gate_decision="PASS",
            model_metadata_payload={},
        )
        meta_repo.upsert_release(
            release_id="rel-pg-1",
            candidate_id="cand-pg",
            model_id="mdl-pg",
            release_version="1.0.0",
            status="ACTIVE",
            receipt_sha256="d" * 64,
            artifact_sha256="c" * 64,
            artifact_uri="artifact://releases/rel-pg-1",
            receipt_payload={},
        )

        deploy_repo.create_deployment(
            deployment_id="dep-pg-live",
            release_id="rel-pg-1",
            export_id="exp-pg-live",
            promotion_id="promo-pg-live",
            environment="production",
            package_digest_sha256="e" * 64,
            runtime_backend="onnxruntime-cpu",
            runtime_version="1.0.0",
            status="DEPLOYING",
        )
        deploy_repo.mark_active("dep-pg-live")

        req = approval_repo.create_request(
            action_type="ROLLBACK",
            target_release_id="rel-pg-1",
            target_environment="production",
            requested_by_user_id="usr-op",
            requested_by_username="op_user",
            reason="PG SoD rollback test",
        )
        req_id = str(req["request_id"])

        with pytest.raises(AuthorizationError, match="distinct"):
            approval_repo.validate_request_for_approval(
                req_id,
                action_type="ROLLBACK",
                target_release_id="rel-pg-1",
                target_environment="production",
                approver_user_id="usr-op",
                approver_username="op_user",
                require_distinct_actor=True,
            )

        consume_barrier = threading.Barrier(2, timeout=BARRIER_TIMEOUT_SECONDS)

        def _consume_worker(res_id: str) -> dict[str, object]:
            worker_repo = ApprovalRequestRepository(sf)
            consume_barrier.wait()
            return worker_repo.mark_consumed(req_id, consumed_resource_id=res_id)

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_consume_worker, "rb-pg-1")
            f2 = pool.submit(_consume_worker, "rb-pg-2")
            consumed: list[dict[str, object]] = []
            conflicts = 0
            for fut in (f1, f2):
                try:
                    consumed.append(fut.result())
                except threading.BrokenBarrierError as exc:
                    pytest.fail(f"Approval consumption barrier timed out/broke: {exc}")
                except ConflictError:
                    conflicts += 1
        assert len(consumed) == 1
        assert conflicts == 1

        with eng.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT status, consumed_resource_id FROM cp_approval_requests "
                    "WHERE request_id = :rid"
                ),
                {"rid": req_id},
            ).fetchone()
        assert row is not None
        assert row[0] == "CONSUMED"
        assert row[1] == consumed[0]["consumed_resource_id"]

        rb_repo.create_authorization_record(
            rollback_id="rb-pg-1",
            target_environment="production",
            current_active_release_id="rel-pg-2",
            target_release_id="rel-pg-1",
            requested_by="op_user",
            approved_by="ap_user",
            reason="Concurrent claim test",
            authorization_sha256="f" * 64,
            payload={},
            authorized_at=datetime.now(tz=UTC),
        )
        rb_repo.create_authorization_record(
            rollback_id="rb-pg-2",
            target_environment="production",
            current_active_release_id="rel-pg-2",
            target_release_id="rel-pg-1",
            requested_by="op_user",
            approved_by="ap_user",
            reason="Second claim blocked by partial unique index",
            authorization_sha256="1" * 64,
            payload={},
            authorized_at=datetime.now(tz=UTC),
        )

        claim_barrier = threading.Barrier(2, timeout=BARRIER_TIMEOUT_SECONDS)

        def _claim_worker() -> dict[str, object] | None:
            worker_repo = RollbackRepository(sf)
            claim_barrier.wait()
            return worker_repo.claim_execution("rb-pg-1", executed_by="ap_user")

        with ThreadPoolExecutor(max_workers=2) as pool:
            c1 = pool.submit(_claim_worker)
            c2 = pool.submit(_claim_worker)
            claimed_count = 0
            claim_conflicts = 0
            for fut in (c1, c2):
                try:
                    if fut.result() is not None:
                        claimed_count += 1
                except threading.BrokenBarrierError as exc:
                    pytest.fail(f"Rollback claim barrier timed out/broke: {exc}")
                except ConflictError:
                    claim_conflicts += 1
        assert claimed_count == 1
        assert claim_conflicts == 1

        claimed_row = rb_repo.get_rollback("rb-pg-1")
        assert claimed_row is not None
        assert claimed_row["execution_status"] == "IN_PROGRESS"

        # Second rollback for same environment blocked by uq_cp_rollback_env_in_progress
        with pytest.raises(ConflictError):
            rb_repo.claim_execution("rb-pg-2", executed_by="ap_user")

        # Failed rollback preserves active deployment
        rb_repo.complete_execution(
            "rb-pg-1",
            succeeded=False,
            previous_deployment_id="dep-pg-live",
            executed_deployment_id=None,
            error_message="Simulated runtime failure",
        )
        active_now = deploy_repo.get_active_deployment("production")
        assert active_now is not None
        assert active_now.deployment_id == "dep-pg-live"
    finally:
        eng.dispose()


def test_pg_foreign_keys_enforced(pg_db_url: str) -> None:
    """Verify PostgreSQL foreign-key constraints reject orphaned child records."""
    run_migrations(pg_db_url)
    eng = create_db_engine(pg_db_url)
    sf = sessionmaker(bind=eng, expire_on_commit=False)
    meta_repo = ControlPlaneMetadataRepository(sf)
    approval_repo = ApprovalRequestRepository(sf)
    try:
        with pytest.raises(PersistenceError):
            meta_repo.upsert_run(
                run_id="run-orphan",
                experiment_name="exp-1",
                model_id="nonexistent-model",
                architecture="resnet18",
                status="COMPLETED",
                artifact_uri="artifact://runs/run-orphan",
                hyperparameters={},
                metrics={},
            )
        with pytest.raises(PersistenceError):
            approval_repo.create_request(
                action_type="PROMOTION",
                target_release_id="nonexistent-release",
                target_environment="staging",
                requested_by_user_id="usr-1",
                requested_by_username="op_user",
                reason="Orphan FK check",
            )
    finally:
        eng.dispose()


def test_pg_concurrent_durable_job_claiming_idempotency_and_lease_recovery(
    pg_db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify PostgreSQL SKIP LOCKED claiming, idempotency, and crashed-worker recovery."""
    from datetime import timedelta

    from sqlalchemy import select, update

    from modelship.control_plane.db import ControlPlaneJobORM
    from modelship.control_plane.jobs import JobHandlerRegistry, JobWorker, WorkerConfig
    from modelship.control_plane.repositories.job_repo import JobRepository

    run_migrations(pg_db_url)
    eng = create_db_engine(pg_db_url)
    sf = sessionmaker(bind=eng, expire_on_commit=False)
    repo = JobRepository(sf)
    try:
        payload = {
            "candidate_id": "cand-pg-job",
            "gate_config": {},
            "device": "cpu",
            "batch_size": 8,
            "num_workers": 0,
            "measure_latency": False,
            "actor_id": "usr-op",
            "actor_role": "operator",
            "request_id": "req-pg-1",
        }
        # 1. Concurrent idempotency_key creation yields exactly one job_id
        idem_barrier = threading.Barrier(2, timeout=BARRIER_TIMEOUT_SECONDS)

        def _create_idem() -> str:
            r = JobRepository(sf)
            idem_barrier.wait()
            return str(
                r.create_job(
                    job_type="candidate_gate_evaluation",
                    resource_id="cand-pg-job",
                    actor_id="usr-op",
                    payload=payload,
                    idempotency_key="pg-idem-001",
                )["job_id"]
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_a = pool.submit(_create_idem)
            f_b = pool.submit(_create_idem)
            id_a = f_a.result()
            id_b = f_b.result()
        assert id_a == id_b

        # 1b. Guarded active-job fallback: miss idempotency-key lookup once before seeing active job
        from sqlalchemy.orm import Session as SASession

        first_guarded = repo.create_job(
            job_type="candidate_gate_evaluation",
            resource_id="cand-pg-guarded",
            actor_id="usr-op",
            payload={**payload, "candidate_id": "cand-pg-guarded"},
            idempotency_key="pg-idem-guarded-1",
            reject_if_active=True,
        )
        orig_scalars = SASession.scalars
        missed_once = False

        class _EmptyFirst:
            def first(self) -> None:
                return None

        def _miss_first_idem_lookup(self: SASession, statement: object, *a: object, **kw: object):
            nonlocal missed_once
            if not missed_once and "idempotency_key" in str(statement):
                missed_once = True
                return _EmptyFirst()
            return orig_scalars(self, statement, *a, **kw)

        with monkeypatch.context() as mp:
            mp.setattr(SASession, "scalars", _miss_first_idem_lookup)
            with pytest.raises(ConflictError) as exc_info:
                repo.create_job(
                    job_type="candidate_gate_evaluation",
                    resource_id="cand-pg-guarded",
                    actor_id="usr-op",
                    payload={**payload, "candidate_id": "cand-pg-guarded"},
                    idempotency_key="pg-idem-guarded-1",
                    reject_if_active=True,
                )
        assert missed_once is True
        assert str(exc_info.value.details["job_id"]) == str(first_guarded["job_id"])

        # Mark guarded job SUCCEEDED so it does not compete in the worker claim test below
        with sf() as session, session.begin():
            session.execute(
                update(ControlPlaneJobORM)
                .where(ControlPlaneJobORM.job_id == str(first_guarded["job_id"]))
                .values(status="SUCCEEDED")
            )

        # Add a second distinct job so 3 workers compete over 2 queued jobs
        j2 = repo.create_job(
            job_type="candidate_gate_evaluation",
            resource_id="cand-pg-job-2",
            actor_id="usr-op",
            payload={**payload, "candidate_id": "cand-pg-job-2"},
        )

        # 2a. Explicit SKIP LOCKED proof: hold lock on id_a; worker claims j2 before unlock
        def _claim_worker(wid: str) -> str | None:
            r = JobRepository(sf)
            claim_barrier.wait()
            claimed = r.claim_next_job(worker_id=wid, lease_seconds=30.0)
            return str(claimed["job_id"]) if claimed is not None else None

        with sf() as lock_session, lock_session.begin():
            locked_row = lock_session.execute(
                select(ControlPlaneJobORM)
                .where(ControlPlaneJobORM.job_id == id_a)
                .with_for_update()
            ).scalar_one()
            assert locked_row.job_id == id_a
            claim_barrier = threading.Barrier(1, timeout=BARRIER_TIMEOUT_SECONDS)
            claimed_while_locked = _claim_worker("pg-w-lock-check")
            assert claimed_while_locked == str(j2["job_id"])

        # Reset j2 to QUEUED for the 3-worker concurrent barrier claim check
        with sf() as session, session.begin():
            session.execute(
                update(ControlPlaneJobORM)
                .where(ControlPlaneJobORM.job_id == str(j2["job_id"]))
                .values(status="QUEUED", worker_id=None, lease_expires_at=None, attempt_count=0)
            )

        # 2b. 3 concurrent workers claim atomically via SELECT FOR UPDATE SKIP LOCKED
        claim_barrier = threading.Barrier(3, timeout=BARRIER_TIMEOUT_SECONDS)

        with ThreadPoolExecutor(max_workers=3) as pool:
            c_futs = [pool.submit(_claim_worker, f"pg-w-{idx}") for idx in range(3)]
            claimed_ids = [f.result() for f in c_futs]

        winners = [cid for cid in claimed_ids if cid is not None]
        assert len(winners) == 2
        assert set(winners) == {id_a, str(j2["job_id"])}

        # 3. Crash simulation: expire lease for id_a -> another worker recovers & completes
        with sf() as session, session.begin():
            session.execute(
                update(ControlPlaneJobORM)
                .where(ControlPlaneJobORM.job_id == id_a)
                .values(lease_expires_at=datetime.now(tz=UTC) - timedelta(seconds=10))
            )

        reg = JobHandlerRegistry()
        reg.register("candidate_gate_evaluation", lambda p: {"ok": p["candidate_id"]})
        recovery_worker = JobWorker(
            session_factory=sf,
            registry=reg,
            config=WorkerConfig(
                worker_id="pg-recovery",
                concurrency=1,
                base_backoff_seconds=0.0,
            ),
        )
        assert recovery_worker.run_once() == 1
        final_a = repo.get_job(id_a)
        assert final_a is not None
        assert final_a["status"] == "SUCCEEDED"
        assert final_a["attempt_count"] == 2
    finally:
        eng.dispose()
