"""Tests for Milestone 7 `mship deploy` CLI, local uvicorn lifecycle, and Python SDK."""

import json
import socket
import urllib.request
from pathlib import Path

from typer.testing import CliRunner

import modelship
from modelship.cli.app import app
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
