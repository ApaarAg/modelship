"""Failure-recovery and resilience regression tests (unit + PostgreSQL 16)."""

import os
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from modelship.control_plane.config import ControlPlaneSettings
from modelship.control_plane.db import ControlPlaneJobORM
from modelship.control_plane.dependencies import ControlPlaneState
from modelship.control_plane.jobs.handlers import JobHandlerRegistry
from modelship.control_plane.jobs.metrics import format_prometheus_snapshot
from modelship.control_plane.jobs.worker import JobWorker, WorkerConfig
from modelship.control_plane.repositories.job_repo import JobRepository
from modelship.deploy.db import run_migrations


def _ensure_pg_url() -> str:
    url = os.environ.get("MODELSHIP_TEST_POSTGRES_URL", "").strip()
    if not url:
        if os.environ.get("MODELSHIP_REQUIRE_POSTGRES", "").strip() == "1":
            pytest.fail("MODELSHIP_REQUIRE_POSTGRES=1 but MODELSHIP_TEST_POSTGRES_URL is unset.")
        pytest.skip("PostgreSQL integration tests require MODELSHIP_TEST_POSTGRES_URL.")
    run_migrations(url)
    return url


def test_worker_run_forever_survives_startup_db_outage() -> None:
    # Point to an unreachable port; worker must log and survive until stop is requested
    engine = create_engine(
        "postgresql+psycopg://bad:bad@127.0.0.1:1/bad",
        pool_timeout=1,
        connect_args={"connect_timeout": 1},
    )
    sf = sessionmaker(bind=engine, expire_on_commit=False)
    registry = JobHandlerRegistry()
    worker = JobWorker(
        session_factory=sf,
        registry=registry,
        config=WorkerConfig(
            worker_id="worker-outage-test",
            poll_interval_seconds=0.1,
            concurrency=1,
        ),
    )

    t = threading.Thread(target=worker.run_forever, daemon=True)
    t.start()
    time.sleep(0.25)
    assert t.is_alive()
    worker.request_stop()
    t.join(timeout=3.0)
    assert not t.is_alive()
    engine.dispose()


def test_control_plane_readiness_reports_unreachable_database() -> None:
    cfg = ControlPlaneSettings(
        environment="test",
        database_url="postgresql+psycopg://bad:bad@127.0.0.1:1/bad",
    )
    state = ControlPlaneState(cfg)
    state.startup()
    try:
        configured, healthy, schema_ready, detail = state.check_readiness()
        assert configured is True
        assert healthy is False
        assert schema_ready is False
        assert "Database unreachable" in detail
    finally:
        state.shutdown()


@pytest.mark.postgres
def test_pg_worker_crash_lease_expiry_recovery_and_max_retries() -> None:
    url = _ensure_pg_url()
    engine = create_engine(url, pool_pre_ping=True)
    sf = sessionmaker(bind=engine, expire_on_commit=False)
    repo = JobRepository(sf)
    try:
        # 1. Worker A claims job, simulates crash before completion; Worker B recovers lease
        created = repo.create_job(
            job_type="candidate_gate_evaluation",
            resource_id="cand-resilience-1",
            payload={
                "candidate_id": "cand-resilience-1",
                "actor_id": "resilience-test",
                "actor_role": "operator",
            },
            max_attempts=3,
            idempotency_key="resilience-crash-1",
            actor_id="resilience-test",
        )
        assert created["status"] == "QUEUED"
        job_id = created["job_id"]

        claimed = repo.claim_next_job(worker_id="worker-a", lease_seconds=30)
        assert claimed is not None and claimed["job_id"] == job_id

        # Simulate Worker A crash: lease expires in DB
        with sf() as session, session.begin():
            row = session.get(ControlPlaneJobORM, job_id)
            assert row is not None
            row.lease_expires_at = datetime.now(tz=UTC) - timedelta(seconds=10)

        registry = JobHandlerRegistry()
        registry.register("candidate_gate_evaluation", lambda p: {"status": "PASS", **p})
        worker_b = JobWorker(
            session_factory=sf,
            registry=registry,
            config=WorkerConfig(worker_id="worker-b", lease_duration_seconds=30),
        )
        requeued, failed = worker_b.recover_leases_once()
        assert requeued >= 1
        assert failed == 0

        with sf() as session, session.begin():
            row = session.get(ControlPlaneJobORM, job_id)
            assert row is not None
            row.scheduled_at = datetime.now(tz=UTC) - timedelta(seconds=1)

        ran = worker_b.run_once()
        assert ran == 1
        done = repo.get_job(job_id)
        assert done is not None and done["status"] == "SUCCEEDED"

        prom_text = format_prometheus_snapshot(repo.get_metrics_snapshot())
        assert 'modelship_job_lease_recoveries_total{outcome="requeued"} 1' in prom_text

        # 2. Max retries exhaustion -> terminal FAILED
        created2 = repo.create_job(
            job_type="candidate_gate_evaluation",
            resource_id="cand-resilience-2",
            payload={
                "candidate_id": "cand-resilience-2",
                "actor_id": "resilience-test",
                "actor_role": "operator",
            },
            max_attempts=2,
            idempotency_key="resilience-retry-exhaust-2",
            actor_id="resilience-test",
        )
        job2_id = created2["job_id"]

        fail_registry = JobHandlerRegistry()

        def _always_fail(_payload: dict) -> dict:
            raise RuntimeError("simulated transient failure")

        fail_registry.register("candidate_gate_evaluation", _always_fail)
        worker_fail = JobWorker(
            session_factory=sf,
            registry=fail_registry,
            config=WorkerConfig(worker_id="worker-fail", lease_duration_seconds=30),
        )
        assert worker_fail.run_once() == 1
        # Force scheduled_at to past for immediate 2nd attempt
        with sf() as session, session.begin():
            row2 = session.get(ControlPlaneJobORM, job2_id)
            assert row2 is not None
            row2.scheduled_at = datetime.now(tz=UTC) - timedelta(seconds=1)
        assert worker_fail.run_once() == 1

        terminal = repo.get_job(job2_id)
        assert terminal is not None
        assert terminal["status"] == "FAILED"
        assert terminal["attempt_count"] == 2
        assert terminal["error_code"] == "RuntimeError"
    finally:
        engine.dispose()


@pytest.mark.postgres
def test_pg_control_plane_restart_preserves_queued_jobs() -> None:
    url = _ensure_pg_url()
    cfg = ControlPlaneSettings(environment="test", database_url=url)
    state1 = ControlPlaneState(cfg)
    state1.startup()
    try:
        assert state1.session_factory is not None
        job = JobRepository(state1.session_factory).create_job(
            job_type="candidate_gate_evaluation",
            resource_id="cand-restart-1",
            payload={
                "candidate_id": "cand-restart-1",
                "actor_id": "resilience-test",
                "actor_role": "operator",
            },
            idempotency_key="resilience-restart-1",
            actor_id="resilience-test",
        )
    finally:
        state1.shutdown()

    # Restart Control Plane state against same PostgreSQL 16 DB
    state2 = ControlPlaneState(cfg)
    state2.startup()
    try:
        assert state2.session_factory is not None
        persisted = JobRepository(state2.session_factory).get_job(job["job_id"])
        assert persisted is not None
        assert persisted["status"] == "QUEUED"
    finally:
        state2.shutdown()
