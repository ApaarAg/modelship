"""Dataset download, cache verification, and safe archive extraction."""

import tarfile
import time
import urllib.error
import urllib.request
from pathlib import Path, PurePosixPath
from typing import Any

from rich.progress import (
    BarColumn,
    DownloadColumn,
    Progress,
    TextColumn,
    TimeRemainingColumn,
    TransferSpeedColumn,
)

from modelship.data.sources import PETS_ARCHIVES, ArchiveSource
from modelship.exceptions import ArtifactIntegrityError, DataPipelineError
from modelship.hashing import hash_file, verify_file_hash
from modelship.logging import get_logger

logger = get_logger("data.download")

DOWNLOAD_CHUNK_SIZE = 65_536


def _validate_archive_file(archive_path: Path, source: ArchiveSource) -> str:
    """Verify size, optional SHA-256, and gzip/tar readability of an archive."""
    if not archive_path.is_file():
        raise ArtifactIntegrityError(
            f"Archive file not found: {archive_path}",
            details={"path": str(archive_path)},
        )

    actual_size = archive_path.stat().st_size
    if actual_size == 0:
        raise ArtifactIntegrityError(
            f"Archive file is empty (corrupted): {archive_path}",
            details={"path": str(archive_path)},
        )

    if source.expected_bytes is not None and actual_size != source.expected_bytes:
        raise ArtifactIntegrityError(
            f"Archive size mismatch for {archive_path.name}: "
            f"expected {source.expected_bytes} bytes, got {actual_size}.",
            details={
                "path": str(archive_path),
                "expected_bytes": source.expected_bytes,
                "actual_bytes": actual_size,
            },
        )

    if source.expected_sha256 is not None:
        return verify_file_hash(archive_path, source.expected_sha256)

    return hash_file(archive_path)


def download_archive(
    source: ArchiveSource,
    cache_dir: Path | str,
    *,
    force: bool = False,
    max_retries: int = 3,
    retry_delay: float = 1.0,
    timeout: float = 30.0,
    show_progress: bool = True,
) -> tuple[Path, str, bool]:
    """Download an archive with retries, progress, and checksum/size verification.

    Returns:
        Tuple of ``(archive_path, verified_sha256, was_cached)``.

    Raises:
        ArtifactIntegrityError: If a cached archive is corrupted (unless ``force=True``)
            or if the downloaded file fails size/checksum verification.
        DataPipelineError: If downloading fails after all retries.
    """
    if max_retries < 1:
        raise ValueError("max_retries must be >= 1")

    cache_path = Path(cache_dir)
    cache_path.mkdir(parents=True, exist_ok=True)
    dest_path = cache_path / source.filename

    if dest_path.exists() and not force:
        try:
            cached_sha256 = _validate_archive_file(dest_path, source)
        except ArtifactIntegrityError as exc:
            raise ArtifactIntegrityError(
                f"Cached archive '{dest_path}' is corrupted or incomplete ({exc.message}). "
                "Delete it or re-run with force=True (--force) to re-download.",
                details=exc.details,
            ) from exc

        logger.info(
            "Using verified cached archive",
            extra={"archive": source.filename, "sha256": cached_sha256},
        )
        return dest_path, cached_sha256, True

    part_path = cache_path / f"{source.filename}.part"
    last_error: Exception | None = None

    for attempt in range(1, max_retries + 1):
        try:
            _stream_to_file(
                url=source.url,
                dest_part=part_path,
                expected_bytes=source.expected_bytes,
                label=source.filename,
                timeout=timeout,
                show_progress=show_progress,
            )
            verified_sha256 = _validate_archive_file(part_path, source)
            part_path.replace(dest_path)
            logger.info(
                "Downloaded and verified archive",
                extra={"archive": source.filename, "sha256": verified_sha256},
            )
            return dest_path, verified_sha256, False
        except ArtifactIntegrityError:
            part_path.unlink(missing_ok=True)
            raise
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError) as exc:
            last_error = exc
            part_path.unlink(missing_ok=True)
            if attempt < max_retries:
                sleep_seconds = retry_delay * (2 ** (attempt - 1))
                logger.warning(
                    "Download attempt failed; retrying",
                    extra={
                        "archive": source.filename,
                        "attempt": attempt,
                        "max_retries": max_retries,
                        "retry_in_s": sleep_seconds,
                        "error": str(exc),
                    },
                )
                time.sleep(sleep_seconds)

    raise DataPipelineError(
        f"Failed to download '{source.filename}' after {max_retries} attempts: {last_error}",
        details={"url": source.url, "attempts": max_retries},
    )


def _stream_to_file(
    *,
    url: str,
    dest_part: Path,
    expected_bytes: int | None,
    label: str,
    timeout: float,
    show_progress: bool,
) -> None:
    """Stream an HTTP/file URL to ``dest_part`` with optional rich progress bar."""
    request = urllib.request.Request(url, headers={"User-Agent": "ModelShip/0.1"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        content_length = response.headers.get("Content-Length")
        total = (
            int(content_length) if content_length and content_length.isdigit() else expected_bytes
        )

        with dest_part.open("wb") as handle:
            if show_progress:
                with Progress(
                    TextColumn("[bold blue]{task.description}"),
                    BarColumn(),
                    DownloadColumn(),
                    TransferSpeedColumn(),
                    TimeRemainingColumn(),
                    transient=True,
                ) as progress:
                    task_id = progress.add_task(f"Downloading {label}", total=total)
                    while chunk := response.read(DOWNLOAD_CHUNK_SIZE):
                        handle.write(chunk)
                        progress.update(task_id, advance=len(chunk))
            else:
                while chunk := response.read(DOWNLOAD_CHUNK_SIZE):
                    handle.write(chunk)


def safe_extract_tar_gz(archive_path: Path | str, dest_dir: Path | str) -> list[Path]:
    """Safely extract a ``.tar.gz`` archive, rejecting unsafe paths and link members.

    Returns:
        List of extracted regular file paths.
    """
    src = Path(archive_path)
    target_root = Path(dest_dir)
    if not src.is_file():
        raise ArtifactIntegrityError(
            f"Archive not found for extraction: {src}",
            details={"path": str(src)},
        )

    target_root.mkdir(parents=True, exist_ok=True)
    resolved_root = target_root.resolve()
    extracted_files: list[Path] = []

    try:
        with tarfile.open(src, "r:gz") as tar:
            members = tar.getmembers()
            for member in members:
                _validate_tar_member(member, resolved_root)

            for member in members:
                if member.isdir():
                    (resolved_root / member.name).mkdir(parents=True, exist_ok=True)
                    continue

                out_path = resolved_root / member.name
                out_path.parent.mkdir(parents=True, exist_ok=True)
                source_file = tar.extractfile(member)
                if source_file is None:
                    raise DataPipelineError(
                        f"Unable to read archive member: {member.name}",
                        details={"archive": str(src), "member": member.name},
                    )
                with source_file, out_path.open("wb") as dst:
                    while chunk := source_file.read(DOWNLOAD_CHUNK_SIZE):
                        dst.write(chunk)
                extracted_files.append(out_path)
    except (tarfile.TarError, EOFError, OSError) as exc:
        raise DataPipelineError(
            f"Failed to safely extract archive '{src}': {exc}",
            details={"archive": str(src)},
        ) from exc

    return extracted_files


def _validate_tar_member(member: tarfile.TarInfo, resolved_root: Path) -> None:
    """Validate a single tar member against traversal, absolute paths, and links."""
    name = member.name.replace("\\", "/")
    if not name or name.startswith("/") or (len(name) >= 2 and name[1] == ":"):
        raise DataPipelineError(
            f"Unsafe absolute path in archive: {member.name!r}",
            details={"member": member.name},
        )

    posix_parts = PurePosixPath(name).parts
    if ".." in posix_parts:
        raise DataPipelineError(
            f"Unsafe path traversal in archive: {member.name!r}",
            details={"member": member.name},
        )

    if member.issym() or member.islnk():
        raise DataPipelineError(
            f"Unsafe link member in archive: {member.name!r}",
            details={"member": member.name},
        )

    if not (member.isdir() or member.isreg()):
        raise DataPipelineError(
            f"Unsupported special file member in archive: {member.name!r}",
            details={"member": member.name},
        )

    resolved_target = (resolved_root / name).resolve()
    if not resolved_target.is_relative_to(resolved_root):
        raise DataPipelineError(
            f"Archive member escapes extraction directory: {member.name!r}",
            details={"member": member.name},
        )


def pull_pets_dataset(
    data_dir: Path | str,
    *,
    sources: tuple[ArchiveSource, ...] = PETS_ARCHIVES,
    force: bool = False,
    extract: bool = True,
    show_progress: bool = True,
    max_retries: int = 3,
) -> dict[str, Any]:
    """Download, verify, and optionally extract the Oxford-IIIT Pets archives."""
    pets_root = Path(data_dir) / "pets"
    raw_dir = pets_root / "raw"
    extracted_dir = pets_root / "extracted"

    archive_records: list[dict[str, Any]] = []
    for source in sources:
        archive_path, sha256, was_cached = download_archive(
            source,
            raw_dir,
            force=force,
            max_retries=max_retries,
            show_progress=show_progress,
        )
        extracted_count = 0
        if extract:
            extracted_files = safe_extract_tar_gz(archive_path, extracted_dir)
            extracted_count = len(extracted_files)

        archive_records.append(
            {
                "name": source.name,
                "filename": source.filename,
                "path": str(archive_path),
                "sha256": sha256,
                "size_bytes": archive_path.stat().st_size,
                "cached": was_cached,
                "extracted_files": extracted_count,
            }
        )

    return {
        "dataset": "oxford-iiit-pets",
        "pets_root": str(pets_root),
        "raw_dir": str(raw_dir),
        "extracted_dir": str(extracted_dir),
        "archives": archive_records,
    }
