"""Unit and worker lifecycle tests for M11 durable job queue, retries, leases, and CLI."""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import update
from sqlalchemy.orm import sessionmaker
from typer.testing import CliRunner

from modelship.cli.app import app as cli_app
from modelship.control_plane.db import ControlPlaneJobORM
from modelship.control_plane.jobs import (
    JobHandlerRegistry,
    JobMetricsRegistry,
    JobWorker,
    WorkerConfig,
    validate_job_payload,
)
from modelship.control_plane.repositories.job_repo import JobRepository
from modelship.deploy.db import create_db_engine, run_migrations
from modelship.exceptions import ContractValidationError


def _valid_gate_payload(candidate_id: str = "cand-1") -> dict[str, Any]:
    return {
        "candidate_id": candidate_id,
        "gate_config": {"min_accuracy": 0.5},
        "device": "cpu",
        "batch_size": 16,
        "num_workers": 0,
        "measure_latency": False,
        "actor_id": "usr-op",
        "actor_role": "operator",
        "request_id": "req-1",
    }


def test_payload_validation_rejects_secrets_and_unknown_job_types() -> None:
    clean = validate_job_payload("candidate_gate_evaluation", _valid_gate_payload())
    assert clean["candidate_id"] == "cand-1"

    with pytest.raises(ContractValidationError, match="Unsupported durable job_type"):
        validate_job_payload("unknown_type", {})

    with pytest.raises(ContractValidationError, match="credential"):
        validate_job_payload(
            "candidate_gate_evaluation",
            {**_valid_gate_payload(), "gate_config": {"api_key": "secret-val"}},
        )

    with pytest.raises(ContractValidationError, match="Invalid payload"):
        validate_job_payload(
            "candidate_gate_evaluation",
            {**_valid_gate_payload(), "unexpected_field": True},
        )


def test_durable_job_idempotency_retries_backoff_and_permanent_failure(tmp_path: Path) -> None:
    db_url = f"sqlite+pysqlite:///{(tmp_path / 'jobs_retry.db').as_posix()}"
    run_migrations(db_url)
    eng = create_db_engine(db_url)
    sf = sessionmaker(bind=eng, expire_on_commit=False)
    repo = JobRepository(sf)
    try:
        j1 = repo.create_job(
            job_type="candidate_gate_evaluation",
            resource_id="cand-idem",
            actor_id="usr-1",
            payload=_valid_gate_payload("cand-idem"),
            max_attempts=2,
            idempotency_key="idem-gate-001",
        )
        j2 = repo.create_job(
            job_type="candidate_gate_evaluation",
            resource_id="cand-idem",
            actor_id="usr-1",
            payload=_valid_gate_payload("cand-idem"),
            max_attempts=2,
            idempotency_key="idem-gate-001",
        )
        assert j1["job_id"] == j2["job_id"]

        reg = JobHandlerRegistry()
        attempts = {"count": 0}

        def _always_fails(_payload: dict[str, Any]) -> dict[str, Any]:
            attempts["count"] += 1
            raise RuntimeError(f"boom-{attempts['count']}")

        reg.register("candidate_gate_evaluation", _always_fails)
        worker = JobWorker(
            session_factory=sf,
            registry=reg,
            config=WorkerConfig(
                worker_id="w-retry",
                concurrency=1,
                base_backoff_seconds=0.0,
                max_backoff_seconds=0.0,
            ),
        )

        # Attempt 1 fails -> re-queued with attempt_count=1
        assert worker.run_once() == 1
        after_1 = repo.get_job(j1["job_id"])
        assert after_1 is not None
        assert after_1["status"] == "QUEUED"
        assert after_1["attempt_count"] == 1
        assert after_1["error_code"] == "RuntimeError"

        # Attempt 2 exhausts max_attempts=2 -> permanently FAILED
        assert worker.run_once() == 1
        after_2 = repo.get_job(j1["job_id"])
        assert after_2 is not None
        assert after_2["status"] == "FAILED"
        assert after_2["attempt_count"] == 2
        assert after_2["completed_at"] is not None
        assert "boom-2" in (after_2["error_message"] or "")
    finally:
        eng.dispose()


def test_heartbeat_ownership_lease_recovery_and_graceful_shutdown(tmp_path: Path) -> None:
    db_url = f"sqlite+pysqlite:///{(tmp_path / 'jobs_lease.db').as_posix()}"
    run_migrations(db_url)
    eng = create_db_engine(db_url)
    sf = sessionmaker(bind=eng, expire_on_commit=False)
    repo = JobRepository(sf)
    try:
        j = repo.create_job(
            job_type="candidate_gate_evaluation",
            resource_id="cand-lease",
            actor_id="usr-1",
            payload=_valid_gate_payload("cand-lease"),
            max_attempts=2,
        )
        claimed = repo.claim_next_job(worker_id="w-owner", lease_seconds=30.0)
        assert claimed is not None
        assert claimed["worker_id"] == "w-owner"

        # Wrong worker cannot renew heartbeat or complete job
        assert repo.renew_heartbeat(j["job_id"], worker_id="w-intruder") is False
        assert repo.renew_heartbeat(j["job_id"], worker_id="w-owner") is True
        assert repo.complete_job(j["job_id"], worker_id="w-intruder", result_payload={}) is None

        # Simulate expired lease from crashed w-owner -> recovered & completed by w-recovery
        with sf() as session, session.begin():
            session.execute(
                update(ControlPlaneJobORM)
                .where(ControlPlaneJobORM.job_id == j["job_id"])
                .values(lease_expires_at=datetime.now(tz=UTC) - timedelta(seconds=5))
            )

        metrics = JobMetricsRegistry()
        reg = JobHandlerRegistry()
        started = threading.Event()
        release = threading.Event()

        def _slow_handler(_payload: dict[str, Any]) -> dict[str, Any]:
            started.set()
            release.wait(timeout=5.0)
            return {"decision": "PASS"}

        reg.register("candidate_gate_evaluation", _slow_handler)
        worker = JobWorker(
            session_factory=sf,
            registry=reg,
            config=WorkerConfig(
                worker_id="w-recovery",
                concurrency=1,
                poll_interval_seconds=0.05,
                lease_duration_seconds=5.0,
                heartbeat_interval_seconds=0.05,
                base_backoff_seconds=0.0,
                shutdown_timeout_seconds=5.0,
            ),
            metrics=metrics,
        )
        t = threading.Thread(target=worker.run_forever, daemon=True)
        t.start()
        assert started.wait(timeout=5.0)
        worker.request_stop()
        release.set()
        t.join(timeout=5.0)

        done = repo.get_job(j["job_id"])
        assert done is not None
        assert done["status"] == "SUCCEEDED"
        assert done["attempt_count"] == 2
        prom_text = metrics.format_prometheus()
        assert 'modelship_job_lease_recoveries_total{outcome="requeued"} 1' in prom_text
        assert (
            'modelship_jobs_total{job_type="candidate_gate_evaluation",outcome="succeeded"} 1'
            in prom_text
        )
        assert j["job_id"] not in prom_text  # Bounded labels: no job_id/worker_id in Prometheus
    finally:
        eng.dispose()


def test_mship_worker_run_once_cli(tmp_path: Path) -> None:
    db_url = f"sqlite+pysqlite:///{(tmp_path / 'cli_worker.db').as_posix()}"
    run_migrations(db_url)
    runner = CliRunner()
    res = runner.invoke(
        cli_app,
        [
            "worker",
            "run",
            "--database-url",
            db_url,
            "--worker-id",
            "cli-worker-1",
            "--once",
            "--work-dir",
            str(tmp_path / "work"),
        ],
    )
    assert res.exit_code == 0, res.output
    assert "cli-worker-1 processed 0 job(s)" in res.output
    _ = time  # verify monotonic timing module available
