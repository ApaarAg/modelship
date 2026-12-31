"""Core Pydantic 2 data contracts for ModelShip."""

from pathlib import PurePosixPath
from typing import Annotated

from pydantic import Field, field_validator

from modelship.contracts.base import ModelShipContract
from modelship.exceptions import ArtifactIntegrityError
from modelship.hashing import normalize_sha256

NonEmptyStr = Annotated[str, Field(min_length=1)]
ParamScalar = str | int | bool
ParamValue = ParamScalar | list[ParamScalar]


def _validate_relative_posix_path(raw_path: str) -> str:
    """Validate and normalize a safe relative POSIX path."""
    cleaned = raw_path.strip().replace("\\", "/")
    if not cleaned:
        raise ValueError("Relative path cannot be empty.")

    posix_path = PurePosixPath(cleaned)
    if posix_path.is_absolute() or (len(cleaned) >= 2 and cleaned[1] == ":"):
        raise ValueError(f"Path must be relative, got: {raw_path!r}")
    if ".." in posix_path.parts or posix_path.parts == (".",):
        raise ValueError(f"Path traversal or '.' is not allowed: {raw_path!r}")

    return posix_path.as_posix()


class ArtifactMetadata(ModelShipContract):
    """Integrity and storage metadata for a single artifact file."""

    relative_path: NonEmptyStr
    sha256: NonEmptyStr
    size_bytes: int = Field(ge=0)
    media_type: NonEmptyStr

    @field_validator("relative_path")
    @classmethod
    def _check_relative_path(cls, value: str) -> str:
        return _validate_relative_posix_path(value)

    @field_validator("sha256")
    @classmethod
    def _check_sha256(cls, value: str) -> str:
        try:
            return normalize_sha256(value)
        except ArtifactIntegrityError as exc:
            raise ValueError(str(exc)) from exc


class FeatureSpec(ModelShipContract):
    """Typed specification for a single model input or output tensor/feature."""

    name: NonEmptyStr
    dtype: NonEmptyStr
    shape: list[int] = Field(min_length=1)

    @field_validator("shape")
    @classmethod
    def _check_shape(cls, value: list[int]) -> list[int]:
        for dim in value:
            if dim == 0 or dim < -1:
                raise ValueError(
                    f"Shape dimensions must be positive integers or -1 (dynamic), got {dim}."
                )
        return value


class ModelIOSpec(ModelShipContract):
    """Input and output signature specification for a model."""

    inputs: list[FeatureSpec] = Field(min_length=1)
    outputs: list[FeatureSpec] = Field(min_length=1)


class PreprocessStep(ModelShipContract):
    """Single deterministic preprocessing step."""

    name: NonEmptyStr
    kind: NonEmptyStr
    params: dict[NonEmptyStr, ParamValue] = Field(default_factory=dict)


class PreprocessSpec(ModelShipContract):
    """Preprocessing pipeline specification."""

    pipeline_name: NonEmptyStr
    steps: list[PreprocessStep] = Field(min_length=1)


class DatasetMetadata(ModelShipContract):
    """Metadata and artifact integrity record for a dataset."""

    name: NonEmptyStr
    dataset_version: NonEmptyStr
    format: NonEmptyStr
    num_rows: int = Field(ge=0)
    num_columns: int = Field(ge=1)
    artifact: ArtifactMetadata


class ModelMetadata(ModelShipContract):
    """Metadata and I/O contract for a trained model."""

    name: NonEmptyStr
    model_version: NonEmptyStr
    framework: NonEmptyStr
    task: NonEmptyStr
    io_spec: ModelIOSpec


class CandidateManifest(ModelShipContract):
    """Complete release candidate manifest binding model, dataset, preprocessing, and checkpoint."""

    candidate_id: NonEmptyStr
    model: ModelMetadata
    dataset: DatasetMetadata
    preprocess: PreprocessSpec
    checkpoint: ArtifactMetadata
    extra_artifacts: list[ArtifactMetadata] = Field(default_factory=list)
