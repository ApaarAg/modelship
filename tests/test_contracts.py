"""Tests for Pydantic 2 data contracts."""

import pytest
from pydantic import ValidationError

from modelship.contracts import (
    CURRENT_SCHEMA_VERSION,
    ArtifactMetadata,
    CandidateManifest,
    DatasetMetadata,
    FeatureSpec,
    ModelIOSpec,
    ModelMetadata,
    PreprocessSpec,
    PreprocessStep,
)
from modelship.exceptions import ContractValidationError

VALID_SHA = "a" * 64


def _sample_manifest() -> CandidateManifest:
    return CandidateManifest(
        candidate_id="cand-001",
        model=ModelMetadata(
            name="pets-classifier",
            model_version="1.0.0",
            framework="pytorch",
            task="image_classification",
            io_spec=ModelIOSpec(
                inputs=[FeatureSpec(name="image", dtype="uint8", shape=[-1, 224, 224, 3])],
                outputs=[FeatureSpec(name="logits", dtype="float32", shape=[-1, 37])],
            ),
        ),
        dataset=DatasetMetadata(
            name="oxford-pets",
            dataset_version="2026.1",
            format="parquet",
            num_rows=7349,
            num_columns=3,
            artifact=ArtifactMetadata(
                relative_path="data/pets.parquet",
                sha256=VALID_SHA,
                size_bytes=1024,
                media_type="application/vnd.apache.parquet",
            ),
        ),
        preprocess=PreprocessSpec(
            pipeline_name="pets-rgb-224",
            steps=[
                PreprocessStep(
                    name="resize",
                    kind="image_resize",
                    params={"width": 224, "height": 224, "antialias": True},
                )
            ],
        ),
        checkpoint=ArtifactMetadata(
            relative_path="artifacts\\model.pt",
            sha256=VALID_SHA.upper(),
            size_bytes=2048,
            media_type="application/octet-stream",
        ),
    )


def test_contract_roundtrip_canonical_json() -> None:
    manifest = _sample_manifest()
    assert manifest.schema_version == CURRENT_SCHEMA_VERSION
    assert manifest.checkpoint.relative_path == "artifacts/model.pt"
    assert manifest.checkpoint.sha256 == VALID_SHA

    raw = manifest.to_canonical_json()
    reloaded = CandidateManifest.from_json(raw)
    assert reloaded == manifest


def test_invalid_contracts_are_rejected() -> None:
    with pytest.raises(ValidationError):
        ArtifactMetadata(
            relative_path="artifacts/model.pt",
            sha256="not-a-sha256",
            size_bytes=10,
            media_type="application/octet-stream",
        )

    with pytest.raises(ValidationError):
        ArtifactMetadata(
            relative_path="../escape.pt",
            sha256=VALID_SHA,
            size_bytes=10,
            media_type="application/octet-stream",
        )

    with pytest.raises(ValidationError):
        FeatureSpec(name="x", dtype="float32", shape=[0, 10])

    with pytest.raises(ValidationError):
        DatasetMetadata(
            name="pets",
            dataset_version="1.0",
            format="csv",
            num_rows=-1,
            num_columns=2,
            artifact=ArtifactMetadata(
                relative_path="data/pets.csv",
                sha256=VALID_SHA,
                size_bytes=10,
                media_type="text/csv",
            ),
        )


def test_from_json_rejects_extra_fields_and_wrong_schema_version() -> None:
    manifest = _sample_manifest()
    payload = manifest.model_dump(mode="python")
    payload["unexpected_field"] = "nope"

    with pytest.raises(ContractValidationError, match="Invalid CandidateManifest"):
        CandidateManifest.from_json(
            manifest.to_canonical_json().replace(
                '"candidate_id":"cand-001"',
                '"candidate_id":"cand-001","unexpected_field":"nope"',
            )
        )

    with pytest.raises(ContractValidationError, match="Invalid CandidateManifest"):
        CandidateManifest.from_json(
            manifest.to_canonical_json().replace(
                '"schema_version":"1.0.0"',
                '"schema_version":"9.9.9"',
                1,
            )
        )
