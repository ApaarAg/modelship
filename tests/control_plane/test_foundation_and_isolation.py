"""Tests for Milestone 9 Stage 1: Control Plane foundation and serving isolation."""

import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from modelship.control_plane.app import create_control_plane_app
from modelship.control_plane.config import ControlPlaneSettings
from modelship.control_plane.pagination import PaginationParams, paginate_sequence
from modelship.deploy.db import run_migrations


def test_serve_and_control_plane_import_independently() -> None:
    """Verify serve app stays free of control_plane/jwt/torch and control_plane boots standalone."""
    serve_proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys, modelship.serve.app; "
                "bad = [m for m in ('modelship.control_plane', 'jwt', 'torch', 'mlflow', 'scipy') "
                "if m in sys.modules]; "
                "assert not bad, f'Unexpected imports in serve: {bad}'"
            ),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert serve_proc.returncode == 0, serve_proc.stderr or serve_proc.stdout

    cp_proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "import modelship.control_plane.app as cp; assert cp.app is not None",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert cp_proc.returncode == 0, cp_proc.stderr or cp_proc.stdout


def test_control_plane_health_info_request_id_and_limits(tmp_path: Path) -> None:
    # Unconfigured database -> live=200, ready=503
    unconfigured = create_control_plane_app(ControlPlaneSettings(environment="test"))
    with TestClient(unconfigured) as client:
        live = client.get("/health/live")
        assert live.status_code == 200
        assert live.json()["service"] == "modelship-control-plane"
        assert "X-Request-ID" in live.headers

        ready = client.get("/health/ready", headers={"X-Request-ID": "req-custom-123"})
        assert ready.status_code == 503
        assert ready.headers["X-Request-ID"] == "req-custom-123"
        assert ready.json()["ready"] is False
        assert ready.json()["database_configured"] is False

        info = client.get("/v1/control-plane/info")
        assert info.status_code == 200
        info_body = info.json()
        assert info_body["service"] == "modelship-control-plane"
        assert info_body["supported_roles"] == ["viewer", "operator", "approver"]

        openapi = client.get("/openapi.json")
        assert openapi.status_code == 200
        assert "/health/live" in openapi.json()["paths"]
        assert "/v1/control-plane/info" in openapi.json()["paths"]

        # Request body size enforcement
        too_big = client.post("/health/live", content=b"x" * 2048)
        assert too_big.status_code in (405, 413)

    # Configured DB with M1-M8 tables only -> ready=503 until Control Plane schema 0003 exists
    db_url = f"sqlite+pysqlite:///{(tmp_path / 'cp_stage1.db').as_posix()}"
    run_migrations(db_url, revision="0002_monitoring_tables")
    migrated_partial = create_control_plane_app(
        ControlPlaneSettings(environment="test", database_url=db_url, max_request_bytes=1024)
    )
    with TestClient(migrated_partial) as client:
        ready = client.get("/health/ready")
        assert ready.status_code == 503
        assert ready.json()["database_healthy"] is True
        assert ready.json()["schema_ready"] is False

    # Upgrade to head (0003) -> ready=200 and schema_ready=True
    run_migrations(db_url)
    migrated_full = create_control_plane_app(
        ControlPlaneSettings(environment="test", database_url=db_url, max_request_bytes=1024)
    )
    with TestClient(migrated_full) as client:
        ready_ok = client.get("/health/ready")
        assert ready_ok.status_code == 200
        assert ready_ok.json()["ready"] is True
        assert ready_ok.json()["database_healthy"] is True
        assert ready_ok.json()["schema_ready"] is True

        oversized = client.post(
            "/health/live",
            content=b"a" * 2048,
            headers={"Content-Length": "2048"},
        )
        assert oversized.status_code == 413
        assert oversized.json()["error_code"] == "payload_too_large"


def test_control_plane_security_config_cors_and_pagination() -> None:
    # Wildcard CORS with credentials is forbidden
    with pytest.raises(ValidationError, match="Wildcard CORS"):
        ControlPlaneSettings(cors_origins=["*"], cors_allow_credentials=True)

    # Staging/production require explicit >=32 char JWT secret
    with pytest.raises(ValidationError, match="JWT_SECRET"):
        ControlPlaneSettings(environment="production")
    with pytest.raises(ValidationError, match="at least 32"):
        ControlPlaneSettings(environment="staging", jwt_secret="short-secret")

    cfg = ControlPlaneSettings(
        environment="production",
        jwt_secret="super-secret-production-signing-key-32bytes!",
        cors_origins=["https://ui.modelship.example"],
    )
    app = create_control_plane_app(cfg)
    with TestClient(app) as client:
        preflight = client.options(
            "/v1/control-plane/info",
            headers={
                "Origin": "https://ui.modelship.example",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert preflight.status_code == 200
        assert (
            preflight.headers.get("access-control-allow-origin") == "https://ui.modelship.example"
        )

        disallowed = client.options(
            "/v1/control-plane/info",
            headers={
                "Origin": "https://evil.example",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert disallowed.headers.get("access-control-allow-origin") is None

    # Pagination helper sanity
    params = PaginationParams(limit=2, offset=2)
    page = paginate_sequence(
        [{"id": i} for i in range(5)],
        limit=params.limit,
        offset=params.offset,
        key=lambda r: r["id"],
        descending=False,
    )
    assert [r["id"] for r in page.items] == [2, 3]
    assert page.pagination.total == 5
    assert page.pagination.has_more is True
