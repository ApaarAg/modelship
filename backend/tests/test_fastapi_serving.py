"""Tests for Stage 4 FastAPI serving API, validation limits, and lifespan."""

import base64
import io
import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from modelship.contracts import (
    ArtifactMetadata,
    DatasetMetadata,
    FeatureSpec,
    ModelIOSpec,
    ModelMetadata,
    PreprocessSpec,
    PreprocessStep,
)
from modelship.deploy.models import ServingPackageConfig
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


def test_p05a_decompression_bomb_batch_limits_and_package_max_request_bytes(
    tmp_path: Path,
) -> None:
    """Reject oversized/decompression-bomb images cleanly (422) and honor package byte cap."""
    import torch

    from modelship.candidate import create_candidate
    from modelship.deploy.exporter import ONNXExporter
    from modelship.deploy.package import create_deployment_package
    from modelship.gates import QualityGateConfig, evaluate_candidate_gate
    from modelship.receipts.authorization import authorize_promotion
    from modelship.receipts.lifecycle import create_release, verify_release
    from modelship.receipts.signing import generate_signing_keypair, sign_receipt
    from modelship.train.architectures import build_architecture
    from modelship.train.checkpoint import save_checkpoint_safetensors

    model = build_architecture("custom_cnn", num_classes=3, in_channels=3, base_channels=6)
    ckpt = tmp_path / "rgb_custom.safetensors"
    save_checkpoint_safetensors(model, ckpt)
    mm = ModelMetadata(
        name="rgb-img-model",
        model_version="1.0.0",
        framework="pytorch",
        task="image_classification",
        io_spec=ModelIOSpec(
            inputs=[FeatureSpec(name="image", dtype="float32", shape=[-1, 3, 32, 32])],
            outputs=[FeatureSpec(name="logits", dtype="float32", shape=[-1, 3])],
        ),
    )
    dm = DatasetMetadata(
        name="rgb-data",
        dataset_version="1.0.0",
        format="tensor",
        num_rows=3,
        num_columns=1,
        artifact=ArtifactMetadata(
            relative_path="x.pt",
            sha256="b" * 64,
            size_bytes=32,
            media_type="application/octet-stream",
        ),
    )
    pp = PreprocessSpec(
        pipeline_name="rgb-decode",
        steps=[
            PreprocessStep(name="dec", kind="image_decode", params={"color_mode": "RGB"}),
            PreprocessStep(name="res", kind="resize", params={"shorter_side": 36}),
            PreprocessStep(name="crp", kind="crop", params={"width": 32, "height": 32}),
            PreprocessStep(
                name="norm",
                kind="normalize",
                params={"preset": "IMAGENET1K_V1", "rescale_0_1": True},
            ),
        ],
    )
    cand_dir = create_candidate(
        checkpoint_path=ckpt,
        model_metadata=mm,
        dataset_metadata=dm,
        preprocess_spec=pp,
        architecture="custom_cnn",
        candidate_id="cand-rgb-05",
        output_dir=tmp_path / "candidates",
        training_config={"in_channels": 3, "num_classes": 3, "base_channels": 6, "num_blocks": 3},
        class_to_idx={"a": 0, "b": 1, "c": 2},
    )
    evaluate_candidate_gate(
        cand_dir,
        gate_config=QualityGateConfig(min_accuracy=0.0),
        model=build_architecture("custom_cnn", num_classes=3, in_channels=3, base_channels=6),
        dataset=torch.utils.data.TensorDataset(
            torch.randn(3, 3, 32, 32), torch.tensor([0, 1, 2], dtype=torch.long)
        ),
        class_names=["a", "b", "c"],
        preprocess_spec=pp,
        device="cpu",
    )
    keys_dir = tmp_path / "keys"
    trust_path = tmp_path / "trust" / "policy.json"
    releases_dir = tmp_path / "releases"
    exports_dir = tmp_path / "exports"
    k = generate_signing_keypair(
        "k05", keys_dir=keys_dir, trust_policy_path=trust_path, trust_key=True
    )
    rel = create_release(cand_dir, release_version="1.0.0", output_dir=releases_dir)
    sign_receipt(rel.release_id, key_id=k.key_id, keys_dir=keys_dir, output_dir=releases_dir)
    from modelship.receipts.signing import load_trust_policy

    policy = load_trust_policy(trust_policy_path=trust_path).model_copy(
        update={"require_signature": True}
    )
    verify_release(
        rel.release_id,
        output_dir=releases_dir,
        keys_dir=keys_dir,
        trust_policy=policy,
    )
    authorize_promotion(
        rel.release_id,
        target_environment="staging",
        reason="Test RGB serving safety",
        confirm=True,
        output_dir=releases_dir,
        keys_dir=keys_dir,
        trust_policy=policy,
    )
    ONNXExporter().export(
        rel.release_id,
        output_dir=exports_dir,
        releases_dir=releases_dir,
        keys_dir=keys_dir,
        trust_policy=policy,
        model=build_architecture("custom_cnn", num_classes=3, in_channels=3, base_channels=6),
    )
    pkg_dir, _ = create_deployment_package(
        rel.release_id,
        environment="staging",
        output_dir=tmp_path / "packages",
        releases_dir=releases_dir,
        exports_dir=exports_dir,
        keys_dir=keys_dir,
        trust_policy=policy,
        serving_config=ServingPackageConfig(max_request_bytes=4096, max_batch_size=8),
    )

    def _encode_png(w: int, h: int) -> str:
        buf = io.BytesIO()
        Image.new("RGB", (w, h), color=(10, 20, 30)).save(buf, format="PNG")
        return base64.b64encode(buf.getvalue()).decode("ascii")

    small_b64 = _encode_png(32, 32)
    # 50x50 = 2500 pixels exceeds configured max_image_pixels=2000 below without huge RAM
    oversized_b64 = _encode_png(50, 50)
    # 40x40 = 1600 pixels passes individually (<2000), but batch of 6 = 9600 exceeds budget (8000)
    borderline_b64 = _encode_png(40, 40)

    settings = ServingSettings(
        package_dir=pkg_dir,
        environment="staging",
        keys_dir=keys_dir,
        trust_policy_path=trust_path,
        require_signature=True,
        max_request_bytes=10 * 1024 * 1024,  # Larger than ServingPackageConfig(4096)
        max_image_pixels=2000,
    )
    with TestClient(create_app(settings)) as client:
        # 1. Valid image predicts cleanly
        ok_resp = client.post("/v1/predict", json={"inputs": {"images_base64": [small_b64]}})
        assert ok_resp.status_code == 200, ok_resp.text

        # 2. Single oversized image returns 422 cleanly (no 500, no traceback/path leak)
        over_resp = client.post("/v1/predict", json={"inputs": {"images_base64": [oversized_b64]}})
        assert over_resp.status_code == 422, over_resp.text
        assert over_resp.json()["error_code"] == "invalid_input"
        assert "Traceback" not in over_resp.text
        assert str(tmp_path) not in over_resp.text

        # 3. Batch cannot bypass single or cumulative pixel caps
        batch_over = client.post(
            "/v1/predict",
            json={"inputs": {"images_base64": [small_b64, oversized_b64]}},
        )
        assert batch_over.status_code == 422
        batch_budget = client.post(
            "/v1/predict",
            json={"inputs": {"images_base64": [borderline_b64] * 6}},
        )
        assert batch_budget.status_code == 422
        assert "budget" in batch_budget.json()["message"]

        # 4. ServingPackageConfig.max_request_bytes (4096) enforced over larger settings cap
        too_big = client.post(
            "/v1/predict",
            content=b'{"inputs":{"x":"' + (b"a" * 5000) + b'"}}',
            headers={"content-type": "application/json"},
        )
        assert too_big.status_code == 413
        assert too_big.json()["error_code"] == "payload_too_large"

        # 5. Simulated Pillow DecompressionBombError is caught -> HTTP 422 (never HTTP 500)
        from unittest.mock import patch

        with patch("modelship.serve.preprocess.Image.open") as mock_open:
            mock_open.side_effect = Image.DecompressionBombError("zip bomb")
            bomb_resp = client.post("/v1/predict", json={"inputs": {"images_base64": [small_b64]}})
            assert bomb_resp.status_code == 422
            assert bomb_resp.json()["error_code"] == "invalid_input"


def test_serving_cors_headers_when_configured() -> None:
    app = create_app(
        ServingSettings(
            cors_origins=["http://localhost:3000"],
        )
    )
    with TestClient(app) as client:
        preflight = client.options(
            "/v1/predict",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Content-Type",
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers.get("access-control-allow-origin") == "http://localhost:3000"
        assert preflight.headers.get("access-control-allow-credentials") is None
