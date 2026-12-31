"""Tests for Milestone 7 `mship deploy` CLI, local uvicorn lifecycle, and Python SDK."""

import json
import os
import socket
import subprocess
import urllib.request
from pathlib import Path

from typer.testing import CliRunner

import modelship
from modelship.cli.app import app
from modelship.deploy.db import run_migrations
from modelship.deploy.manager import (
    _deployment_log_path,
    deploy_start,
    stop_local_deployment,
)
from modelship.exceptions import ServingError
from tests.test_deployment_package import _setup_promoted_export

runner = CliRunner()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_deploy_cli_package_verify_start_predict_records_and_stop(tmp_path: Path) -> None:
    ctx = _setup_promoted_export(tmp_path, environment="staging")
    pkgs_dir = tmp_path / "packages"
    trust_path = tmp_path / "trust" / "policy.json"
    db_path = tmp_path / "deploy_cli.db"
    db_url = f"sqlite+pysqlite:///{db_path.as_posix()}"

    # 1. Explicit Alembic migration via CLI
    res_mig = runner.invoke(app, ["deploy", "migrate", "--database-url", db_url])
    assert res_mig.exit_code == 0, res_mig.output

    # 2. Package via CLI
    res_pkg = runner.invoke(
        app,
        [
            "deploy",
            "package",
            ctx["rel"].release_id,
            "--environment",
            "staging",
            "--package-id",
            "pkg-cli-demo",
            "--output-dir",
            str(pkgs_dir),
            "--releases-dir",
            str(ctx["releases_dir"]),
            "--exports-dir",
            str(ctx["exports_dir"]),
            "--keys-dir",
            str(ctx["keys_dir"]),
            "--trust-policy",
            str(trust_path),
            "--require-signature",
            "--json",
        ],
    )
    assert res_pkg.exit_code == 0, res_pkg.output
    pkg_dir = Path(json.loads(res_pkg.stdout)["package_dir"])

    # 3. Verify via CLI
    res_ver = runner.invoke(
        app,
        [
            "deploy",
            "verify",
            str(pkg_dir),
            "--keys-dir",
            str(ctx["keys_dir"]),
            "--trust-policy",
            str(trust_path),
            "--require-signature",
            "--json",
        ],
    )
    assert res_ver.exit_code == 0, res_ver.output
    assert json.loads(res_ver.stdout)["package_id"] == "pkg-cli-demo"

    # Environment mismatch must fail cleanly
    res_bad_env = runner.invoke(
        app,
        [
            "deploy",
            "start",
            str(pkg_dir),
            "--environment",
            "production",
            "--database-url",
            db_url,
            "--keys-dir",
            str(ctx["keys_dir"]),
            "--trust-policy",
            str(trust_path),
            "--require-signature",
        ],
    )
    assert res_bad_env.exit_code == 1

    # 4. Start real local uvicorn deployment, hit HTTP /v1/predict, inspect DB records via CLI, stop
    port = _free_port()
    dep_id = "dep-cli-local-1"
    res_start = runner.invoke(
        app,
        [
            "deploy",
            "start",
            str(pkg_dir),
            "--environment",
            "staging",
            "--mode",
            "local-uvicorn",
            "--database-url",
            db_url,
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--keys-dir",
            str(ctx["keys_dir"]),
            "--trust-policy",
            str(trust_path),
            "--require-signature",
            "--deployment-id",
            dep_id,
            "--json",
        ],
    )
    try:
        assert res_start.exit_code == 0, res_start.output
        dep_payload = json.loads(res_start.stdout)
        assert dep_payload["status"] == "ACTIVE"
        assert dep_payload["deployment_id"] == dep_id

        # Submit real HTTP prediction to running server
        sample_img = [[[[0.25] * 32 for _ in range(32)]]]
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/v1/predict",
            data=json.dumps({"inputs": {"image": sample_img}}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            pred_json = json.loads(resp.read().decode("utf-8"))
        assert pred_json["recorded"] is True
        assert pred_json["prediction_id"].startswith("pred_")

        # Query status, list, active, and records via CLI
        res_st = runner.invoke(
            app, ["deploy", "status", dep_id, "--database-url", db_url, "--json"]
        )
        assert res_st.exit_code == 0, res_st.output
        assert json.loads(res_st.stdout)["status"] == "ACTIVE"

        res_act = runner.invoke(
            app,
            ["deploy", "active", "--environment", "staging", "--database-url", db_url, "--json"],
        )
        assert res_act.exit_code == 0, res_act.output
        assert json.loads(res_act.stdout)["deployment_id"] == dep_id

        res_lst = runner.invoke(
            app,
            ["deploy", "list", "--environment", "staging", "--database-url", db_url, "--json"],
        )
        assert res_lst.exit_code == 0, res_lst.output
        assert len(json.loads(res_lst.stdout)) == 1

        res_rec = runner.invoke(
            app,
            ["deploy", "records", dep_id, "--database-url", db_url, "--json"],
        )
        assert res_rec.exit_code == 0, res_rec.output
        records = json.loads(res_rec.stdout)
        assert len(records) == 1
        assert records[0]["prediction_id"] == pred_json["prediction_id"]
    finally:
        runner.invoke(app, ["deploy", "stop", dep_id])


def test_deploy_python_sdk_workflow(tmp_path: Path) -> None:
    ctx = _setup_promoted_export(tmp_path, environment="staging")
    trust_policy = ctx["trust_policy"]
    pkgs_dir = tmp_path / "packages"
    db_url = f"sqlite+pysqlite:///{(tmp_path / 'sdk_deploy.db').as_posix()}"

    assert modelship.migrate_deploy_database(db_url) == db_url
    pkg_dir, manifest = modelship.create_deployment_package(
        ctx["rel"].release_id,
        environment="staging",
        output_dir=pkgs_dir,
        releases_dir=ctx["releases_dir"],
        exports_dir=ctx["exports_dir"],
        keys_dir=ctx["keys_dir"],
        trust_policy=trust_policy,
    )
    assert (
        modelship.verify_deployment_package(
            pkg_dir, keys_dir=ctx["keys_dir"], trust_policy=trust_policy
        )
        == manifest
    )
    assert len(modelship.list_exports(output_dir=ctx["exports_dir"])) == 1


def test_p02_local_uvicorn_high_volume_stderr_no_deadlock(tmp_path: Path, monkeypatch) -> None:
    """Spawning a serving process writing >1 MB to stderr must log to disk and not deadlock."""
    ctx = _setup_promoted_export(tmp_path, environment="staging")
    pkgs_dir = tmp_path / "packages"
    db_url = f"sqlite+pysqlite:///{(tmp_path / 'p02_stderr.db').as_posix()}"
    run_migrations(db_url)
    pkg_dir, _ = modelship.create_deployment_package(
        ctx["rel"].release_id,
        environment="staging",
        output_dir=pkgs_dir,
        releases_dir=ctx["releases_dir"],
        exports_dir=ctx["exports_dir"],
        keys_dir=ctx["keys_dir"],
        trust_policy=ctx["trust_policy"],
    )

    # Inject a sitecustomize hook into PYTHONPATH for the child process only so uvicorn writes
    # >1.2 MB to stderr both at startup and on a background thread without blocking serving.
    hook_dir = tmp_path / "hook_pypath"
    hook_dir.mkdir(parents=True, exist_ok=True)
    (hook_dir / "sitecustomize.py").write_text(
        "import sys, os\n"
        "if os.environ.get('MODELSHIP_SERVE_DEPLOYMENT_ID') == 'dep-p02-stderr':\n"
        "    chunk = ('X' * 1023) + '\\n'\n"
        "    for _ in range(1300):\n"
        "        sys.stderr.write(chunk)\n"
        "    sys.stderr.flush()\n",
        encoding="utf-8",
    )
    prev_pypath = os.environ.get("PYTHONPATH", "")
    new_pypath = f"{hook_dir}{os.pathsep}{prev_pypath}" if prev_pypath else str(hook_dir)
    monkeypatch.setenv("PYTHONPATH", new_pypath)
    monkeypatch.setenv("MODELSHIP_WORK_DIR", str(tmp_path))

    port = _free_port()
    dep_id = "dep-p02-stderr"
    rec = deploy_start(
        pkg_dir,
        environment="staging",
        mode="local-uvicorn",
        database_url=db_url,
        host="127.0.0.1",
        port=port,
        keys_dir=ctx["keys_dir"],
        trust_policy=ctx["trust_policy"],
        deployment_id=dep_id,
    )
    try:
        assert rec.status == "ACTIVE"
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health/ready", timeout=5) as resp:
            assert resp.status == 200
        log_file = _deployment_log_path(dep_id)
        assert log_file.is_file()
        assert log_file.stat().st_size > 1_000_000
    finally:
        stop_local_deployment(dep_id)


def test_p02_docker_compose_failure_cleanup_and_scoped_stop(tmp_path: Path, monkeypatch) -> None:
    """Compose failures clean up failed container; stopping preserves other services."""
    import pytest

    ctx = _setup_promoted_export(tmp_path, environment="staging")
    pkgs_dir = tmp_path / "packages"
    db_url = f"sqlite+pysqlite:///{(tmp_path / 'p02_compose.db').as_posix()}"
    run_migrations(db_url)
    pkg_dir, _ = modelship.create_deployment_package(
        ctx["rel"].release_id,
        environment="staging",
        output_dir=pkgs_dir,
        releases_dir=ctx["releases_dir"],
        exports_dir=ctx["exports_dir"],
        keys_dir=ctx["keys_dir"],
        trust_policy=ctx["trust_policy"],
    )

    compose_file = tmp_path / "docker-compose.yml"
    compose_file.write_text("services:\n  postgres: {}\n  api: {}\n", encoding="utf-8")
    monkeypatch.setenv("MODELSHIP_WORK_DIR", str(tmp_path))

    docker_cmds: list[list[str]] = []
    created_containers: list[str] = ["cid-postgres", "cid-unrelated-dep"]
    counter = {"n": 0}

    def fake_run(cmd, *args, **kwargs):  # type: ignore[no-untyped-def]
        cmd_list = [str(x) for x in cmd]
        docker_cmds.append(cmd_list)
        if "up" in cmd_list:
            counter["n"] += 1
            cid = f"cid-api-{counter['n']}"
            created_containers.append(cid)
            return subprocess.CompletedProcess(cmd_list, 0, stdout="", stderr="")
        if "ps" in cmd_list and "-q" in cmd_list:
            last_api = [c for c in created_containers if c.startswith("cid-api-")]
            return subprocess.CompletedProcess(
                cmd_list, 0, stdout=(last_api[-1] if last_api else ""), stderr=""
            )
        if cmd_list[:2] == ["docker", "stop"] or cmd_list[:3] == ["docker", "rm", "-f"]:
            target = cmd_list[-1]
            if target in created_containers:
                created_containers.remove(target)
            return subprocess.CompletedProcess(cmd_list, 0, stdout=target, stderr="")
        return subprocess.CompletedProcess(cmd_list, 0, stdout="", stderr="")

    monkeypatch.setattr("modelship.deploy.manager.subprocess.run", fake_run)

    # 1. Failed readiness after container creation cleans up the failed container cleanly
    def failing_poll(**kwargs):  # type: ignore[no-untyped-def]
        raise ServingError("Simulated container readiness failure.")

    monkeypatch.setattr("modelship.deploy.manager._poll_readiness", failing_poll)
    with pytest.raises(ServingError, match="Simulated container readiness failure"):
        deploy_start(
            pkg_dir,
            environment="staging",
            mode="docker-compose",
            database_url=db_url,
            port=_free_port(),
            keys_dir=ctx["keys_dir"],
            trust_policy=ctx["trust_policy"],
            deployment_id="dep-compose-fail",
            compose_file=compose_file,
        )

    assert "cid-api-1" not in created_containers
    assert "cid-postgres" in created_containers
    assert "cid-unrelated-dep" in created_containers
    assert not any("down" in cmd for cmd in docker_cmds)

    # 2. Successful deployment followed by stop removes ONLY that deployment's container
    monkeypatch.setattr(
        "modelship.deploy.manager._poll_readiness", lambda **kwargs: {"ready": True}
    )
    rec_ok = deploy_start(
        pkg_dir,
        environment="staging",
        mode="docker-compose",
        database_url=db_url,
        port=_free_port(),
        keys_dir=ctx["keys_dir"],
        trust_policy=ctx["trust_policy"],
        deployment_id="dep-compose-ok",
        compose_file=compose_file,
    )
    assert rec_ok.status == "ACTIVE"
    assert "cid-api-2" in created_containers

    res_stop = stop_local_deployment("dep-compose-ok")
    assert res_stop["stopped"] is True
    assert "cid-api-2" not in created_containers
    assert "cid-postgres" in created_containers
    assert "cid-unrelated-dep" in created_containers
    assert not any("down" in cmd for cmd in docker_cmds)
