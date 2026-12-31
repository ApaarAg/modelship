"""Tests for Stage 7 `mship monitor` CLI commands and public Python SDK workflow."""

import json
import socket
import urllib.request
from pathlib import Path

import numpy as np
from typer.testing import CliRunner

import modelship
from modelship.cli.app import app
from modelship.contracts import FeatureSpec, ModelIOSpec, ModelMetadata
from tests.test_deployment_package import _setup_promoted_export

runner = CliRunner()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_monitor_cli_help_and_validation_exit_codes() -> None:
    help_res = runner.invoke(app, ["monitor", "--help"])
    assert help_res.exit_code == 0
    for cmd in ("status", "metrics", "report", "drift", "alerts", "labels", "evaluate"):
        assert cmd in help_res.stdout

    assert runner.invoke(app, ["monitor", "status"]).exit_code == 1
    assert runner.invoke(app, ["monitor", "metrics"]).exit_code == 1
    assert (
        runner.invoke(app, ["monitor", "metrics", "--raw", "--deployment-id", "dep-1"]).exit_code
        == 1
    )  # noqa: E501
    assert runner.invoke(app, ["monitor", "labels", "add"]).exit_code == 1


def test_monitor_cli_end_to_end_live_service_and_sdk(tmp_path: Path) -> None:
    ctx = _setup_promoted_export(tmp_path, environment="staging")
    pkgs_dir = tmp_path / "packages"
    trust_path = tmp_path / "trust" / "policy.json"
    db_path = tmp_path / "mon_cli.db"
    db_url = f"sqlite+pysqlite:///{db_path.as_posix()}"

    modelship.migrate_deploy_database(db_url)
    pkg_dir, _ = modelship.create_deployment_package(
        ctx["rel"].release_id,
        environment="staging",
        output_dir=pkgs_dir,
        releases_dir=ctx["releases_dir"],
        exports_dir=ctx["exports_dir"],
        keys_dir=ctx["keys_dir"],
        trust_policy=ctx["trust_policy"],
    )

    # Save baseline ReferenceProfile matching image [N, 1, 32, 32] & 4 classes
    mm = ModelMetadata(
        name="pkg-model",
        model_version="1.0.0",
        framework="pytorch",
        task="image_classification",
        io_spec=ModelIOSpec(
            inputs=[FeatureSpec(name="image", dtype="float32", shape=[-1, 1, 32, 32])],
            outputs=[FeatureSpec(name="logits", dtype="float32", shape=[-1, 4])],
        ),
    )
    rng = np.random.default_rng(7)
    ref_profile = modelship.build_reference_profile(
        reference_id="ref-cli-1",
        model_metadata=mm,
        release_id=ctx["rel"].release_id,
        inputs={"image": rng.uniform(0.0, 0.3, size=(40, 1, 32, 32)).astype(np.float32)},
        outputs={"logits": rng.normal(0.0, 1.0, size=(40, 4)).astype(np.float32)},
        class_labels=["c0", "c1", "c2", "c3"],
    )
    ref_path = modelship.save_reference_profile(ref_profile, tmp_path / "ref.json")
    assert modelship.load_reference_profile(ref_path).reference_id == "ref-cli-1"

    port = _free_port()
    dep_id = "dep-mon-cli-1"
    dep_rec = modelship.deploy_start(
        pkg_dir,
        environment="staging",
        mode="local-uvicorn",
        database_url=db_url,
        host="127.0.0.1",
        port=port,
        keys_dir=ctx["keys_dir"],
        trust_policy_path=trust_path,
        require_signature=True,
        deployment_id=dep_id,
    )
    base_url = f"http://127.0.0.1:{port}"
    try:
        assert dep_rec.status == "ACTIVE"

        sample_img = [[[[0.2] * 32 for _ in range(32)]]]
        pred_ids: list[str] = []
        pred_classes: list[str] = []
        for _ in range(4):
            req = urllib.request.Request(
                f"{base_url}/v1/predict",
                data=json.dumps({"inputs": {"image": sample_img}}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                pdata = json.loads(resp.read().decode("utf-8"))
            pred_ids.append(pdata["prediction_id"])
            best = int(np.argmax(pdata["outputs"]["logits"][0]))
            pred_classes.append(["c0", "c1", "c2", "c3"][best])

        # 1. mship monitor status (live + DB)
        st_res = runner.invoke(
            app,
            ["monitor", "status", "--url", base_url, "--database-url", db_url, "--json"],
        )
        assert st_res.exit_code == 0, st_res.output
        assert json.loads(st_res.stdout)["ready"] is True

        # 2. mship monitor metrics --raw and --json
        raw_res = runner.invoke(app, ["monitor", "metrics", "--url", base_url, "--raw"])
        assert raw_res.exit_code == 0
        assert "modelship_predictions_total{" in raw_res.stdout

        m_res = runner.invoke(
            app,
            ["monitor", "metrics", "--deployment-id", dep_id, "--database-url", db_url, "--json"],
        )
        assert m_res.exit_code == 0, m_res.output
        assert json.loads(m_res.stdout)["total_requests"] == 4

        # 3. mship monitor labels add + mship monitor evaluate
        lbl_res = runner.invoke(
            app,
            [
                "monitor",
                "labels",
                "add",
                "--prediction-id",
                pred_ids[0],
                "--label",
                pred_classes[0],
                "--database-url",
                db_url,
                "--json",
            ],
        )
        assert lbl_res.exit_code == 0, lbl_res.output

        lbl_file = tmp_path / "batch_labels.json"
        lbl_file.write_text(
            json.dumps(
                [
                    {"prediction_id": pid, "true_label": cls_lbl}
                    for pid, cls_lbl in zip(pred_ids[1:], pred_classes[1:], strict=True)
                ]
            ),
            encoding="utf-8",
        )
        batch_res = runner.invoke(
            app,
            ["monitor", "labels", "add", "--file", str(lbl_file), "--database-url", db_url],
        )
        assert batch_res.exit_code == 0, batch_res.output

        eval_res = runner.invoke(
            app,
            [
                "monitor",
                "evaluate",
                dep_id,
                "--min-samples",
                "4",
                "--database-url",
                db_url,
                "--json",
            ],
        )
        assert eval_res.exit_code == 0, eval_res.output
        assert json.loads(eval_res.stdout)["metrics"]["accuracy"] == 1.0

        # Duplicate label rejected cleanly without --skip-duplicates
        dup_res = runner.invoke(
            app,
            [
                "monitor",
                "labels",
                "add",
                "--prediction-id",
                pred_ids[0],
                "--label",
                pred_classes[0],
                "--database-url",
                db_url,
            ],
        )
        assert dup_res.exit_code == 1

        # 4. mship monitor drift against live service streaming summary
        drift_res = runner.invoke(
            app,
            [
                "monitor",
                "drift",
                "--reference",
                str(ref_path),
                "--url",
                base_url,
                "--deployment-id",
                dep_id,
                "--min-samples",
                "4",
                "--database-url",
                db_url,
                "--persist",
                "--json",
            ],
        )
        assert drift_res.exit_code == 0, drift_res.output
        drift_list = json.loads(drift_res.stdout)
        assert len(drift_list) == 2
        assert {d["scope"] for d in drift_list} == {"INPUT", "PREDICTION"}
        for d in drift_list:
            assert d["status"] in ("NORMAL", "WARNING", "CRITICAL")
            assert d["sample_count"] == 4
            assert d["deployment_id"] == dep_id
            assert d["release_id"] == ctx["rel"].release_id

        # Status --url without --database-url works without touching local DB
        url_only_st = runner.invoke(app, ["monitor", "status", "--url", base_url, "--json"])
        assert url_only_st.exit_code == 0, url_only_st.output
        st_json = json.loads(url_only_st.stdout)
        assert st_json["ready"] is True
        assert st_json["open_alert_count"] is None

        # Drift --persist with MODELSHIP_SERVE_DATABASE_URL resolves env DB without --database-url
        env_drift = runner.invoke(
            app,
            [
                "monitor",
                "drift",
                "--reference",
                str(ref_path),
                "--url",
                base_url,
                "--min-samples",
                "4",
                "--persist",
                "--json",
            ],
            env={"MODELSHIP_SERVE_DATABASE_URL": db_url},
        )
        assert env_drift.exit_code == 0, env_drift.output
        env_drift_list = json.loads(env_drift.stdout)
        assert all(d["deployment_id"] == dep_id for d in env_drift_list)

        # 5. mship monitor report + alerts + SDK parity
        rep_out = tmp_path / "report.json"
        rep_res = runner.invoke(
            app,
            [
                "monitor",
                "report",
                "--url",
                base_url,
                "--deployment-id",
                dep_id,
                "--database-url",
                db_url,
                "--reference",
                str(ref_path),
                "--evaluate",
                "--min-samples",
                "4",
                "--output",
                str(rep_out),
                "--json",
            ],
        )
        assert rep_res.exit_code == 0, rep_res.output
        rep_payload = json.loads(rep_out.read_text(encoding="utf-8"))
        assert rep_payload["deployment_id"] == dep_id
        assert rep_payload["performance"]["metrics"]["accuracy"] == 1.0

        alerts_res = runner.invoke(
            app,
            [
                "monitor",
                "alerts",
                "--deployment-id",
                dep_id,
                "--status",
                "ALL",
                "--database-url",
                db_url,
                "--json",
            ],
        )
        assert alerts_res.exit_code == 0, alerts_res.output

        # SDK direct checks
        sdk_metrics = modelship.get_monitoring_metrics(service_url=base_url)
        assert sdk_metrics.successful_predictions == 4
        sdk_report = modelship.create_monitoring_report(
            service_url=base_url,
            deployment_id=dep_id,
            database_url=db_url,
            reference_profile=ref_profile,
            evaluate_performance=True,
            min_eval_samples=4,
            persist=False,
        )
        assert sdk_report.deployment_id == dep_id
    finally:
        modelship.stop_local_deployment(dep_id)
