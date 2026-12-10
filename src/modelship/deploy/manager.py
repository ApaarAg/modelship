"""Deployment lifecycle orchestration connecting packages, migrations, serving, and DB."""

import contextlib
import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import inspect

from modelship.config import load_config
from modelship.deploy.db import create_db_engine, run_migrations
from modelship.deploy.models import DeploymentRecord, PersistenceMode, PredictionRecord
from modelship.deploy.package import verify_deployment_package
from modelship.deploy.repository import SQLAlchemyPersistenceAdapter
from modelship.exceptions import (
    DeploymentPackageError,
    ModelShipError,
    PersistenceError,
    ServingError,
)
from modelship.hashing import hash_file
from modelship.receipts.lifecycle import _validate_identifier
from modelship.receipts.models import TrustPolicy
from modelship.receipts.signing import load_trust_policy
from modelship.receipts.store import atomic_write_text

DeployMode = Literal["local-uvicorn", "docker-compose"]


def resolve_deploy_database_url(database_url: str | None = None) -> str:
    """Resolve explicit/environment database URL, or default local SQLite path."""
    if database_url is not None and database_url.strip():
        return database_url.strip()
    for env_key in ("MODELSHIP_SERVE_DATABASE_URL", "DATABASE_URL"):
        env_val = os.environ.get(env_key, "").strip()
        if env_val:
            return env_val
    db_file = (load_config().work_dir / "deploy_records.db").resolve().as_posix()
    return f"sqlite+pysqlite:///{db_file}"


def _ensure_migrated_schema(database_url: str) -> None:
    engine = create_db_engine(database_url)
    try:
        tables = set(inspect(engine).get_table_names())
    finally:
        engine.dispose()
    if not {"deployments", "predictions"}.issubset(tables):
        raise PersistenceError(
            "Deployment database tables are not initialized; run 'mship deploy migrate' first.",
            details={"missing_tables": sorted({"deployments", "predictions"} - tables)},
        )


def migrate_deploy_database(database_url: str | None = None) -> str:
    """Apply Alembic database migrations explicitly and return resolved database URL."""
    resolved = resolve_deploy_database_url(database_url)
    if resolved.startswith("sqlite+pysqlite:///"):
        raw_path = resolved.removeprefix("sqlite+pysqlite:///")
        Path(raw_path).parent.mkdir(parents=True, exist_ok=True)
    run_migrations(resolved)
    return resolved


def _pid_record_path(deployment_id: str) -> Path:
    return load_config().work_dir / "run" / f"{deployment_id}.json"


def _deployment_log_path(deployment_id: str) -> Path:
    return load_config().work_dir / "logs" / f"{deployment_id}.log"


def _read_log_tail(log_path: Path | None, *, max_bytes: int = 4096, max_chars: int = 1000) -> str:
    if log_path is None or not log_path.is_file():
        return ""
    try:
        size = log_path.stat().st_size
        with log_path.open("rb") as fh:
            if size > max_bytes:
                fh.seek(-max_bytes, os.SEEK_END)
            return fh.read().decode("utf-8", errors="replace")[-max_chars:]
    except OSError:
        return ""


def _resolve_compose_service_container_id(compose_path: Path, service: str = "api") -> str | None:
    res = subprocess.run(
        ["docker", "compose", "-f", str(compose_path), "ps", "-q", service],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        return None
    for line in res.stdout.splitlines():
        cleaned = line.strip()
        if cleaned:
            return cleaned
    return None


def _cleanup_compose_deployment(
    *,
    compose_path: Path,
    container_id: str | None = None,
    service: str = "api",
) -> None:
    if container_id:
        subprocess.run(
            ["docker", "stop", container_id], capture_output=True, text=True, check=False
        )
        subprocess.run(
            ["docker", "rm", "-f", container_id], capture_output=True, text=True, check=False
        )
        return
    subprocess.run(
        ["docker", "compose", "-f", str(compose_path), "stop", service],
        capture_output=True,
        text=True,
        check=False,
    )
    subprocess.run(
        ["docker", "compose", "-f", str(compose_path), "rm", "-f", service],
        capture_output=True,
        text=True,
        check=False,
    )


def _poll_readiness(
    *,
    host: str,
    port: int,
    expected_deployment_id: str,
    proc: subprocess.Popen[str] | None,
    timeout_seconds: float,
    log_path: Path | None = None,
) -> dict[str, Any]:
    connect_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    url = f"http://{connect_host}:{port}/health/ready"
    deadline = time.monotonic() + timeout_seconds
    last_error = "Timed out waiting for serving readiness."

    while time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            log_tail = _read_log_tail(log_path)
            raise ServingError(
                f"Serving process exited unexpectedly with code {proc.returncode}: {log_tail}",
                details={"returncode": proc.returncode},
            )
        try:
            with urllib.request.urlopen(url, timeout=1.5) as resp:
                if resp.status == 200:
                    payload = json.loads(resp.read().decode("utf-8"))
                    if payload.get("ready") is True and (
                        payload.get("deployment_id") in (None, expected_deployment_id)
                    ):
                        return payload
                    last_error = f"Unexpected readiness response: {payload}"
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read().decode("utf-8", errors="replace")[:500]
            except Exception:
                body = str(exc)
            last_error = f"HTTP {exc.code}: {body}"
        except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
            last_error = str(exc)
        time.sleep(0.25)

    raise ServingError(
        f"Serving instance failed readiness probe at {url} within {timeout_seconds}s: {last_error}",
        details={"url": url},
    )


def deploy_start(
    package_path: Path | str,
    *,
    environment: str = "staging",
    mode: DeployMode = "local-uvicorn",
    database_url: str | None = None,
    host: str = "127.0.0.1",
    port: int = 8000,
    persistence_mode: PersistenceMode = "serve_unrecorded",
    keys_dir: Path | str | None = None,
    trust_policy_path: Path | str | None = None,
    trust_policy: TrustPolicy | None = None,
    require_signature: bool = False,
    deployment_id: str | None = None,
    ready_timeout_seconds: float = 25.0,
    compose_file: Path | str | None = None,
) -> DeploymentRecord:
    """Verify package, start serving runtime, verify live readiness, and persist ACTIVE record."""
    safe_env = _validate_identifier(environment, field_name="environment")
    pkg_dir = Path(package_path).resolve()

    resolved_policy = trust_policy
    if resolved_policy is None and (trust_policy_path is not None or require_signature):
        resolved_policy = load_trust_policy(trust_policy_path=trust_policy_path)
        if require_signature:
            resolved_policy = resolved_policy.model_copy(update={"require_signature": True})

    manifest = verify_deployment_package(
        pkg_dir,
        keys_dir=keys_dir,
        trust_policy=resolved_policy,
    )
    if manifest.environment != safe_env:
        raise DeploymentPackageError(
            f"Package environment {manifest.environment!r} does not match target {safe_env!r}.",
            details={"package_environment": manifest.environment, "target_environment": safe_env},
        )

    db_url = resolve_deploy_database_url(database_url)
    _ensure_migrated_schema(db_url)

    adapter = SQLAlchemyPersistenceAdapter(db_url)
    dep_id = _validate_identifier(
        deployment_id or f"dep-{safe_env}-{uuid.uuid4().hex[:10]}",
        field_name="deployment_id",
    )
    pkg_digest = hash_file(pkg_dir / "manifest.json")

    proc: subprocess.Popen[str] | None = None
    compose_cleanup_path: Path | None = None
    compose_container_id: str | None = None
    try:
        adapter.deployments.create_deployment(
            deployment_id=dep_id,
            release_id=manifest.release_id,
            export_id=manifest.export_id,
            promotion_id=manifest.promotion_id,
            environment=safe_env,
            package_digest_sha256=pkg_digest,
            runtime_backend=manifest.serving_config.runtime_backend,
            runtime_version="pending",
            status="PENDING",
            deployment_metadata={
                "package_dir": str(pkg_dir),
                "mode": mode,
                "host": host,
                "port": int(port),
                "package_id": manifest.package_id,
                "release_version": manifest.release_version,
                "model_name": manifest.model_metadata.name,
                "task": manifest.model_metadata.task,
                "class_labels": [
                    label
                    for label, _ in sorted(manifest.class_to_idx.items(), key=lambda kv: kv[1])
                ]
                if manifest.class_to_idx
                else None,
            },
        )
        adapter.deployments.mark_deploying(dep_id)

        child_env = os.environ.copy()
        child_env["MODELSHIP_SERVE_PACKAGE_DIR"] = str(pkg_dir)
        child_env["MODELSHIP_SERVE_ENVIRONMENT"] = safe_env
        child_env["MODELSHIP_SERVE_HOST"] = host
        child_env["MODELSHIP_SERVE_PORT"] = str(port)
        child_env["MODELSHIP_SERVE_DATABASE_URL"] = db_url
        child_env["MODELSHIP_SERVE_PERSISTENCE_MODE"] = persistence_mode
        child_env["MODELSHIP_SERVE_DEPLOYMENT_ID"] = dep_id
        child_env["MODELSHIP_SERVE_REQUIRE_SIGNATURE"] = "true" if require_signature else "false"
        if trust_policy_path is not None:
            child_env["MODELSHIP_SERVE_TRUST_POLICY_PATH"] = str(Path(trust_policy_path).resolve())
        if keys_dir is not None:
            child_env["MODELSHIP_SERVE_KEYS_DIR"] = str(Path(keys_dir).resolve())

        if mode == "local-uvicorn":
            log_path = _deployment_log_path(dep_id)
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_handle = log_path.open("a", encoding="utf-8")
            try:
                proc = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "uvicorn",
                        "modelship.serve.app:app",
                        "--host",
                        host,
                        "--port",
                        str(port),
                    ],
                    env=child_env,
                    stdout=log_handle,
                    stderr=subprocess.STDOUT,
                    text=True,
                )
            finally:
                log_handle.close()
            _poll_readiness(
                host=host,
                port=port,
                expected_deployment_id=dep_id,
                proc=proc,
                timeout_seconds=ready_timeout_seconds,
                log_path=log_path,
            )
            atomic_write_text(
                _pid_record_path(dep_id),
                json.dumps(
                    {
                        "deployment_id": dep_id,
                        "mode": mode,
                        "pid": proc.pid,
                        "host": host,
                        "port": port,
                        "log_file": str(log_path.resolve()),
                    },
                    indent=2,
                ),
            )
        elif mode == "docker-compose":
            compose_path = (
                Path(compose_file) if compose_file is not None else Path("docker-compose.yml")
            )
            if not compose_path.is_file():
                raise ServingError(f"docker-compose file not found: {compose_path}")
            child_env["MODELSHIP_HOST_PACKAGE_DIR"] = str(pkg_dir)
            child_env["MODELSHIP_SERVE_PORT"] = str(port)
            compose_cleanup_path = compose_path
            up_res = subprocess.run(
                ["docker", "compose", "-f", str(compose_path), "up", "-d", "api"],
                env=child_env,
                capture_output=True,
                text=True,
                check=False,
            )
            compose_container_id = _resolve_compose_service_container_id(compose_path, "api")
            if up_res.returncode != 0:
                raise ServingError(
                    f"docker compose up failed: {up_res.stderr or up_res.stdout}",
                    details={"returncode": up_res.returncode},
                )
            _poll_readiness(
                host=host,
                port=port,
                expected_deployment_id=dep_id,
                proc=None,
                timeout_seconds=ready_timeout_seconds,
            )
            record_payload: dict[str, Any] = {
                "deployment_id": dep_id,
                "mode": mode,
                "compose_file": str(compose_path.resolve()),
                "service": "api",
            }
            if compose_container_id:
                record_payload["container_id"] = compose_container_id
            atomic_write_text(_pid_record_path(dep_id), json.dumps(record_payload, indent=2))
        else:
            raise ServingError(f"Unsupported local deploy mode: {mode!r}")

        rec = adapter.deployments.get_deployment(dep_id)
        if rec is None or rec.status != "ACTIVE":
            rec = adapter.deployments.mark_active(dep_id)
        return rec
    except Exception as exc:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        if compose_cleanup_path is not None:
            with contextlib.suppress(Exception):
                _cleanup_compose_deployment(
                    compose_path=compose_cleanup_path,
                    container_id=compose_container_id,
                )
        with contextlib.suppress(Exception):
            adapter.deployments.mark_failed(dep_id, str(exc))
        if isinstance(exc, ModelShipError):
            raise
        raise ServingError(f"Deployment '{dep_id}' failed: {exc}") from exc
    finally:
        adapter.close()


def stop_local_deployment(deployment_id: str) -> dict[str, Any]:
    """Stop a locally tracked serving process or Docker Compose deployment."""
    safe_id = _validate_identifier(deployment_id, field_name="deployment_id")
    run_file = _pid_record_path(safe_id)
    if not run_file.is_file():
        raise ServingError(f"No active local runtime state found for deployment '{safe_id}'.")

    info = json.loads(run_file.read_text(encoding="utf-8"))
    mode = info.get("mode")
    if mode == "local-uvicorn":
        pid = int(info["pid"])
        with contextlib.suppress(OSError):
            os.kill(pid, signal.SIGTERM)
    elif mode == "docker-compose":
        compose_path = Path(str(info.get("compose_file", "docker-compose.yml")))
        cid = info.get("container_id")
        _cleanup_compose_deployment(
            compose_path=compose_path,
            container_id=str(cid) if cid else None,
            service=str(info.get("service", "api")),
        )
    run_file.unlink(missing_ok=True)
    return {"deployment_id": safe_id, "stopped": True, "mode": mode}


def get_deployment_status(
    deployment_id: str,
    *,
    database_url: str | None = None,
) -> DeploymentRecord:
    """Fetch a durable ``DeploymentRecord`` from the configured database."""
    safe_id = _validate_identifier(deployment_id, field_name="deployment_id")
    db_url = resolve_deploy_database_url(database_url)
    _ensure_migrated_schema(db_url)
    adapter = SQLAlchemyPersistenceAdapter(db_url)
    try:
        rec = adapter.deployments.get_deployment(safe_id)
        if rec is None:
            raise PersistenceError(
                f"Deployment not found: {safe_id}", details={"deployment_id": safe_id}
            )
        return rec
    finally:
        adapter.close()


def list_deployments_for_env(
    *,
    environment: str | None = None,
    database_url: str | None = None,
) -> list[DeploymentRecord]:
    """List durable ``DeploymentRecord`` entries optionally filtered by environment."""
    safe_env = (
        _validate_identifier(environment, field_name="environment")
        if environment is not None
        else None
    )
    db_url = resolve_deploy_database_url(database_url)
    _ensure_migrated_schema(db_url)
    adapter = SQLAlchemyPersistenceAdapter(db_url)
    try:
        return adapter.deployments.list_deployments(environment=safe_env)
    finally:
        adapter.close()


def get_active_deployment_for_env(
    environment: str = "staging",
    *,
    database_url: str | None = None,
) -> DeploymentRecord | None:
    """Return the active ``DeploymentRecord`` for ``environment``, or ``None``."""
    safe_env = _validate_identifier(environment, field_name="environment")
    db_url = resolve_deploy_database_url(database_url)
    _ensure_migrated_schema(db_url)
    adapter = SQLAlchemyPersistenceAdapter(db_url)
    try:
        return adapter.deployments.get_active_deployment(safe_env)
    finally:
        adapter.close()


def list_prediction_records(
    deployment_id: str,
    *,
    limit: int = 100,
    database_url: str | None = None,
) -> list[PredictionRecord]:
    """Return recorded prediction telemetry metadata for ``deployment_id``."""
    safe_id = _validate_identifier(deployment_id, field_name="deployment_id")
    db_url = resolve_deploy_database_url(database_url)
    _ensure_migrated_schema(db_url)
    adapter = SQLAlchemyPersistenceAdapter(db_url)
    try:
        return adapter.predictions.list_predictions(safe_id, limit=limit)
    finally:
        adapter.close()
