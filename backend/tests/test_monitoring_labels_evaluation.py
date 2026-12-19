"""Tests for Stage 5 delayed ground-truth labeling and classification/regression evaluation."""

from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest
import torch
from fastapi.testclient import TestClient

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
from modelship.deploy.db import run_migrations
from modelship.deploy.exporter import ONNXExporter
from modelship.deploy.package import create_deployment_package
from modelship.exceptions import MonitoringError
from modelship.gates import QualityGateConfig, evaluate_candidate_gate
from modelship.gates.evaluator import TaskEvaluator
from modelship.monitor.evaluation import (
    evaluate_deployment_performance,
    evaluate_pairs_direct,
    ingest_ground_truth_labels,
)
from modelship.monitor.models import GroundTruthLabelInput
from modelship.receipts.authorization import authorize_promotion
from modelship.receipts.lifecycle import create_release, verify_release
from modelship.serve.app import create_app
from modelship.serve.config import ServingSettings
from tests.test_deployment_package import _setup_promoted_export


def test_delayed_classification_labeling_validation_duplicates_and_receipt_immutability(
    tmp_path: Path,
) -> None:
    db_url = f"sqlite+pysqlite:///{(tmp_path / 'eval_clf.db').as_posix()}"
    run_migrations(db_url)

    ctx = _setup_promoted_export(tmp_path, environment="staging")
    receipt_before = (ctx["releases_dir"] / ctx["rel"].release_id / "receipt.json").read_bytes()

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
        database_url=db_url,
        deployment_id="dep-eval-clf",
    )
    sample_img = [[[[0.2] * 32 for _ in range(32)]]]
    pred_ids: list[str] = []
    predicted_classes: list[str] = []
    with TestClient(create_app(settings)) as client:
        for _ in range(6):
            r = client.post("/v1/predict", json={"inputs": {"image": sample_img}})
            assert r.status_code == 200
            data = r.json()
            pred_ids.append(data["prediction_id"])
            logits = data["outputs"]["logits"][0]
            best_idx = int(np.argmax(logits))
            predicted_classes.append(["c0", "c1", "c2", "c3"][best_idx])

    # Unknown prediction ID rejected cleanly
    with pytest.raises(MonitoringError, match="Unknown prediction_id"):
        ingest_ground_truth_labels(
            [GroundTruthLabelInput(prediction_id="pred_nonexistent", true_label="c0")],
            database_url=db_url,
        )

    # Invalid class label outside class_labels rejected cleanly
    with pytest.raises(MonitoringError, match="not in declared"):
        ingest_ground_truth_labels(
            [GroundTruthLabelInput(prediction_id=pred_ids[0], true_label="not_a_class")],
            database_url=db_url,
        )

    # Below min_samples -> INSUFFICIENT_DATA cleanly before labels suffice
    ingest_ground_truth_labels(
        [
            GroundTruthLabelInput(prediction_id=pred_ids[0], true_label=predicted_classes[0]),
            GroundTruthLabelInput(prediction_id=pred_ids[1], true_label=predicted_classes[1]),
        ],
        database_url=db_url,
    )
    low_eval = evaluate_deployment_performance("dep-eval-clf", database_url=db_url, min_samples=5)
    assert low_eval.status == "INSUFFICIENT_DATA"
    assert low_eval.metrics == {}

    # Duplicate label rejected unless skip_duplicates=True
    with pytest.raises(MonitoringError, match="already recorded"):
        ingest_ground_truth_labels(
            [GroundTruthLabelInput(prediction_id=pred_ids[0], true_label="c0")],
            database_url=db_url,
        )

    # Ingest remaining 4 labels (2 correct, 2 wrong on purpose) with skip_duplicates
    more = [
        GroundTruthLabelInput(prediction_id=pred_ids[0], true_label=predicted_classes[0]),  # dup
        GroundTruthLabelInput(prediction_id=pred_ids[2], true_label=predicted_classes[2]),
        GroundTruthLabelInput(prediction_id=pred_ids[3], true_label=predicted_classes[3]),
        GroundTruthLabelInput(
            prediction_id=pred_ids[4],
            true_label="c3" if predicted_classes[4] != "c3" else "c0",
        ),
        GroundTruthLabelInput(
            prediction_id=pred_ids[5],
            true_label="c2" if predicted_classes[5] != "c2" else "c1",
        ),
    ]
    inserted = ingest_ground_truth_labels(more, database_url=db_url, skip_duplicates=True)
    assert len(inserted) == 4

    eval_ok = evaluate_deployment_performance("dep-eval-clf", database_url=db_url, min_samples=5)
    assert eval_ok.status == "OK"
    assert eval_ok.matched_prediction_count == 6
    assert eval_ok.metrics["accuracy"] == pytest.approx(4 / 6, abs=1e-4)
    assert "macro_precision" in eval_ok.metrics
    assert "macro_recall" in eval_ok.metrics
    assert "macro_f1" in eval_ok.metrics

    # Immutable release receipt was untouched
    receipt_after = (ctx["releases_dir"] / ctx["rel"].release_id / "receipt.json").read_bytes()
    assert receipt_after == receipt_before


def test_delayed_regression_serving_and_evaluation(tmp_path: Path) -> None:
    """End-to-end linear ONNX regression deployment -> predictions -> delayed numeric labels."""

    class LinearReg(torch.nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.lin = torch.nn.Linear(2, 1)
            with torch.no_grad():
                self.lin.weight.copy_(torch.tensor([[2.0, -1.0]]))
                self.lin.bias.fill_(5.0)

        def forward(self, x: torch.Tensor) -> torch.Tensor:
            return self.lin(x)

    from safetensors.torch import save_file

    net = LinearReg()
    ckpt = tmp_path / "linreg.safetensors"
    save_file({k: v.detach().cpu() for k, v in net.state_dict().items()}, str(ckpt))

    mm = ModelMetadata(
        name="lin-reg",
        model_version="1.0.0",
        framework="pytorch",
        task="regression",
        io_spec=ModelIOSpec(
            inputs=[FeatureSpec(name="x", dtype="float32", shape=[-1, 2])],
            outputs=[FeatureSpec(name="y_hat", dtype="float32", shape=[-1, 1])],
        ),
    )
    dm = DatasetMetadata(
        name="reg-ds",
        dataset_version="1.0.0",
        format="tensor",
        num_rows=4,
        num_columns=2,
        artifact=ArtifactMetadata(
            relative_path="r.pt",
            sha256="a" * 64,
            size_bytes=8,
            media_type="application/octet-stream",
        ),
    )
    pp = PreprocessSpec(
        pipeline_name="id",
        steps=[PreprocessStep(name="id", kind="identity", params={})],
    )
    cand_dir = create_candidate(
        checkpoint_path=ckpt,
        model_metadata=mm,
        dataset_metadata=dm,
        preprocess_spec=pp,
        architecture="LinearReg",
        candidate_id="cand-reg",
        output_dir=tmp_path / "candidates",
    )

    class _PassRegEval(TaskEvaluator):
        task_name = "regression"

        def evaluate(self, *, model, loader, device, class_names):
            _ = (model, loader, device, class_names)
            return {"rmse": 0.1, "total_samples": 10}

    evaluate_candidate_gate(
        cand_dir,
        gate_config=QualityGateConfig(custom_max_thresholds={"rmse": 1.0}),
        model=LinearReg(),
        dataset=torch.utils.data.TensorDataset(torch.randn(10, 2)),
        preprocess_spec=pp,
        task_evaluator=_PassRegEval(),
        device="cpu",
    )
    rel_dir = tmp_path / "releases"
    exp_dir = tmp_path / "exports"
    pkg_root = tmp_path / "packages"
    rel = create_release(cand_dir, release_version="1.0.0", output_dir=rel_dir)
    verify_release(rel.release_id, output_dir=rel_dir)
    authorize_promotion(
        rel.release_id,
        target_environment="staging",
        reason="Reg deploy",
        confirm=True,
        output_dir=rel_dir,
    )
    ONNXExporter().export(
        rel.release_id,
        output_dir=exp_dir,
        releases_dir=rel_dir,
        model_adapter=lambda _r, _m: LinearReg(),
    )
    pkg_dir, _ = create_deployment_package(
        rel.release_id,
        environment="staging",
        output_dir=pkg_root,
        releases_dir=rel_dir,
        exports_dir=exp_dir,
    )

    db_url = f"sqlite+pysqlite:///{(tmp_path / 'reg.db').as_posix()}"
    run_migrations(db_url)
    settings = ServingSettings(package_dir=pkg_dir, database_url=db_url, deployment_id="dep-reg-1")
    pairs: list[tuple[str, float]] = []
    with TestClient(create_app(settings)) as client:
        for val in (1.0, 2.0, 3.0, 4.0, 5.0):
            resp = client.post("/v1/predict", json={"inputs": {"x": [[val, 0.0]]}})
            assert resp.status_code == 200
            y_true = 2.0 * val + 5.0 + 0.5  # consistent +0.5 offset error
            pairs.append((resp.json()["prediction_id"], y_true))

    ingest_ground_truth_labels(
        [GroundTruthLabelInput(prediction_id=pid, true_label=yt) for pid, yt in pairs],
        database_url=db_url,
    )
    res = evaluate_deployment_performance(
        "dep-reg-1",
        database_url=db_url,
        min_samples=5,
        until=datetime(2099, 1, 1, tzinfo=UTC),
    )
    assert res.status == "OK"
    assert res.metrics["mae"] == pytest.approx(0.5, abs=1e-4)
    assert res.metrics["rmse"] == pytest.approx(0.5, abs=1e-4)
    assert res.metrics["r2_computable"] is True
    assert res.metrics["r2"] is not None and res.metrics["r2"] > 0.9

    # Non-numeric label rejected cleanly for regression
    with pytest.raises(MonitoringError, match="Invalid numeric"):
        ingest_ground_truth_labels(
            [GroundTruthLabelInput(prediction_id=pairs[0][0], true_label="cat")],
            database_url=db_url,
        )


def test_direct_evaluation_supports_custom_adapter() -> None:
    class RankAdapter:
        task_name = "ranking"

        def evaluate(self, y_true, y_pred, *, class_labels=None):
            _ = class_labels
            hits = sum(1 for t, p in zip(y_true, y_pred, strict=True) if t == p)
            return {"hit_rate": hits / len(y_true), "total_samples": len(y_true)}, []

    res = evaluate_pairs_direct(
        ["doc1", "doc2", "doc3"],
        ["doc1", "doc9", "doc3"],
        task="ranking",
        min_samples=3,
        evaluation_adapter=RankAdapter(),
    )
    assert res.status == "OK"
    assert res.metrics["hit_rate"] == pytest.approx(2 / 3)


def test_labels_reject_bool_support_multitarget_and_outcome_task_fallback(tmp_path: Path) -> None:
    import math

    from pydantic import ValidationError

    from modelship.deploy.db import run_migrations
    from modelship.deploy.repository import SQLAlchemyPersistenceAdapter
    from modelship.monitor.evaluation import (
        evaluate_deployment_performance,
        validate_and_normalize_label,
    )
    from modelship.monitor.models import GroundTruthLabelRecord, PredictionOutcomeItem

    with pytest.raises(ValidationError):
        GroundTruthLabelInput(prediction_id="p1", true_label=True)
    with pytest.raises(ValidationError):
        GroundTruthLabelInput(prediction_id="p2", true_label=math.nan)
    with pytest.raises(ValidationError):
        GroundTruthLabelRecord(
            label_id="l1",
            prediction_id="p1",
            deployment_id="d1",
            release_id="rel-1",
            task="classification",
            true_label=False,
        )

    assert validate_and_normalize_label([1.25, 2.5], task="regression") == [1.25, 2.5]
    with pytest.raises(MonitoringError):
        validate_and_normalize_label([1.25, True], task="regression")

    db_url = f"sqlite+pysqlite:///{(tmp_path / 'mon_eval_wave1.db').as_posix()}"
    run_migrations(db_url)
    dep_repo = SQLAlchemyPersistenceAdapter(db_url)
    try:
        # No `task` key in deployment_metadata; should resolve from PredictionOutcomeORM.task
        dep_repo.deployments.create_deployment(
            deployment_id="dep-reg-fallback",
            release_id="rel-reg-1",
            export_id="exp-reg-1",
            promotion_id="prom-reg-1",
            environment="staging",
            package_digest_sha256="b" * 64,
            runtime_backend="onnxruntime",
            runtime_version="1.20.0",
            status="ACTIVE",
            deployment_metadata={},
        )
        base_dt = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
        for idx, (pred_vec, true_vec) in enumerate(
            [([1.0, 2.0], [1.0, 2.0]), ([2.0, 4.0], [2.5, 3.5]), ([3.0, 6.0], [3.0, 6.0])]
        ):
            dep_repo.record_prediction(
                prediction_id=f"reg-p-{idx}",
                deployment_id="dep-reg-fallback",
                release_id="rel-reg-1",
                model_version="v1.0.0",
                request_id=f"req-reg-{idx}",
                requested_at=base_dt,
                completed_at=base_dt,
                latency_ms=4.0,
                status="SUCCESS",
                batch_size=1,
                predicted_outcomes=[
                    PredictionOutcomeItem(
                        sample_index=0,
                        task="regression",
                        predicted_value=pred_vec,
                    )
                ],
            )
            ingest_ground_truth_labels(
                [GroundTruthLabelInput(prediction_id=f"reg-p-{idx}", true_label=true_vec)],
                database_url=db_url,
            )

        # Replay first prediction with mismatched label using skip_duplicates=True
        replayed = ingest_ground_truth_labels(
            [GroundTruthLabelInput(prediction_id="reg-p-0", true_label="invalid-replay")],
            database_url=db_url,
            skip_duplicates=True,
        )
        assert replayed == []

        perf = evaluate_deployment_performance(
            "dep-reg-fallback",
            database_url=db_url,
            min_samples=3,
        )
        assert perf.task == "regression"
        assert perf.status == "OK"
        assert "mae" in perf.metrics
    finally:
        dep_repo.close()
