"""Health-check logic for ``mship doctor``."""

import sys
from dataclasses import dataclass
from pathlib import Path

from modelship.config import ModelShipConfig, load_config
from modelship.exceptions import ConfigError


@dataclass(frozen=True, slots=True)
class DoctorCheckResult:
    """Result of a single environment health check."""

    name: str
    passed: bool
    detail: str


def check_python_version(min_version: tuple[int, int] = (3, 12)) -> DoctorCheckResult:
    """Verify that the active Python interpreter meets the minimum version."""
    current = (sys.version_info.major, sys.version_info.minor)
    version_str = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    required_str = f"{min_version[0]}.{min_version[1]}"
    passed = current >= min_version
    detail = (
        f"Python {version_str} (>= {required_str})"
        if passed
        else f"Python {version_str} is below required >= {required_str}"
    )
    return DoctorCheckResult(name="python_version", passed=passed, detail=detail)


def check_configuration(
    env_file: Path | None = None,
) -> tuple[DoctorCheckResult, ModelShipConfig | None]:
    """Verify that ModelShip configuration loads and validates."""
    try:
        config = load_config(env_file=env_file)
    except ConfigError as exc:
        return DoctorCheckResult(name="configuration", passed=False, detail=str(exc)), None

    detail = f"env={config.env}, log_level={config.log_level}, log_format={config.log_format}"
    return (
        DoctorCheckResult(
            name="configuration",
            passed=True,
            detail=detail,
        ),
        config,
    )


def check_required_directories(
    config: ModelShipConfig,
    *,
    create_missing: bool = False,
) -> list[DoctorCheckResult]:
    """Verify that required ModelShip workspace directories exist and are directories."""
    results: list[DoctorCheckResult] = []
    labels = ("work_dir", "data_dir", "artifacts_dir")

    for label, directory in zip(labels, config.required_directories, strict=True):
        if create_missing and not directory.exists():
            try:
                directory.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                results.append(
                    DoctorCheckResult(
                        name=f"dir:{label}",
                        passed=False,
                        detail=f"Failed to create {directory}: {exc}",
                    )
                )
                continue

        if not directory.exists():
            results.append(
                DoctorCheckResult(
                    name=f"dir:{label}",
                    passed=False,
                    detail=f"Missing directory: {directory}",
                )
            )
        elif not directory.is_dir():
            results.append(
                DoctorCheckResult(
                    name=f"dir:{label}",
                    passed=False,
                    detail=f"Path exists but is not a directory: {directory}",
                )
            )
        else:
            results.append(
                DoctorCheckResult(
                    name=f"dir:{label}",
                    passed=True,
                    detail=f"OK ({directory})",
                )
            )

    return results


def run_doctor(
    *,
    env_file: Path | None = None,
    create_missing: bool = False,
) -> list[DoctorCheckResult]:
    """Execute all ``mship doctor`` health checks and return their results."""
    results: list[DoctorCheckResult] = [check_python_version()]
    config_result, config = check_configuration(env_file=env_file)
    results.append(config_result)

    if config is not None:
        results.extend(check_required_directories(config, create_missing=create_missing))
    else:
        results.append(
            DoctorCheckResult(
                name="directories",
                passed=False,
                detail="Skipped because configuration failed to load.",
            )
        )

    return results
