"""Tests for Stage 3 PyTorch-free preprocessing adapters and ONNX Runtime inference."""

import base64
import io
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import torch
from PIL import Image

from modelship.candidate import create_candidate
from modelship.contracts import (
    ArtifactMetadata,
    DatasetMetadata,
    FeatureSpec,
    ModelIOSpec,
    ModelMetadata,
    PreprocessSpec,
    PreprocessStep,
)
from modelship.deploy.exporter import ONNXExporter
from modelship.deploy.package import create_deployment_package
from modelship.exceptions import InferenceRuntimeError, ServingError
from modelship.gates import QualityGateConfig, evaluate_candidate_gate
from modelship.preprocess.transforms import build_eval_transforms, build_preprocess_spec
from modelship.receipts.authorization import authorize_promotion
from modelship.receipts.lifecycle import create_release, verify_release
from modelship.serve.runtime import ONNXRuntimeInferenceRuntime
from modelship.train.architectures import build_architecture
from modelship.train.checkpoint import save_checkpoint_safetensors
from tests.test_deployment_package import _setup_promoted_export


def test_serve_runtime_imports_without_torch() -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; "
                "from modelship.serve.runtime import ONNXRuntimeInferenceRuntime; "
                "assert 'torch' not in sys.modules, f'Found torch: {sys.modules.keys()}'; "
                "assert 'mlflow' not in sys.modules"
            ),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout


def test_runtime_multi_input_multi_output_and_validation_guards(tmp_path: Path) -> None:
    class PairNet(torch.nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.fa = torch.nn.Linear(3, 2)
            self.fb = torch.nn.Linear(4, 2)

        def forward(
            self,
            a: torch.Tensor,
            b: torch.Tensor,
        ) -> tuple[torch.Tensor, torch.Tensor]:
            out = self.fa(a) + self.fb(b)
            return out, out * 2.0

    from safetensors.torch import save_file

    net = PairNet()
    ckpt = tmp_path / "pair.safetensors"
    save_file({k: v.detach().cpu() for k, v in sorted(net.state_dict().items())}, str(ckpt))

    mm = ModelMetadata(
        name="pair-net",
        model_version="1.0.0",
        framework="pytorch",
        task="custom_multi",
        io_spec=ModelIOSpec(
            inputs=[
                FeatureSpec(name="a", dtype="float32", shape=[-1, 3]),
                FeatureSpec(name="b", dtype="float32", shape=[-1, 4]),
            ],
            outputs=[
                FeatureSpec(name="primary", dtype="float32", shape=[-1, 2]),
                FeatureSpec(name="scaled", dtype="float32", shape=[-1, 2]),
            ],
        ),
    )
    dm = DatasetMetadata(
        name="pair-data",
        dataset_version="1.0.0",
        format="tensor",
        num_rows=2,
        num_columns=7,
        artifact=ArtifactMetadata(
            relative_path="p.pt",
            sha256="f" * 64,
            size_bytes=16,
            media_type="application/octet-stream",
        ),
    )
    pp = PreprocessSpec(
        pipeline_name="pair-id",
        steps=[PreprocessStep(name="identity", kind="identity", params={})],
    )
    cand_dir = create_candidate(
        checkpoint_path=ckpt,
        model_metadata=mm,
        dataset_metadata=dm,
        preprocess_spec=pp,
        architecture="PairNet",
        candidate_id="cand-pair",
        output_dir=tmp_path / "candidates",
    )
    from modelship.gates.evaluator import TaskEvaluator

    class DummyEval(TaskEvaluator):
        task_name = "custom_multi"

        def evaluate(self, *, model, loader, device, class_names):
            _ = (model, loader, device, class_names)
            return {"accuracy": 1.0, "total_samples": 2}

    evaluate_candidate_gate(
        cand_dir,
        gate_config=QualityGateConfig(min_accuracy=0.5),
        model=PairNet(),
        dataset=torch.utils.data.TensorDataset(torch.randn(2, 3)),
        preprocess_spec=pp,
        task_evaluator=DummyEval(),
        device="cpu",
    )

    releases_dir = tmp_path / "releases"
    exports_dir = tmp_path / "exports"
    pkgs_dir = tmp_path / "packages"

    rel = create_release(cand_dir, release_version="1.0.0", output_dir=releases_dir)
    verify_release(rel.release_id, output_dir=releases_dir)
    authorize_promotion(
        rel.release_id,
        target_environment="staging",
        reason="Test runtime",
        confirm=True,
        output_dir=releases_dir,
    )
    ONNXExporter().export(
        rel.release_id,
        output_dir=exports_dir,
        releases_dir=releases_dir,
        model_adapter=lambda _r, _m: PairNet(),
    )
    pkg_dir, _ = create_deployment_package(
        rel.release_id,
        environment="staging",
        output_dir=pkgs_dir,
        releases_dir=releases_dir,
        exports_dir=exports_dir,
    )

    runtime = ONNXRuntimeInferenceRuntime()
    assert runtime.health().healthy is False

    manifest = runtime.load(pkg_dir)
    assert manifest.package_id.startswith("pkg-")
    assert runtime.health().healthy is True

    # Valid batch inference
    outs = runtime.predict(
        {
            "a": [[1.0, 2.0, 3.0], [0.5, -0.5, 1.5]],
            "b": [[0.1, 0.2, 0.3, 0.4], [1.0, 0.0, -1.0, 2.0]],
        }
    )
    assert set(outs.keys()) == {"primary", "scaled"}
    assert outs["primary"].shape == (2, 2)
    np.testing.assert_allclose(outs["scaled"], outs["primary"] * 2.0, atol=1e-5)

    # Missing input
    with pytest.raises(ServingError, match="Missing required"):
        runtime.predict({"a": [[1.0, 2.0, 3.0]]})

    # Invalid shape
    with pytest.raises(ServingError, match="shape mismatch"):
        runtime.predict({"a": [[1.0, 2.0]], "b": [[1.0, 2.0, 3.0, 4.0]]})

    # Invalid type (string elements)
    with pytest.raises(ServingError, match="incompatible"):
        runtime.predict({"a": [["bad", "bad", "bad"]], "b": [[1.0, 2.0, 3.0, 4.0]]})

    # NaN / Inf rejected
    with pytest.raises(ServingError, match="non-finite"):
        runtime.predict({"a": [[1.0, float("nan"), 3.0]], "b": [[1.0, 2.0, 3.0, 4.0]]})
    with pytest.raises(ServingError, match="non-finite"):
        runtime.predict({"a": [[1.0, float("inf"), 3.0]], "b": [[1.0, 2.0, 3.0, 4.0]]})

    # Inconsistent batch sizes across inputs
    with pytest.raises(ServingError, match="Inconsistent batch sizes"):
        runtime.predict({"a": [[1.0, 2.0, 3.0]], "b": [[1.0, 2.0, 3.0, 4.0], [1.0, 2.0, 3.0, 4.0]]})

    runtime.close()
    assert runtime.health().healthy is False


def test_image_preprocessing_adapter_parity_and_unsupported_rejection(tmp_path: Path) -> None:
    """PIL/NumPy ImageClassificationPreprocessor matches torchvision eval transforms."""
    pp = build_preprocess_spec(augmentation="none")
    model = build_architecture("custom_cnn", num_classes=3, in_channels=3, base_channels=4)
    ckpt = tmp_path / "img_net.safetensors"
    save_checkpoint_safetensors(model, ckpt)

    mm = ModelMetadata(
        name="img-clf",
        model_version="1.0.0",
        framework="pytorch",
        task="image_classification",
        io_spec=ModelIOSpec(
            inputs=[FeatureSpec(name="image", dtype="float32", shape=[-1, 3, 224, 224])],
            outputs=[FeatureSpec(name="logits", dtype="float32", shape=[-1, 3])],
        ),
    )
    dm = DatasetMetadata(
        name="imgs",
        dataset_version="1.0.0",
        format="image",
        num_rows=2,
        num_columns=1,
        artifact=ArtifactMetadata(
            relative_path="x.json",
            sha256="1" * 64,
            size_bytes=16,
            media_type="application/json",
        ),
    )
    cand_dir = create_candidate(
        checkpoint_path=ckpt,
        model_metadata=mm,
        dataset_metadata=dm,
        preprocess_spec=pp,
        architecture="custom_cnn",
        candidate_id="cand-img-pp",
        output_dir=tmp_path / "candidates",
        training_config={"in_channels": 3, "num_classes": 3, "base_channels": 4, "num_blocks": 3},
        class_to_idx={"a": 0, "b": 1, "c": 2},
    )
    evaluate_candidate_gate(
        cand_dir,
        gate_config=QualityGateConfig(min_accuracy=0.0),
        model=build_architecture("custom_cnn", num_classes=3, in_channels=3, base_channels=4),
        dataset=torch.utils.data.TensorDataset(
            torch.randn(2, 3, 224, 224), torch.tensor([0, 1], dtype=torch.long)
        ),
        class_names=["a", "b", "c"],
        preprocess_spec=pp,
        device="cpu",
    )

    releases_dir = tmp_path / "releases"
    exports_dir = tmp_path / "exports"
    pkgs_dir = tmp_path / "packages"
    rel = create_release(cand_dir, release_version="1.0.0", output_dir=releases_dir)
    verify_release(rel.release_id, output_dir=releases_dir)
    authorize_promotion(
        rel.release_id,
        target_environment="staging",
        reason="Image serving",
        confirm=True,
        output_dir=releases_dir,
    )
    ONNXExporter().export(rel.release_id, output_dir=exports_dir, releases_dir=releases_dir)
    pkg_dir, _ = create_deployment_package(
        rel.release_id,
        environment="staging",
        output_dir=pkgs_dir,
        releases_dir=releases_dir,
        exports_dir=exports_dir,
    )

    runtime = ONNXRuntimeInferenceRuntime()
    runtime.load(pkg_dir)

    # Compare PIL/NumPy adapter vs torchvision build_eval_transforms on non-square image
    pil_img = Image.new("RGB", (320, 240), color=(120, 45, 200))
    buf = io.BytesIO()
    pil_img.save(buf, format="PNG")
    b64_img = base64.b64encode(buf.getvalue()).decode("ascii")

    torch_tensor = build_eval_transforms()(pil_img).unsqueeze(0).numpy()
    ort_from_b64 = runtime.predict({"images_base64": [b64_img]})["logits"]
    ort_from_tensor = runtime.predict({"image": torch_tensor})["logits"]
    np.testing.assert_allclose(ort_from_b64, ort_from_tensor, atol=1e-4, rtol=1e-4)

    runtime.close()

    # Unsupported preprocessing spec rejected cleanly
    ctx = _setup_promoted_export(tmp_path / "badpp", environment="staging")
    bad_pkg, _ = create_deployment_package(
        ctx["rel"].release_id,
        environment="staging",
        output_dir=tmp_path / "bad_pkgs",
        releases_dir=ctx["releases_dir"],
        exports_dir=ctx["exports_dir"],
        keys_dir=ctx["keys_dir"],
        trust_policy=ctx["trust_policy"],
    )
    pp_file = bad_pkg / "preprocess.json"
    bad_pp = PreprocessSpec(
        pipeline_name="unsupported-step",
        steps=[PreprocessStep(name="audio_mel", kind="audio_spectrogram", params={})],
    )
    pp_file.write_text(bad_pp.to_canonical_json(), encoding="utf-8")
    # Tampered preprocess fails verify_deployment_package BEFORE runtime builds preprocessor
    with pytest.raises(InferenceRuntimeError, match="SHA-256 mismatch|Unsupported"):
        runtime.load(bad_pkg, trust_policy=ctx["trust_policy"], keys_dir=ctx["keys_dir"])

    # Also test reject unsupported preprocess directly inside build_preprocessor
    from modelship.serve.preprocess import build_preprocessor

    with pytest.raises(Exception, match="Unsupported"):
        build_preprocessor(bad_pp, mm.io_spec)
