"""Tests for Stage 5 Alembic migrations, SQLAlchemy repositories, and DB failure modes."""

import subprocess
import sys
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import inspect

from modelship.deploy.db import create_db_engine, run_migrations
from modelship.deploy.package import create_deployment_package
from modelship.deploy.repository import SQLAlchemyPersistenceAdapter
from modelship.exceptions import PersistenceError
from modelship.serve.app import create_app
from modelship.serve.config import ServingSettings
from tests.test_deployment_package import _setup_promoted_export


def test_db_modules_import_without_torch() -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; "
                "from modelship.deploy.repository import SQLAlchemyPersistenceAdapter; "
                "assert 'torch' not in sys.modules; "
                "assert 'mlflow' not in sys.modules"
            ),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout


def test_alembic_migrations_and_repositories_and_failure_modes(tmp_path: Path) -> None:
    db_file = tmp_path / "test_deploy.db"
    db_url = f"sqlite+pysqlite:///{db_file.as_posix()}"

    # Upgrade -> downgrade -> upgrade cycle
    run_migrations(db_url)
    engine = create_db_engine(db_url)
    tables = set(inspect(engine).get_table_names())
    assert {"deployments", "predictions"}.issubset(tables)
    engine.dispose()

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.downgrade(cfg, "base")
    engine2 = create_db_engine(db_url)
    assert "deployments" not in set(inspect(engine2).get_table_names())
    engine2.dispose()

    run_migrations(db_url)

    # Package verified model for serving + DB recording tests
    ctx = _setup_promoted_export(tmp_path, environment="staging")
    pkg_dir, _ = create_deployment_package(
        ctx["rel"].release_id,
        environment="staging",
        output_dir=tmp_path / "packages",
        releases_dir=ctx["releases_dir"],
        exports_dir=ctx["exports_dir"],
        keys_dir=ctx["keys_dir"],
        trust_policy=ctx["trust_policy"],
    )

    sample_img = [[[[0.1] * 32 for _ in range(32)]]]
    settings = ServingSettings(
        package_dir=pkg_dir,
        environment="staging",
        keys_dir=ctx["keys_dir"],
        trust_policy_path=tmp_path / "trust" / "policy.json",
        require_signature=True,
        database_url=db_url,
        deployment_id="dep-test-001",
    )

    # 1. Normal DB persistence returns recorded=True with committed prediction_id
    with TestClient(create_app(settings)) as client:
        ready = client.get("/health/ready")
        assert ready.status_code == 200
        assert ready.json()["database_healthy"] is True

        resp = client.post("/v1/predict", json={"inputs": {"image": sample_img}})
        assert resp.status_code == 200, resp.text
        pdata = resp.json()
        assert pdata["recorded"] is True
        assert pdata["prediction_id"].startswith("pred_")
        assert pdata["deployment_id"] == "dep-test-001"

    adapter = SQLAlchemyPersistenceAdapter(db_url)
    dep = adapter.deployments.get_deployment("dep-test-001")
    assert dep is not None
    assert dep.status == "ACTIVE"
    preds = adapter.predictions.list_predictions("dep-test-001")
    assert len(preds) == 1
    assert preds[0].prediction_id == pdata["prediction_id"]
    assert preds[0].batch_size == 1

    # Second deployment in same env supersedes first
    dep2 = adapter.deployments.create_deployment(
        deployment_id="dep-test-002",
        release_id=ctx["rel"].release_id,
        export_id=ctx["exp"].export_id,
        promotion_id=ctx["promo"].promotion_id,
        environment="staging",
        package_digest_sha256="a" * 64,
        runtime_backend="onnxruntime-cpu",
        runtime_version="1.0",
        status="DEPLOYING",
    )
    assert dep2.status == "DEPLOYING"
    active2 = adapter.deployments.mark_active("dep-test-002")
    assert active2.status == "ACTIVE"
    assert active2.previous_deployment_id == "dep-test-001"
    assert adapter.deployments.get_deployment("dep-test-001").status == "SUPERSEDED"  # type: ignore[union-attr]

    # SQL injection payload handled safely via parameterized SQLAlchemy queries
    assert adapter.deployments.get_deployment("dep-test-001' OR '1'='1") is None
    assert adapter.deployments.get_active_deployment("staging' OR '1'='1") is None
    adapter.close()

    # 2. DB failure behavior: serve_unrecorded vs fail_closed
    class FailingDBAdapter(SQLAlchemyPersistenceAdapter):
        def ping(self) -> bool:
            return False

        def record_prediction(self, **kwargs):  # type: ignore[override]
            raise PersistenceError("Simulated database outage")

    failing_adapter = FailingDBAdapter(db_url)
    unrecorded_app = create_app(
        settings.model_copy(
            update={"deployment_id": "dep-unrec-001", "persistence_mode": "serve_unrecorded"}
        ),
        persistence=failing_adapter,
    )
    with TestClient(unrecorded_app) as client:
        # require_database_ready=False -> still serves with recorded=False
        r = client.get("/health/ready")
        assert r.status_code == 200
        assert r.json()["database_healthy"] is False

        p = client.post("/v1/predict", json={"inputs": {"image": sample_img}})
        assert p.status_code == 200
        assert p.json()["recorded"] is False
        assert p.json()["prediction_id"] is None

    # fail_closed rejects prediction with 503 when DB write fails
    failing_adapter2 = FailingDBAdapter(db_url)
    closed_app = create_app(
        settings.model_copy(
            update={
                "deployment_id": "dep-closed-001",
                "persistence_mode": "fail_closed",
                "require_database_ready": True,
            }
        ),
        persistence=failing_adapter2,
    )
    with TestClient(closed_app) as client:
        r_closed = client.get("/health/ready")
        assert r_closed.status_code == 503
        p_closed = client.post("/v1/predict", json={"inputs": {"image": sample_img}})
        assert p_closed.status_code == 503
        assert p_closed.json()["error_code"] == "persistence_unavailable"


def test_prediction_repository_checks_foreign_key(tmp_path: Path) -> None:
    db_url = f"sqlite+pysqlite:///{(tmp_path / 'fk.db').as_posix()}"
    run_migrations(db_url)
    adapter = SQLAlchemyPersistenceAdapter(db_url)
    from datetime import UTC, datetime

    now = datetime.now(tz=UTC)
    with pytest.raises(PersistenceError):
        adapter.record_prediction(
            prediction_id="pred_orphan",
            deployment_id="nonexistent-dep",
            release_id="rel-1",
            model_version="1.0.0",
            request_id="req-1",
            requested_at=now,
            completed_at=now,
            latency_ms=1.0,
            status="SUCCESS",
            batch_size=1,
        )
    adapter.close()


def test_postgres_engine_configures_fail_fast_timeouts() -> None:
    engine = create_db_engine("postgresql+psycopg://modelship:pw@127.0.0.1:59999/db")
    try:
        assert engine.pool._timeout == 2.0  # type: ignore[attr-defined]
    finally:
        engine.dispose()
