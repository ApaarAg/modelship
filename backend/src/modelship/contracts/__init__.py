"""Data contracts and canonical JSON serialization for ModelShip."""

from modelship.contracts.base import CURRENT_SCHEMA_VERSION, ModelShipContract
from modelship.contracts.canonical_json import canonical_dumps, canonical_dumps_bytes
from modelship.contracts.models import (
    ArtifactMetadata,
    CandidateManifest,
    DatasetMetadata,
    FeatureSpec,
    ModelIOSpec,
    ModelMetadata,
    PreprocessSpec,
    PreprocessStep,
)

__all__ = [
    "CURRENT_SCHEMA_VERSION",
    "ArtifactMetadata",
    "CandidateManifest",
    "DatasetMetadata",
    "FeatureSpec",
    "ModelIOSpec",
    "ModelMetadata",
    "ModelShipContract",
    "PreprocessSpec",
    "PreprocessStep",
    "canonical_dumps",
    "canonical_dumps_bytes",
]
