"""Tests for Stage 1 ONNX export contracts, parity validation, and CLI."""

import json
from pathlib import Path

import onnxruntime as ort
import pytest
import torch
from safetensors.torch import save_file
from typer.testing import CliRunner

from modelship.candidate import create_candidate
from modelship.cli.app import app
from modelship.contracts import (
    ArtifactMetadata,
    DatasetMetadata,
    FeatureSpec,
    ModelIOSpec,
    ModelMetadata,
    PreprocessSpec,
    PreprocessStep,
)
from modelship.deploy.exporter import (
    ONNXExporter,
    list_exports,
    load_export_record,
    verify_onnx_export,
)
from modelship.exceptions import ExportError
from modelship.gates import QualityGateConfig, evaluate_candidate_gate
from modelship.receipts.lifecycle import create_release, revoke_release, verify_release
from modelship.train.architectures import build_architecture
from modelship.train.checkpoint import save_checkpoint_safetensors
from tests.test_release_creation import _make_evaluated_candidate

runner = CliRunner()


def test_onnx_export_builtin_non_resnet_and_non_37_class(tmp_path: Path) -> None:
    """Built-in custom_cnn with 1-channel 48x48 input and 5 classes exports cleanly to ONNX."""
    model = build_architecture("custom_cnn", num_classes=5, in_channels=1, base_channels=8)
    ckpt = tmp_path / "custom_1ch.safetensors"
    save_checkpoint_safetensors(model, ckpt)

    mm = ModelMetadata(
        name="grayscale-digits",
        model_version="1.0.0",
        framework="pytorch",
        task="image_classification",
        io_spec=ModelIOSpec(
            inputs=[FeatureSpec(name="image", dtype="float32", shape=[-1, 1, 48, 48])],
            outputs=[FeatureSpec(name="logits", dtype="float32", shape=[-1, 5])],
        ),
    )
    dm = DatasetMetadata(
        name="digits",
        dataset_version="1.0.0",
        format="tensor",
        num_rows=10,
        num_columns=1,
        artifact=ArtifactMetadata(
            relative_path="train.pt",
            sha256="b" * 64,
            size_bytes=32,
            media_type="application/octet-stream",
        ),
    )
    pp = PreprocessSpec(
        pipeline_name="identity-1ch",
        steps=[PreprocessStep(name="identity", kind="identity", params={})],
    )
    cand_dir = create_candidate(
        checkpoint_path=ckpt,
        model_metadata=mm,
        dataset_metadata=dm,
        preprocess_spec=pp,
        architecture="custom_cnn",
        candidate_id="cand-1ch",
        output_dir=tmp_path / "candidates",
        training_config={"in_channels": 1, "num_classes": 5, "base_channels": 8, "num_blocks": 3},
        class_to_idx={f"c{i}": i for i in range(5)},
    )
    ds = torch.utils.data.TensorDataset(
        torch.randn(5, 1, 48, 48),
        torch.tensor([0, 1, 2, 3, 4], dtype=torch.long),
    )
    evaluate_candidate_gate(
        cand_dir,
        gate_config=QualityGateConfig(min_accuracy=0.0),
        model=build_architecture("custom_cnn", num_classes=5, in_channels=1, base_channels=8),
        dataset=ds,
        class_names=[f"c{i}" for i in range(5)],
        preprocess_spec=pp,
        device="cpu",
    )

    releases_dir = tmp_path / "releases"
    exports_dir = tmp_path / "exports"
    rel = create_release(cand_dir, release_version="1.0.0", output_dir=releases_dir)

    # Unverified release cannot be exported
    with pytest.raises(ExportError, match="must be verified"):
        ONNXExporter().export(rel.release_id, output_dir=exports_dir, releases_dir=releases_dir)

    verify_release(rel.release_id, output_dir=releases_dir)
    exp = ONNXExporter().export(rel.release_id, output_dir=exports_dir, releases_dir=releases_dir)

    assert exp.exported_format == "onnx"
    assert exp.source_architecture == "custom_cnn"
    assert exp.input_shapes == {"image": [-1, 1, 48, 48]}
    assert exp.output_shapes == {"logits": [-1, 5]}
    assert exp.validation.status == "VALID"
    assert exp.validation.parity_passed is True
    assert exp.validation.max_abs_error < 1e-4

    # Verify ONNX Runtime runs dynamically on batch=4 without PyTorch
    sess = ort.InferenceSession(
        str(exports_dir / exp.export_id / exp.exported_relative_path),
        providers=["CPUExecutionProvider"],
    )
    out = sess.run(["logits"], {"image": torch.randn(4, 1, 48, 48).numpy()})[0]
    assert out.shape == (4, 5)

    assert load_export_record(exp.export_id, output_dir=exports_dir) == exp
    assert len(list_exports(output_dir=exports_dir)) == 1
    assert (
        verify_onnx_export(exp.export_id, output_dir=exports_dir, releases_dir=releases_dir).status
        == "VALID"
    )


def test_onnx_export_custom_multi_input_multi_output_module(tmp_path: Path) -> None:
    """Arbitrary user-supplied multi-input/multi-output nn.Module exports via explicit adapter."""

    class DualTower(torch.nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.proj_a = torch.nn.Linear(4, 3)
            self.proj_b = torch.nn.Linear(6, 3)

        def forward(
            self,
            features_a: torch.Tensor,
            features_b: torch.Tensor,
        ) -> tuple[torch.Tensor, torch.Tensor]:
            emb = self.proj_a(features_a) + self.proj_b(features_b)
            score = emb.sum(dim=-1, keepdim=True)
            return score, emb

    net = DualTower()
    ckpt = tmp_path / "dual.safetensors"
    save_file({k: v.detach().cpu() for k, v in sorted(net.state_dict().items())}, str(ckpt))

    mm = ModelMetadata(
        name="dual-tower",
        model_version="2.0.0",
        framework="pytorch",
        task="custom_multi_output",
        io_spec=ModelIOSpec(
            inputs=[
                FeatureSpec(name="features_a", dtype="float32", shape=[-1, 4]),
                FeatureSpec(name="features_b", dtype="float32", shape=[-1, 6]),
            ],
            outputs=[
                FeatureSpec(name="score", dtype="float32", shape=[-1, 1]),
                FeatureSpec(name="embedding", dtype="float32", shape=[-1, 3]),
            ],
        ),
    )
    dm = DatasetMetadata(
        name="multi-tab",
        dataset_version="1.0.0",
        format="tensor",
        num_rows=4,
        num_columns=10,
        artifact=ArtifactMetadata(
            relative_path="tab.pt",
            sha256="c" * 64,
            size_bytes=32,
            media_type="application/octet-stream",
        ),
    )
    pp = PreprocessSpec(
        pipeline_name="identity-dual",
        steps=[PreprocessStep(name="identity", kind="identity", params={})],
    )
    cand_dir = create_candidate(
        checkpoint_path=ckpt,
        model_metadata=mm,
        dataset_metadata=dm,
        preprocess_spec=pp,
        architecture="DualTower",
        candidate_id="cand-dual",
        output_dir=tmp_path / "candidates",
    )
    # Write passing gate artifacts using evaluate_candidate_gate with a custom evaluator
    from modelship.gates.evaluator import TaskEvaluator

    class DummyEval(TaskEvaluator):
        task_name = "custom_multi_output"

        def evaluate(
            self,
            *,
            model: torch.nn.Module,
            loader: torch.utils.data.DataLoader[tuple[torch.Tensor, ...]],
            device: torch.device,
            class_names: list[str],
        ) -> dict[str, float]:
            _ = (model, loader, device, class_names)
            return {"accuracy": 1.0, "total_samples": 2}

    evaluate_candidate_gate(
        cand_dir,
        gate_config=QualityGateConfig(min_accuracy=0.5),
        model=DualTower(),
        dataset=torch.utils.data.TensorDataset(torch.randn(2, 4)),
        preprocess_spec=pp,
        task_evaluator=DummyEval(),
        device="cpu",
    )

    releases_dir = tmp_path / "releases"
    exports_dir = tmp_path / "exports"
    rel = create_release(cand_dir, release_version="2.0.0", output_dir=releases_dir)
    verify_release(rel.release_id, output_dir=releases_dir)

    # Without adapter, unknown custom architecture fails safely without arbitrary code exec
    with pytest.raises(ExportError, match="not a built-in"):
        ONNXExporter().export(rel.release_id, output_dir=exports_dir, releases_dir=releases_dir)

    exp = ONNXExporter().export(
        rel.release_id,
        output_dir=exports_dir,
        releases_dir=releases_dir,
        model_adapter=lambda _rec, _meta: DualTower(),
    )
    assert exp.validation.status == "VALID"
    assert exp.input_shapes == {"features_a": [-1, 4], "features_b": [-1, 6]}
    assert exp.output_shapes == {"score": [-1, 1], "embedding": [-1, 3]}

    recheck = verify_onnx_export(
        exp.export_id,
        output_dir=exports_dir,
        releases_dir=releases_dir,
        model=DualTower(),
    )
    assert recheck.status == "VALID"


def test_corrupted_onnx_and_revoked_release_and_export_cli(tmp_path: Path) -> None:
    cand_dir = _make_evaluated_candidate(tmp_path, candidate_id="cand-exp-cli")
    releases_dir = tmp_path / "releases"
    exports_dir = tmp_path / "exports"

    rel = create_release(cand_dir, release_version="1.0.0", output_dir=releases_dir)
    verify_release(rel.release_id, output_dir=releases_dir)

    # CLI requires adapter for non-built-in TinyNet; test built-in export CLI + failure handling!
    # Also construct a built-in architecture release for CLI happy path:
    model = build_architecture("custom_cnn", num_classes=3, in_channels=1, base_channels=4)
    ckpt = tmp_path / "cli_custom.safetensors"
    save_checkpoint_safetensors(model, ckpt)
    mm = ModelMetadata(
        name="cli-custom",
        model_version="1.0.0",
        framework="pytorch",
        task="image_classification",
        io_spec=ModelIOSpec(
            inputs=[FeatureSpec(name="image", dtype="float32", shape=[-1, 1, 32, 32])],
            outputs=[FeatureSpec(name="logits", dtype="float32", shape=[-1, 3])],
        ),
    )
    dm = DatasetMetadata(
        name="tiny-imgs",
        dataset_version="1.0.0",
        format="tensor",
        num_rows=3,
        num_columns=1,
        artifact=ArtifactMetadata(
            relative_path="x.pt",
            sha256="d" * 64,
            size_bytes=32,
            media_type="application/octet-stream",
        ),
    )
    pp = PreprocessSpec(
        pipeline_name="id-cli",
        steps=[PreprocessStep(name="id", kind="identity", params={})],
    )
    cand_builtin = create_candidate(
        checkpoint_path=ckpt,
        model_metadata=mm,
        dataset_metadata=dm,
        preprocess_spec=pp,
        architecture="custom_cnn",
        candidate_id="cand-builtin-cli",
        output_dir=tmp_path / "candidates_cli",
        training_config={"in_channels": 1, "num_classes": 3, "base_channels": 4, "num_blocks": 3},
        class_to_idx={"a": 0, "b": 1, "c": 2},
    )
    evaluate_candidate_gate(
        cand_builtin,
        gate_config=QualityGateConfig(min_accuracy=0.0),
        model=build_architecture("custom_cnn", num_classes=3, in_channels=1, base_channels=4),
        dataset=torch.utils.data.TensorDataset(
            torch.randn(3, 1, 32, 32), torch.tensor([0, 1, 2], dtype=torch.long)
        ),
        class_names=["a", "b", "c"],
        preprocess_spec=pp,
        device="cpu",
    )
    rel_cli = create_release(cand_builtin, release_version="1.0.0", output_dir=releases_dir)
    verify_release(rel_cli.release_id, output_dir=releases_dir)

    res_create = runner.invoke(
        app,
        [
            "export",
            "create",
            rel_cli.release_id,
            "--export-id",
            "exp-cli-1",
            "--output-dir",
            str(exports_dir),
            "--releases-dir",
            str(releases_dir),
            "--json",
        ],
    )
    assert res_create.exit_code == 0, res_create.output
    assert json.loads(res_create.stdout)["export_id"] == "exp-cli-1"

    res_show = runner.invoke(
        app,
        ["export", "show", "exp-cli-1", "--output-dir", str(exports_dir)],
    )
    assert res_show.exit_code == 0, res_show.output
    assert "exp-cli-1" in res_show.output

    res_list = runner.invoke(
        app,
        ["export", "list", "--output-dir", str(exports_dir), "--json"],
    )
    assert res_list.exit_code == 0, res_list.output
    assert len(json.loads(res_list.stdout)) == 1

    res_ver = runner.invoke(
        app,
        [
            "export",
            "verify",
            "exp-cli-1",
            "--output-dir",
            str(exports_dir),
            "--releases-dir",
            str(releases_dir),
        ],
    )
    assert res_ver.exit_code == 0, res_ver.output

    # Corrupt model.onnx -> CLI verify exits 1 cleanly
    (exports_dir / "exp-cli-1" / "model.onnx").write_bytes(b"corrupted-onnx-bytes")
    res_bad = runner.invoke(
        app,
        [
            "export",
            "verify",
            "exp-cli-1",
            "--output-dir",
            str(exports_dir),
            "--releases-dir",
            str(releases_dir),
        ],
    )
    assert res_bad.exit_code == 1
    assert "INVALID" in res_bad.output

    # Revoked release cannot be exported
    revoke_release(rel_cli.release_id, reason="Broken", output_dir=releases_dir)
    res_rev = runner.invoke(
        app,
        [
            "export",
            "create",
            rel_cli.release_id,
            "--export-id",
            "exp-cli-revoked",
            "--output-dir",
            str(exports_dir),
            "--releases-dir",
            str(releases_dir),
        ],
    )
    assert res_rev.exit_code == 1
