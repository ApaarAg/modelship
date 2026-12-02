"""Candidate manifest serialization, loading, and artifact integrity verification."""

from pathlib import Path

from modelship.contracts.models import ArtifactMetadata, CandidateManifest
from modelship.exceptions import ArtifactIntegrityError
from modelship.hashing import verify_file_hash


def save_manifest(manifest: CandidateManifest, path: Path | str) -> Path:
    """Serialize ``manifest`` as canonical JSON and write it to ``path``."""
    manifest_path = Path(path)
    payload = manifest.to_canonical_bytes()
    try:
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_bytes(payload)
    except OSError as exc:
        raise ArtifactIntegrityError(
            f"Failed to write candidate manifest: {manifest_path}",
            details={"path": str(manifest_path), "error": str(exc)},
        ) from exc
    return manifest_path


def load_manifest(path: Path | str) -> CandidateManifest:
    """Load and schema-validate a ``CandidateManifest`` from a JSON file."""
    manifest_path = Path(path)
    if not manifest_path.exists():
        raise ArtifactIntegrityError(
            f"Manifest file not found: {manifest_path}",
            details={"path": str(manifest_path)},
        )
    if not manifest_path.is_file():
        raise ArtifactIntegrityError(
            f"Manifest path is not a regular file: {manifest_path}",
            details={"path": str(manifest_path)},
        )

    try:
        raw = manifest_path.read_bytes()
    except OSError as exc:
        raise ArtifactIntegrityError(
            f"Failed to read manifest file: {manifest_path}",
            details={"path": str(manifest_path), "error": str(exc)},
        ) from exc

    return CandidateManifest.from_json(raw)


def verify_artifact(artifact: ArtifactMetadata, base_dir: Path | str) -> str:
    """Verify an artifact's existence, byte size, and SHA-256 digest against ``base_dir``."""
    root = Path(base_dir).resolve()
    target = (root / artifact.relative_path).resolve()

    if not target.is_relative_to(root):
        raise ArtifactIntegrityError(
            f"Artifact path escapes base directory: {artifact.relative_path}",
            details={"relative_path": artifact.relative_path, "base_dir": str(root)},
        )

    verified_hash = verify_file_hash(target, artifact.sha256)

    try:
        actual_size = target.stat().st_size
    except OSError as exc:
        raise ArtifactIntegrityError(
            f"Failed to stat artifact file: {target}",
            details={"path": str(target), "error": str(exc)},
        ) from exc

    if actual_size != artifact.size_bytes:
        raise ArtifactIntegrityError(
            f"Artifact size mismatch for {artifact.relative_path}.",
            details={
                "path": str(target),
                "expected_size": artifact.size_bytes,
                "actual_size": actual_size,
            },
        )

    return verified_hash


def validate_manifest_integrity(
    manifest_path: Path | str,
    *,
    base_dir: Path | str | None = None,
) -> CandidateManifest:
    """Load a candidate manifest and verify its checkpoint and extra artifacts on disk."""
    resolved_manifest_path = Path(manifest_path)
    manifest = load_manifest(resolved_manifest_path)
    root = Path(base_dir) if base_dir is not None else resolved_manifest_path.parent

    verify_artifact(manifest.checkpoint, root)
    for extra in manifest.extra_artifacts:
        verify_artifact(extra, root)

    return manifest
