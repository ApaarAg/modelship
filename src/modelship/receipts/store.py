"""Atomic file persistence, path guards, and cross-platform file locking.

Limitations:
    File locking relies on OS-level advisory/byte-range locks (``msvcrt.locking``
    on Windows, ``fcntl.flock`` on POSIX) and coordinates processes on a single
    local host only. It does not provide distributed locking across multiple hosts
    or network filesystems.
"""

import os
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from modelship.config import load_config
from modelship.exceptions import ReleaseError


def releases_root(output_dir: Path | str | None = None) -> Path:
    """Resolve the release storage root directory."""
    if output_dir is not None:
        return Path(output_dir)
    return load_config().artifacts_dir / "releases"


def safe_resolve_under(base_dir: Path | str, relative_or_child: str) -> Path:
    """Resolve ``relative_or_child`` inside ``base_dir``, blocking traversal and escaping links."""
    root = Path(base_dir).resolve()
    raw = relative_or_child.strip().replace("\\", "/")
    if not raw or raw.startswith("/") or (len(raw) >= 2 and raw[1] == ":"):
        raise ReleaseError(
            f"Unsafe or absolute path rejected: {relative_or_child!r}",
            details={"path": relative_or_child},
        )

    candidate = root / raw
    resolved = candidate.resolve()
    if not resolved.is_relative_to(root):
        raise ReleaseError(
            f"Path escapes base directory: {relative_or_child!r}",
            details={"path": relative_or_child, "base_dir": str(root)},
        )
    return resolved


def atomic_write_bytes(target_path: Path | str, data: bytes) -> Path:
    """Atomically write ``data`` to ``target_path`` via temp file + ``os.replace``."""
    dest = Path(target_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{dest.name}.",
        suffix=".tmp",
        dir=str(dest.parent),
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, dest)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return dest


def atomic_write_text(target_path: Path | str, text: str) -> Path:
    """Atomically write UTF-8 ``text`` to ``target_path``."""
    return atomic_write_bytes(target_path, text.encode("utf-8"))


@contextmanager
def exclusive_file_lock(
    lock_path: Path | str,
    *,
    timeout_seconds: float = 10.0,
    poll_interval: float = 0.05,
) -> Iterator[None]:
    """Acquire an exclusive OS file lock on ``lock_path`` with bounded retry."""
    path = Path(lock_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a+b")
    # Ensure at least 1 byte exists for msvcrt.locking on Windows
    if path.stat().st_size == 0:
        handle.write(b"\0")
        handle.flush()

    deadline = time.monotonic() + timeout_seconds
    acquired = False
    try:
        while True:
            try:
                if sys.platform == "win32":
                    import msvcrt

                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except OSError as exc:
                if time.monotonic() >= deadline:
                    raise ReleaseError(
                        f"Timed out waiting for release state lock: {path}",
                        details={"lock_path": str(path), "timeout_seconds": timeout_seconds},
                    ) from exc
                time.sleep(poll_interval)
        yield
    finally:
        if acquired:
            try:
                if sys.platform == "win32":
                    import msvcrt

                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        handle.close()
