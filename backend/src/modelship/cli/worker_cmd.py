"""CLI commands for running independent durable ModelShip job workers."""

from __future__ import annotations

import os
import signal
from pathlib import Path
from typing import Annotated

import typer
from sqlalchemy.orm import sessionmaker

from modelship.config import load_config
from modelship.control_plane.config import ControlPlaneSettings
from modelship.control_plane.jobs import JobWorker, WorkerConfig, build_default_handler_registry
from modelship.deploy.db import create_db_engine

worker_app = typer.Typer(
    name="worker",
    help="Run durable PostgreSQL-backed background job workers.",
    no_args_is_help=True,
)


def _resolve_worker_db_url(explicit: str | None) -> str:
    if explicit and explicit.strip():
        return explicit.strip()
    for env_key in ("MODELSHIP_CP_DATABASE_URL", "MODELSHIP_SERVE_DATABASE_URL", "DATABASE_URL"):
        val = os.environ.get(env_key, "").strip()
        if val:
            return val
    typer.echo(
        "Error: Database URL is required (--database-url or MODELSHIP_CP_DATABASE_URL).",
        err=True,
    )
    raise typer.Exit(code=2)


@worker_app.command("run")
def run_worker(
    database_url: Annotated[
        str | None,
        typer.Option("--database-url", help="PostgreSQL SQLAlchemy URL."),
    ] = None,
    worker_id: Annotated[
        str,
        typer.Option("--worker-id", envvar="MODELSHIP_WORKER_ID", help="Explicit worker identity."),
    ] = "",
    concurrency: Annotated[
        int,
        typer.Option(
            "--concurrency",
            min=1,
            max=32,
            envvar="MODELSHIP_WORKER_CONCURRENCY",
            help="Concurrent worker execution slots.",
        ),
    ] = 2,
    poll_interval: Annotated[
        float,
        typer.Option(
            "--poll-interval",
            min=0.05,
            envvar="MODELSHIP_WORKER_POLL_INTERVAL",
            help="Polling interval in seconds when queue is idle.",
        ),
    ] = 0.5,
    lease_seconds: Annotated[
        float,
        typer.Option(
            "--lease-seconds",
            min=5.0,
            envvar="MODELSHIP_WORKER_LEASE_SECONDS",
            help="Job lease duration in seconds.",
        ),
    ] = 60.0,
    heartbeat_seconds: Annotated[
        float,
        typer.Option(
            "--heartbeat-seconds",
            min=1.0,
            envvar="MODELSHIP_WORKER_HEARTBEAT_SECONDS",
            help="Heartbeat renewal interval in seconds.",
        ),
    ] = 15.0,
    work_dir: Annotated[
        Path | None,
        typer.Option("--work-dir", help="ModelShip work directory."),
    ] = None,
    artifacts_dir: Annotated[
        Path | None,
        typer.Option("--artifacts-dir", help="ModelShip artifacts directory."),
    ] = None,
    data_dir: Annotated[
        Path | None,
        typer.Option("--data-dir", help="ModelShip datasets directory."),
    ] = None,
    once: Annotated[
        bool,
        typer.Option("--once", help="Process available queued jobs once and exit."),
    ] = False,
) -> None:
    """Start a durable ModelShip job worker polling PostgreSQL."""
    db_url = _resolve_worker_db_url(database_url)
    cp_settings = ControlPlaneSettings()
    base_cfg = load_config()
    resolved_work = work_dir or cp_settings.work_dir or base_cfg.work_dir
    resolved_artifacts = artifacts_dir or cp_settings.artifacts_dir or (resolved_work / "artifacts")
    resolved_data = data_dir or cp_settings.data_dir or base_cfg.data_dir

    engine = create_db_engine(db_url)
    sf = sessionmaker(bind=engine, expire_on_commit=False)
    registry = build_default_handler_registry(
        session_factory=sf,
        artifacts_dir=resolved_artifacts,
        data_dir=resolved_data,
    )
    worker = JobWorker(
        session_factory=sf,
        registry=registry,
        config=WorkerConfig(
            worker_id=worker_id,
            concurrency=concurrency,
            poll_interval_seconds=poll_interval,
            lease_duration_seconds=lease_seconds,
            heartbeat_interval_seconds=heartbeat_seconds,
        ),
    )

    def _handle_signal(_signum: int, _frame: object) -> None:
        worker.request_stop()

    prev_int = signal.signal(signal.SIGINT, _handle_signal)
    prev_term = signal.signal(signal.SIGTERM, _handle_signal)
    try:
        if once:
            processed = worker.run_once()
            typer.echo(f"Worker {worker.worker_id} processed {processed} job(s).")
        else:
            typer.echo(
                f"Starting worker {worker.worker_id} (concurrency={concurrency}, "
                f"lease={lease_seconds}s)..."
            )
            worker.run_forever()
    finally:
        signal.signal(signal.SIGINT, prev_int)
        signal.signal(signal.SIGTERM, prev_term)
        engine.dispose()
