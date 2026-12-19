"""Tests for Stage 2 self-contained deployment packaging and verification."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
import torch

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
from modelship.deploy.package import create_deployment_package, verify_deployment_package
from modelship.exceptions import DeploymentPackageError
from modelship.gates import QualityGateConfig, evaluate_candidate_gate
from modelship.receipts.authorization import authorize_promotion
from modelship.receipts.lifecycle import create_release, revoke_release, verify_release
from modelship.receipts.signing import generate_signing_keypair, sign_receipt
from modelship.train.architectures import build_architecture
from modelship.train.checkpoint import save_checkpoint_safetensors


def _setup_promoted_export(tmp_path: Path, *, environment: str = "staging"):
    model = build_architecture("custom_cnn", num_classes=4, in_channels=1, base_channels=6)
    ckpt = tmp_path / "pkg_custom.safetensors"
    save_checkpoint_safetensors(model, ckpt)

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
    dm = DatasetMetadata(
        name="pkg-data",
        dataset_version="1.0.0",
        format="tensor",
        num_rows=4,
        num_columns=1,
        artifact=ArtifactMetadata(
            relative_path="x.pt",
            sha256="e" * 64,
            size_bytes=32,
            media_type="application/octet-stream",
        ),
    )
    pp = PreprocessSpec(
        pipeline_name="identity-pkg",
        steps=[PreprocessStep(name="id", kind="identity", params={})],
    )
    cand_dir = create_candidate(
        checkpoint_path=ckpt,
        model_metadata=mm,
        dataset_metadata=dm,
        preprocess_spec=pp,
        architecture="custom_cnn",
        candidate_id="cand-pkg-1",
        output_dir=tmp_path / "candidates",
        training_config={"in_channels": 1, "num_classes": 4, "base_channels": 6, "num_blocks": 3},
        class_to_idx={f"c{i}": i for i in range(4)},
    )
    evaluate_candidate_gate(
        cand_dir,
        gate_config=QualityGateConfig(min_accuracy=0.0),
        model=build_architecture("custom_cnn", num_classes=4, in_channels=1, base_channels=6),
        dataset=torch.utils.data.TensorDataset(
            torch.randn(4, 1, 32, 32), torch.tensor([0, 1, 2, 3], dtype=torch.long)
        ),
        class_names=["c0", "c1", "c2", "c3"],
        preprocess_spec=pp,
        device="cpu",
    )

    releases_dir = tmp_path / "releases"
    exports_dir = tmp_path / "exports"
    keys_dir = tmp_path / "keys"
    trust_path = tmp_path / "trust" / "policy.json"

    key_meta = generate_signing_keypair(
        "pkg-signer", keys_dir=keys_dir, trust_policy_path=trust_path, trust_key=True
    )
    rel = create_release(cand_dir, release_version="1.0.0", output_dir=releases_dir)
    sign_receipt(rel.release_id, key_id=key_meta.key_id, keys_dir=keys_dir, output_dir=releases_dir)

    from modelship.receipts.signing import load_trust_policy

    strict_policy = load_trust_policy(trust_policy_path=trust_path).model_copy(
        update={"require_signature": True}
    )
    verify_release(
        rel.release_id, output_dir=releases_dir, keys_dir=keys_dir, trust_policy=strict_policy
    )
    promo = authorize_promotion(
        rel.release_id,
        target_environment=environment,
        reason="Ready for staging",
        confirm=True,
        output_dir=releases_dir,
        keys_dir=keys_dir,
        trust_policy=strict_policy,
    )
    exp = ONNXExporter().export(
        rel.release_id,
        output_dir=exports_dir,
        releases_dir=releases_dir,
        keys_dir=keys_dir,
        trust_policy=strict_policy,
    )
    return {
        "rel": rel,
        "promo": promo,
        "exp": exp,
        "releases_dir": releases_dir,
        "exports_dir": exports_dir,
        "keys_dir": keys_dir,
        "trust_policy": strict_policy,
    }


def test_package_verification_imports_without_torch() -> None:
    """Serving/package verification modules must never eagerly import PyTorch or MLflow."""
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; "
                "from modelship.deploy.package import verify_deployment_package; "
                "assert 'torch' not in sys.modules, f'Unexpected torch: {sys.modules.keys()}'; "
                "assert 'mlflow' not in sys.modules"
            ),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout


def test_create_and_verify_deployment_package_and_tamper_guards(tmp_path: Path) -> None:
    ctx = _setup_promoted_export(tmp_path, environment="staging")
    pkgs_dir = tmp_path / "packages"

    # Missing promotion for production must fail
    with pytest.raises(DeploymentPackageError, match="No approved PromotionAuthorization"):
        create_deployment_package(
            ctx["rel"].release_id,
            environment="production",
            output_dir=pkgs_dir,
            releases_dir=ctx["releases_dir"],
            exports_dir=ctx["exports_dir"],
            keys_dir=ctx["keys_dir"],
            trust_policy=ctx["trust_policy"],
        )

    pkg_dir, manifest = create_deployment_package(
        ctx["rel"].release_id,
        environment="staging",
        output_dir=pkgs_dir,
        releases_dir=ctx["releases_dir"],
        exports_dir=ctx["exports_dir"],
        keys_dir=ctx["keys_dir"],
        trust_policy=ctx["trust_policy"],
    )
    assert manifest.environment == "staging"
    assert (pkg_dir / "model.onnx").is_file()
    assert (pkg_dir / "signature.json").is_file()
    # Never includes private keys or safetensors checkpoints
    assert not list(pkg_dir.glob("*.private.pem"))
    assert not list(pkg_dir.glob("*.safetensors"))

    verified = verify_deployment_package(
        pkg_dir, keys_dir=ctx["keys_dir"], trust_policy=ctx["trust_policy"]
    )
    assert verified == manifest

    # 1. Tamper model.onnx -> rejected
    orig_onnx = (pkg_dir / "model.onnx").read_bytes()
    (pkg_dir / "model.onnx").write_bytes(b"corrupted-onnx")
    with pytest.raises(DeploymentPackageError, match="digest/size mismatch"):
        verify_deployment_package(pkg_dir, trust_policy=ctx["trust_policy"])
    (pkg_dir / "model.onnx").write_bytes(orig_onnx)

    # 2. Tamper preprocess.json -> rejected
    orig_pp = (pkg_dir / "preprocess.json").read_text(encoding="utf-8")
    (pkg_dir / "preprocess.json").write_text(
        orig_pp.replace("identity-pkg", "evil-pp"), encoding="utf-8"
    )
    with pytest.raises(DeploymentPackageError, match="SHA-256 mismatch"):
        verify_deployment_package(pkg_dir, trust_policy=ctx["trust_policy"])
    (pkg_dir / "preprocess.json").write_text(orig_pp, encoding="utf-8")

    # 3. Path traversal in manifest.json -> rejected
    manifest_file = pkg_dir / "manifest.json"
    orig_manifest = manifest_file.read_text(encoding="utf-8")
    bad_manifest = json.loads(orig_manifest)
    bad_manifest["model_relative_path"] = "../escape.onnx"
    manifest_file.write_text(json.dumps(bad_manifest), encoding="utf-8")
    (pkg_dir / "manifest.sha256").unlink()
    with pytest.raises(DeploymentPackageError, match="Unsafe|escapes"):
        verify_deployment_package(pkg_dir, trust_policy=ctx["trust_policy"])
    manifest_file.write_text(orig_manifest, encoding="utf-8")

    # 4. Unexpected extra file (e.g. stray checkpoint or key) -> rejected
    (pkg_dir / "leak.private.pem").write_text("SECRET", encoding="utf-8")
    with pytest.raises(DeploymentPackageError, match="Unexpected or unsafe file"):
        verify_deployment_package(pkg_dir, trust_policy=ctx["trust_policy"])
    (pkg_dir / "leak.private.pem").unlink()

    # 5. Revoked release cannot create new packages
    revoke_release(ctx["rel"].release_id, reason="Security issue", output_dir=ctx["releases_dir"])
    with pytest.raises(DeploymentPackageError, match="cannot be packaged"):
        create_deployment_package(
            ctx["rel"].release_id,
            environment="staging",
            package_id="pkg-revoked",
            output_dir=pkgs_dir,
            releases_dir=ctx["releases_dir"],
            exports_dir=ctx["exports_dir"],
        )


def test_p04c_retired_key_allows_package_and_rollback_while_revoked_key_blocks_untrusted(
    tmp_path: Path,
) -> None:
    """Retired trusted key preserves package verification & rollback; local revoked always fails."""
    from modelship.receipts.authorization import authorize_rollback
    from modelship.receipts.signing import set_key_status

    ctx = _setup_promoted_export(tmp_path, environment="staging")
    pkgs_dir = tmp_path / "packages"
    pkg_dir, _ = create_deployment_package(
        ctx["rel"].release_id,
        environment="staging",
        package_id="pkg-hist-1",
        output_dir=pkgs_dir,
        releases_dir=ctx["releases_dir"],
        exports_dir=ctx["exports_dir"],
        keys_dir=ctx["keys_dir"],
        trust_policy=ctx["trust_policy"],
    )

    # Retire the signing key AFTER package/release creation
    trust_path = tmp_path / "trust" / "policy.json"
    from modelship.receipts.signing import save_trust_policy

    save_trust_policy(ctx["trust_policy"], trust_policy_path=trust_path)
    retired_policy = set_key_status(
        "pkg-signer",
        "retired",
        keys_dir=ctx["keys_dir"],
        trust_policy_path=trust_path,
    ).model_copy(update={"require_signature": True})

    # Deployment package, export, & rollback authorization SUCCEED with retired non-revoked key
    verified = verify_deployment_package(
        pkg_dir, keys_dir=ctx["keys_dir"], trust_policy=retired_policy
    )
    assert verified.release_id == ctx["rel"].release_id

    # Simulate a second active release on staging so rollback back to ctx["rel"] is eligible
    env_file = ctx["releases_dir"] / "environments" / "staging.json"
    env_file.parent.mkdir(parents=True, exist_ok=True)
    env_file.write_text(
        json.dumps({"environment": "staging", "active_release_id": "rel-other-dummy"}),
        encoding="utf-8",
    )
    # Create a dummy current release to satisfy model-name compatibility check
    dummy_dir = ctx["releases_dir"] / "rel-other-dummy"
    dummy_dir.mkdir(parents=True, exist_ok=True)
    (dummy_dir / "release.json").write_text(
        ctx["rel"]
        .model_copy(update={"release_id": "rel-other-dummy", "release_version": "2.0.0"})
        .model_dump_json(),
        encoding="utf-8",
    )
    rb = authorize_rollback(
        ctx["rel"].release_id,
        target_environment="staging",
        reason="Historical rollback under retired key",
        confirm=True,
        output_dir=ctx["releases_dir"],
        keys_dir=ctx["keys_dir"],
        trust_policy=retired_policy,
    )
    assert rb.target_release_id == ctx["rel"].release_id

    # Revoking key rejects verification EVEN when require_signature=False and trusted_entry=None
    set_key_status("pkg-signer", "revoked", keys_dir=ctx["keys_dir"], trust_policy_path=trust_path)
    from modelship.receipts.models import TrustPolicy

    with pytest.raises(DeploymentPackageError, match="revoked"):
        verify_deployment_package(
            pkg_dir,
            keys_dir=ctx["keys_dir"],
            trust_policy=TrustPolicy(require_signature=False),
        )
