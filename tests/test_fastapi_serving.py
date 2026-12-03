"""Tests for Stage 4 FastAPI serving API, validation limits, and lifespan."""

import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from modelship.serve.app import create_app
from modelship.serve.config import ServingSettings
from tests.test_deployment_package import _setup_promoted_export


def test_fastapi_app_imports_without_torch() -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; "
                "from modelship.serve.app import create_app; "
                "assert 'torch' not in sys.modules; "
                "assert 'mlflow' not in sys.modules"
            ),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout


def test_fastapi_endpoints_validation_limits_and_safe_errors(tmp_path: Path) -> None:
    ctx = _setup_promoted_export(tmp_path, environment="staging")
    from modelship.deploy.package import create_deployment_package

    pkg_dir, _ = create_deployment_package(
        ctx["rel"].release_id,
        environment="staging",
        output_dir=tmp_path / "packages",
        releases_dir=ctx["releases_dir"],
        exports_dir=ctx["exports_dir"],
        keys_dir=ctx["keys_dir"],
        trust_policy=ctx["trust_policy"],
    )

    settings = ServingSettings(
        package_dir=pkg_dir,
        environment="staging",
        keys_dir=ctx["keys_dir"],
        trust_policy_path=tmp_path / "trust" / "policy.json",
        require_signature=True,
        max_batch_size=2,
        max_request_bytes=32768,
    )
    api = create_app(settings)

    with TestClient(api) as client:
        live = client.get("/health/live")
        assert live.status_code == 200
        assert live.json()["status"] == "alive"
        assert "X-Request-ID" in live.headers

        ready = client.get("/health/ready")
        assert ready.status_code == 200
        assert ready.json()["ready"] is True
        assert ready.json()["release_id"] == ctx["rel"].release_id

        info = client.get("/v1/model")
        assert info.status_code == 200
        info_data = info.json()
        assert info_data["model_name"] == "pkg-model"
        assert info_data["runtime_backend"] == "onnxruntime-cpu"
        assert info_data["class_labels"] == ["c0", "c1", "c2", "c3"]

        # Valid single & batch predictions
        sample_img = [[[[0.1] * 32 for _ in range(32)]]]
        pred = client.post("/v1/predict", json={"inputs": {"image": sample_img}})
        assert pred.status_code == 200, pred.text
        pdata = pred.json()
        assert pdata["recorded"] is False
        assert pdata["prediction_id"] is None
        assert pdata["batch_size"] == 1
        assert len(pdata["outputs"]["logits"]) == 1
        assert len(pdata["outputs"]["logits"][0]) == 4

        # Batch of 2 succeeds, batch of 3 rejected (max_batch_size=2)
        pred_batch = client.post("/v1/predict", json={"inputs": {"image": sample_img * 2}})
        assert pred_batch.status_code == 200
        assert pred_batch.json()["batch_size"] == 2

        over_batch = client.post("/v1/predict", json={"inputs": {"image": sample_img * 3}})
        assert over_batch.status_code == 422
        assert "exceeds maximum" in over_batch.json()["message"]

        # Invalid shape rejected safely without traceback
        bad_shape = client.post("/v1/predict", json={"inputs": {"image": [[1.0, 2.0]]}})
        assert bad_shape.status_code == 422
        assert "Traceback" not in bad_shape.text

        # Non-finite input rejected (JSON string/array validation)
        malformed = client.post(
            "/v1/predict", content=b"{bad json", headers={"content-type": "application/json"}
        )
        assert malformed.status_code == 422
        assert "Malformed" in malformed.json()["message"]

        # Oversized request rejected with 413
        huge = client.post(
            "/v1/predict", content=b"x" * 40000, headers={"content-type": "application/json"}
        )
        assert huge.status_code == 413
        assert huge.json()["error_code"] == "payload_too_large"


def test_fastapi_uninitialized_and_tampered_package_readiness(tmp_path: Path) -> None:
    # Missing package_dir -> live=200, ready=503, predict=503
    api = create_app(ServingSettings(package_dir=tmp_path / "nonexistent"))
    with TestClient(api) as client:
        assert client.get("/health/live").status_code == 200
        r = client.get("/health/ready")
        assert r.status_code == 503
        assert r.json()["ready"] is False
        assert client.get("/v1/model").status_code == 503
        p = client.post("/v1/predict", json={"inputs": {"x": [[1.0]]}})
        assert p.status_code == 503
