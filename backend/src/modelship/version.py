"""Package version management for ModelShip."""

from importlib.metadata import PackageNotFoundError, version

FALLBACK_VERSION = "0.1.0"


def get_version() -> str:
    """Return the installed ModelShip version, or fallback when uninstalled."""
    try:
        return version("modelship")
    except PackageNotFoundError:
        return FALLBACK_VERSION


__version__: str = get_version()
