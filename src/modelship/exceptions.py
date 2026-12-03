"""Custom exception hierarchy for ModelShip."""

from typing import Any


class ModelShipError(Exception):
    """Base exception for all ModelShip errors."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        self.message = message
        self.details = details or {}
        super().__init__(message)

    def __str__(self) -> str:
        if not self.details:
            return self.message
        formatted_details = ", ".join(f"{key}={value!r}" for key, value in self.details.items())
        return f"{self.message} ({formatted_details})"


class ConfigError(ModelShipError):
    """Raised when configuration is missing, malformed, or fails validation."""


class EnvironmentCheckError(ModelShipError):
    """Raised when runtime environment prerequisites are not satisfied."""


class ContractValidationError(ModelShipError):
    """Raised when a ModelShip data contract fails schema or value validation."""


class CanonicalJSONError(ModelShipError):
    """Raised when a value cannot be serialized to ModelShip canonical JSON."""


class ArtifactIntegrityError(ModelShipError):
    """Raised when an artifact is missing, unreadable, or fails integrity verification."""


class DataPipelineError(ModelShipError):
    """Raised when dataset download, extraction, or preparation fails."""


class DataValidationError(ModelShipError):
    """Raised when dataset inspection or validation detects critical integrity failures."""


class TrainingError(ModelShipError):
    """Raised when model training, checkpointing, or dataset loading fails."""


class CandidateError(ModelShipError):
    """Raised when candidate packaging or loading fails."""


class QualityGateError(ModelShipError):
    """Raised when quality-gate configuration or execution fails."""


class ReleaseError(ModelShipError):
    """Raised when release creation, verification, or state transition fails."""


class SignatureError(ModelShipError):
    """Raised when cryptographic key handling or signature verification fails."""


class AttestationError(ModelShipError):
    """Raised when external artifact attestation verification fails."""


class AuthorizationError(ModelShipError):
    """Raised when promotion or rollback authorization is invalid or denied."""


class ExportError(ModelShipError):
    """Raised when model export or export validation fails."""


class DeploymentPackageError(ModelShipError):
    """Raised when deployment package creation or verification fails."""


class ServingError(ModelShipError):
    """Raised when inference serving request handling or initialization fails."""


class InferenceRuntimeError(ServingError):
    """Raised when loading or running an inference runtime backend fails."""


class PersistenceError(ModelShipError):
    """Raised when database persistence of deployments or predictions fails."""


class MonitoringError(ModelShipError):
    """Raised when monitoring telemetry, drift detection, labeling, or alerting fails."""


class ControlPlaneError(ModelShipError):
    """Base exception for HTTP control-plane orchestration and state errors."""


class AuthenticationError(ControlPlaneError):
    """Raised when user credentials, access tokens, or refresh sessions are invalid."""


class PermissionDeniedError(ControlPlaneError):
    """Raised when an authenticated actor lacks the required role permission."""


class ResourceNotFoundError(ControlPlaneError):
    """Raised when a requested control-plane resource does not exist."""


class ConflictError(ControlPlaneError):
    """Raised when an operation conflicts with current state or an active lock."""


class RateLimitError(ControlPlaneError):
    """Raised when an IP or actor exceeds configured rate limits."""


class CLIError(ModelShipError):
    """Raised when a CLI command fails to execute."""

    def __init__(
        self,
        message: str,
        *,
        exit_code: int = 1,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.exit_code = exit_code
        super().__init__(message, details=details)
