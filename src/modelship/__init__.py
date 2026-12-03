"""ModelShip: Open-source ML Release Engineering Toolkit."""

from typing import Any

from modelship.config import ModelShipConfig, load_config
from modelship.exceptions import (
    ArtifactIntegrityError,
    AttestationError,
    AuthorizationError,
    CandidateError,
    CanonicalJSONError,
    CLIError,
    ConfigError,
    ContractValidationError,
    DataPipelineError,
    DataValidationError,
    DeploymentPackageError,
    EnvironmentCheckError,
    ExportError,
    InferenceRuntimeError,
    ModelShipError,
    PersistenceError,
    QualityGateError,
    ReleaseError,
    ServingError,
    SignatureError,
    TrainingError,
)
from modelship.logging import configure_logging, get_logger
from modelship.version import __version__, get_version

_SDK_EXPORTS = frozenset(
    {
        "activate_release",
        "authorize_promotion",
        "authorize_rollback",
        "create_candidate",
        "create_candidate_from_run",
        "create_deployment_package",
        "create_release",
        "deploy_start",
        "evaluate_candidate",
        "generate_signing_keypair",
        "get_active_deployment_for_env",
        "get_active_release",
        "get_deployment_status",
        "list_deployments_for_env",
        "list_exports",
        "list_keys",
        "list_prediction_records",
        "list_releases",
        "load_export_record",
        "load_release",
        "load_release_receipt",
        "load_rollback_authorization",
        "load_trust_policy",
        "migrate_deploy_database",
        "read_candidate_reports",
        "revoke_release",
        "run_quality_gate",
        "set_key_status",
        "sign_receipt",
        "stop_local_deployment",
        "trust_public_key",
        "verify_candidate",
        "verify_deployment_package",
        "verify_onnx_export",
        "verify_receipt_signature",
        "verify_release",
        "verify_release_receipt",
    }
)


def __getattr__(name: str) -> Any:
    if name in _SDK_EXPORTS:
        from modelship import sdk

        return getattr(sdk, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(__all__)


__all__ = [
    "ArtifactIntegrityError",
    "AttestationError",
    "AuthorizationError",
    "CLIError",
    "CandidateError",
    "CanonicalJSONError",
    "ConfigError",
    "ContractValidationError",
    "DataPipelineError",
    "DataValidationError",
    "DeploymentPackageError",
    "EnvironmentCheckError",
    "ExportError",
    "InferenceRuntimeError",
    "ModelShipConfig",
    "ModelShipError",
    "PersistenceError",
    "QualityGateError",
    "ReleaseError",
    "ServingError",
    "SignatureError",
    "TrainingError",
    "__version__",
    "activate_release",
    "authorize_promotion",
    "authorize_rollback",
    "configure_logging",
    "create_candidate",
    "create_candidate_from_run",
    "create_deployment_package",
    "create_release",
    "deploy_start",
    "evaluate_candidate",
    "generate_signing_keypair",
    "get_active_deployment_for_env",
    "get_active_release",
    "get_deployment_status",
    "get_logger",
    "get_version",
    "list_deployments_for_env",
    "list_exports",
    "list_keys",
    "list_prediction_records",
    "list_releases",
    "load_config",
    "load_export_record",
    "load_release",
    "load_release_receipt",
    "load_rollback_authorization",
    "load_trust_policy",
    "migrate_deploy_database",
    "read_candidate_reports",
    "revoke_release",
    "run_quality_gate",
    "set_key_status",
    "sign_receipt",
    "stop_local_deployment",
    "trust_public_key",
    "verify_candidate",
    "verify_deployment_package",
    "verify_onnx_export",
    "verify_receipt_signature",
    "verify_release",
    "verify_release_receipt",
]
