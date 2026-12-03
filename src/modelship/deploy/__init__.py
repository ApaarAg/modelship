"""Model export, deployment packaging, database records, and deployment lifecycle."""

from typing import Any

from modelship.deploy.models import (
    DeploymentManifest,
    DeploymentRecord,
    DeploymentStatus,
    ExportRecord,
    ExportValidationResult,
    PersistenceMode,
    PredictionRecord,
    ServingPackageConfig,
)
from modelship.deploy.package import (
    create_deployment_package,
    deployment_packages_root,
    verify_deployment_package,
)

_LAZY_HEAVY_EXPORTS = frozenset(
    {
        "ONNXExporter",
        "exports_root",
        "list_exports",
        "load_export_record",
        "verify_onnx_export",
    }
)


def __getattr__(name: str) -> Any:
    if name in _LAZY_HEAVY_EXPORTS:
        from modelship.deploy import exporter

        return getattr(exporter, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "DeploymentManifest",
    "DeploymentRecord",
    "DeploymentStatus",
    "ExportRecord",
    "ExportValidationResult",
    "ONNXExporter",
    "PersistenceMode",
    "PredictionRecord",
    "ServingPackageConfig",
    "create_deployment_package",
    "deployment_packages_root",
    "exports_root",
    "list_exports",
    "load_export_record",
    "verify_deployment_package",
    "verify_onnx_export",
]
