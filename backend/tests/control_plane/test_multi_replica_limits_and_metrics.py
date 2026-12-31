"""Multi-replica tests for shared DB-backed rate limiting and job Prometheus metrics."""

from __future__ import annotations

import multiprocessing
import time
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import update
from sqlalchemy.orm import sessionmaker
from tests.control_plane.test_postgres_integration import pg_db_url  # noqa: F401

from modelship.control_plane.db import ControlPlaneJobORM
from modelship.control_plane.jobs.metrics import format_prometheus_snapshot
from modelship.control_plane.repositories.helpers import utc_now
from modelship.control_plane.repositories.job_repo import JobRepository
from modelship.control_plane.security.rate_limit import SlidingWindowRateLimiter
from modelship.deploy.db import create_db_engine, run_migrations
from modelship.exceptions import PersistenceError, RateLimitError


def _rate_limit_worker(
    db_url: str,
    bucket_key: str,
    limit: int,
    attempts: int,
    barrier: Any,
    out_queue: Any,
) -> None:
    eng = create_db_engine(db_url)
    sf = sessionmaker(bind=eng, expire_on_commit=False)
    limiter = SlidingWindowRateLimiter(session_factory=sf)
    allowed = 0
    denied = 0
    try:
        barrier.wait(timeout=15.0)
        for _ in range(attempts):
            try:
                limiter.check(bucket_key, limit=limit, window_seconds=60)
                allowed += 1
            except RateLimitError:
                denied += 1
        out_queue.put(("ok", allowed, denied))
    except Exception as exc:
        out_queue.put(("err", type(exc).__name__, str(exc)))
    finally:
        eng.dispose()


def _job_claim_worker(
    db_url: str,
    worker_id: str,
    barrier: Any,
    out_queue: Any,
) -> None:
    eng = create_db_engine(db_url)
    sf = sessionmaker(bind=eng, expire_on_commit=False)
    repo = JobRepository(sf)
    claimed_ids: list[str] = []
    try:
        barrier.wait(timeout=15.0)
        for _ in range(10):
            job = repo.claim_next_job(worker_id=worker_id, lease_seconds=30.0)
            if job is None:
                break
            jid = str(job["job_id"])
            claimed_ids.append(jid)
            time.sleep(0.02)
            repo.mark_finished(jid, succeeded=True, result_payload={"worker": worker_id})
        out_queue.put(("ok", worker_id, claimed_ids))
    except Exception as exc:
        out_queue.put(("err", worker_id, f"{type(exc).__name__}: {exc}"))
    finally:
        eng.dispose()


def test_rate_limiter_fails_closed_on_db_outage_and_metrics_from_db(tmp_path: Path) -> None:
    db_url = f"sqlite+pysqlite:///{(tmp_path / 'shared_rl.db').as_posix()}"
    run_migrations(db_url)
    eng = create_db_engine(db_url)
    sf = sessionmaker(bind=eng, expire_on_commit=False)
    try:
        # 1. Shared DB rate limit enforces exact limit across two separate limiter instances
        lim_a = SlidingWindowRateLimiter(session_factory=sf)
        lim_b = SlidingWindowRateLimiter(session_factory=sf)
        lim_a.check("auth:1.2.3.4:/v1/auth/login", limit=2, window_seconds=60)
        lim_b.check("auth:1.2.3.4:/v1/auth/login", limit=2, window_seconds=60)
        with pytest.raises(RateLimitError):
            lim_a.check("auth:1.2.3.4:/v1/auth/login", limit=2, window_seconds=60)

        # 2. DB outage fails closed with PersistenceError (never silently bypasses)
        bad_eng = create_db_engine(
            "postgresql+psycopg://bad:bad@127.0.0.1:1/nonexistent_db",
        )
        bad_sf = sessionmaker(bind=bad_eng, expire_on_commit=False)
        bad_limiter = SlidingWindowRateLimiter(session_factory=bad_sf)
        try:
            with pytest.raises(PersistenceError, match="Rate-limit backend unavailable"):
                bad_limiter.check("auth:1.2.3.4:/v1/auth/login", limit=5, window_seconds=60)
        finally:
            bad_eng.dispose()

        # 3. DB-backed job metrics reflect real rows & lease recoveries with zero double-counting
        repo = JobRepository(sf)
        j1 = repo.create_job(
            job_type="candidate_gate_evaluation",
            resource_id="cand-m1",
            actor_id="u1",
            payload={"candidate_id": "cand-m1"},
            max_attempts=2,
            validate_payload=False,
        )
        claimed = repo.claim_next_job(worker_id="w1", lease_seconds=30.0)
        assert claimed is not None and claimed["job_id"] == j1["job_id"]
        with sf() as session, session.begin():
            session.execute(
                update(ControlPlaneJobORM)
                .where(ControlPlaneJobORM.job_id == j1["job_id"])
                .values(lease_expires_at=utc_now() - timedelta(seconds=5))
            )
        requeued, failed = repo.recover_expired_leases(base_backoff_seconds=0.0)
        assert (requeued, failed) == (1, 0)
        reclaimed = repo.claim_next_job(worker_id="w2", lease_seconds=30.0)
        assert reclaimed is not None and reclaimed["job_id"] == j1["job_id"]
        repo.mark_finished(j1["job_id"], succeeded=True, result_payload={"ok": True})

        snap = repo.get_metrics_snapshot()
        assert snap["in_flight"] == 0
        assert snap["queue_counts"]["SUCCEEDED"] == 1
        assert snap["jobs_total"][("candidate_gate_evaluation", "enqueued")] == 1
        assert snap["jobs_total"][("candidate_gate_evaluation", "succeeded")] == 1
        assert snap["retries_total"]["candidate_gate_evaluation"] == 1
        assert snap["lease_recoveries_total"]["requeued"] == 1
        prom = format_prometheus_snapshot(snap)
        assert 'modelship_job_lease_recoveries_total{outcome="requeued"} 1' in prom
        assert 'modelship_job_queue_depth{status="SUCCEEDED"} 1' in prom
    finally:
        eng.dispose()


@pytest.mark.postgres
def test_pg_multiprocess_rate_limit_and_worker_metrics(pg_db_url: str) -> None:  # noqa: F811
    """Two independent OS processes share exact rate limits, claim jobs once, and share metrics."""
    run_migrations(pg_db_url)
    ctx = multiprocessing.get_context("spawn")

    # 1. Two independent processes race on the same rate-limit bucket (limit=5, 6 each = 12 total)
    rl_barrier = ctx.Barrier(2)
    rl_q = ctx.Queue()
    p1 = ctx.Process(
        target=_rate_limit_worker,
        args=(pg_db_url, "auth:10.0.0.1:/v1/auth/login", 5, 6, rl_barrier, rl_q),
    )
    p2 = ctx.Process(
        target=_rate_limit_worker,
        args=(pg_db_url, "auth:10.0.0.1:/v1/auth/login", 5, 6, rl_barrier, rl_q),
    )
    p1.start()
    p2.start()
    p1.join(timeout=30)
    p2.join(timeout=30)
    results = [rl_q.get(timeout=5), rl_q.get(timeout=5)]
    assert all(r[0] == "ok" for r in results), results
    total_allowed = sum(r[1] for r in results)
    total_denied = sum(r[2] for r in results)
    assert total_allowed == 5, results
    assert total_denied == 7, results

    # 2. Enqueue 6 jobs and run 2 independent worker processes claiming concurrently
    eng = create_db_engine(pg_db_url)
    sf = sessionmaker(bind=eng, expire_on_commit=False)
    repo = JobRepository(sf)
    try:
        expected_ids = set()
        for i in range(6):
            j = repo.create_job(
                job_type="candidate_gate_evaluation",
                resource_id=f"cand-mp-{i}",
                actor_id="u1",
                payload={"candidate_id": f"cand-mp-{i}"},
                validate_payload=False,
            )
            expected_ids.add(str(j["job_id"]))

        jw_barrier = ctx.Barrier(2)
        jw_q = ctx.Queue()
        w1 = ctx.Process(target=_job_claim_worker, args=(pg_db_url, "proc-w1", jw_barrier, jw_q))
        w2 = ctx.Process(target=_job_claim_worker, args=(pg_db_url, "proc-w2", jw_barrier, jw_q))
        w1.start()
        w2.start()
        w1.join(timeout=30)
        w2.join(timeout=30)
        wres = [jw_q.get(timeout=5), jw_q.get(timeout=5)]
        assert all(r[0] == "ok" for r in wres), wres
        c1, c2 = set(wres[0][2]), set(wres[1][2])
        assert c1.isdisjoint(c2), f"Double-claimed jobs: {c1 & c2}"
        assert c1 | c2 == expected_ids

        # Brand-new replica view reads exact cluster-wide metrics from PostgreSQL
        snap = repo.get_metrics_snapshot()
        assert snap["in_flight"] == 0
        assert snap["queue_counts"]["SUCCEEDED"] == 6
        assert snap["jobs_total"][("candidate_gate_evaluation", "enqueued")] == 6
        assert snap["jobs_total"][("candidate_gate_evaluation", "succeeded")] == 6
        assert snap["duration_count"]["candidate_gate_evaluation"] == 6
    finally:
        eng.dispose()
