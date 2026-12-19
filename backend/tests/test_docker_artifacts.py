"""Tests validating Docker, Compose, serving dependencies, and container security hygiene."""

import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_dockerfile_requirements_and_dockerignore_security_hygiene() -> None:
    dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    req_lines = [
        line.strip().lower()
        for line in (REPO_ROOT / "requirements-serve.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    reqs = "\n".join(req_lines)
    dockerignore = (REPO_ROOT / ".dockerignore").read_text(encoding="utf-8")
    env_example = (REPO_ROOT / ".env.serve.example").read_text(encoding="utf-8")

    # Multi-stage, non-root, --no-deps serving install, healthcheck, uvicorn entrypoint
    assert "AS builder" in dockerfile
    assert "AS runtime" in dockerfile
    assert "pip install --no-deps ." in dockerfile
    assert "USER modelship" in dockerfile
    assert "HEALTHCHECK" in dockerfile
    assert "uvicorn" in dockerfile and "modelship.serve.app:app" in dockerfile

    # Serving dependencies must NOT pull PyTorch, MLflow, DVC, or dev test packages
    for forbidden in ("torch", "torchvision", "mlflow", "dvc", "pytest", "ruff"):
        assert forbidden not in reqs

    # Sensitive/heavy local artifacts excluded from Docker build context
    for pattern in (
        ".env",
        ".modelship/",
        "keys/",
        "*.private.pem",
        "*.safetensors",
        "*.onnx",
        "mlflow.db",
        "mlruns/",
        "monitoring/",
        "tests/",
    ):
        assert pattern in dockerignore

    assert "MODELSHIP_SERVE_PACKAGE_DIR=/app/package" in env_example
    assert "MODELSHIP_SERVE_PERSISTENCE_MODE=serve_unrecorded" in env_example


def test_docker_compose_config_validates_cleanly() -> None:
    compose_file = (
        REPO_ROOT / "docker-compose.yml"
        if (REPO_ROOT / "docker-compose.yml").is_file()
        else REPO_ROOT.parent / "docker-compose.yml"
    )
    compose_text = compose_file.read_text(encoding="utf-8")
    assert "postgres:16-alpine" in compose_text
    assert "modelship_pgdata:" in compose_text
    assert "/app/package:ro" in compose_text

    docker_bin = shutil.which("docker")
    if docker_bin is None:
        pytest.skip("docker CLI not installed on PATH")

    proc = subprocess.run(
        [docker_bin, "compose", "-f", str(compose_file), "config", "--quiet"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
