"""Reusable deterministic SHA-256 hashing utilities for files and directories."""

import hashlib
import re
from pathlib import Path

from modelship.exceptions import ArtifactIntegrityError

CHUNK_SIZE = 65_536
_SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def normalize_sha256(digest: str) -> str:
    """Validate and normalize a SHA-256 hex digest to lowercase."""
    cleaned = digest.strip()
    if not _SHA256_HEX_RE.match(cleaned):
        raise ArtifactIntegrityError(
            "Invalid SHA-256 digest format; expected 64 hexadecimal characters.",
            details={"digest": digest},
        )
    return cleaned.lower()


def hash_file(path: Path | str) -> str:
    """Compute the lowercase SHA-256 hex digest of a regular file."""
    file_path = Path(path)
    if not file_path.exists():
        raise ArtifactIntegrityError(
            f"File not found: {file_path}",
            details={"path": str(file_path)},
        )
    if not file_path.is_file():
        raise ArtifactIntegrityError(
            f"Path is not a regular file: {file_path}",
            details={"path": str(file_path)},
        )

    digest = hashlib.sha256()
    try:
        with file_path.open("rb") as handle:
            while chunk := handle.read(CHUNK_SIZE):
                digest.update(chunk)
    except OSError as exc:
        raise ArtifactIntegrityError(
            f"Failed to read file for hashing: {file_path}",
            details={"path": str(file_path), "error": str(exc)},
        ) from exc

    return digest.hexdigest()


def hash_directory(path: Path | str) -> str:
    """Compute a deterministic SHA-256 hex digest for all files in a directory.

    Determinism guarantees:
        - Relative paths are normalized to POSIX ``/`` separators.
        - Entries are sorted lexicographically by normalized relative path.
        - Each entry contributes ``<rel_posix_path>\\0<size_bytes>\\0<file_sha256>\\n``.
        - Timestamps, file permissions, and absolute paths are never included.
    """
    dir_path = Path(path)
    if not dir_path.exists():
        raise ArtifactIntegrityError(
            f"Directory not found: {dir_path}",
            details={"path": str(dir_path)},
        )
    if not dir_path.is_dir():
        raise ArtifactIntegrityError(
            f"Path is not a directory: {dir_path}",
            details={"path": str(dir_path)},
        )

    try:
        entries = [
            (entry.relative_to(dir_path).as_posix(), entry)
            for entry in dir_path.rglob("*")
            if entry.is_file()
        ]
    except OSError as exc:
        raise ArtifactIntegrityError(
            f"Failed to traverse directory: {dir_path}",
            details={"path": str(dir_path), "error": str(exc)},
        ) from exc

    entries.sort(key=lambda item: item[0])

    dir_digest = hashlib.sha256()
    for rel_posix, file_path in entries:
        file_hash = hash_file(file_path)
        try:
            file_size = file_path.stat().st_size
        except OSError as exc:
            raise ArtifactIntegrityError(
                f"Failed to stat file during directory hashing: {file_path}",
                details={"path": str(file_path), "error": str(exc)},
            ) from exc

        record = f"{rel_posix}\0{file_size}\0{file_hash}\n".encode()
        dir_digest.update(record)

    return dir_digest.hexdigest()


def verify_file_hash(path: Path | str, expected_sha256: str) -> str:
    """Verify that ``path`` exists and matches ``expected_sha256``.

    Returns:
        The verified lowercase SHA-256 hex digest.

    Raises:
        ArtifactIntegrityError: If the file is missing or its digest does not match.
    """
    expected = normalize_sha256(expected_sha256)
    actual = hash_file(path)
    if actual != expected:
        raise ArtifactIntegrityError(
            f"SHA-256 mismatch for {path}.",
            details={"path": str(path), "expected": expected, "actual": actual},
        )
    return actual
