"""Tests for dataset download, cache verification, and safe archive extraction."""

import io
import tarfile
from pathlib import Path

import pytest

from modelship.data.download import download_archive, pull_pets_dataset, safe_extract_tar_gz
from modelship.data.sources import ArchiveSource
from modelship.exceptions import ArtifactIntegrityError, DataPipelineError
from modelship.hashing import hash_file


def _make_tar_gz(archive_path: Path, files: dict[str, bytes]) -> str:
    with tarfile.open(archive_path, "w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return hash_file(archive_path)


def test_download_verifies_checksum_and_reuses_valid_cache(tmp_path: Path) -> None:
    remote_dir = tmp_path / "remote"
    remote_dir.mkdir()
    archive_src = remote_dir / "sample.tar.gz"
    sha256 = _make_tar_gz(archive_src, {"images/cat_1.jpg": b"fake-jpeg-bytes"})

    source = ArchiveSource(
        name="sample",
        url=archive_src.as_uri(),
        filename="sample.tar.gz",
        expected_bytes=archive_src.stat().st_size,
        expected_sha256=sha256,
    )

    cache_dir = tmp_path / "cache"
    path1, digest1, cached1 = download_archive(source, cache_dir, show_progress=False)
    assert path1.is_file()
    assert digest1 == sha256
    assert cached1 is False

    # Remove remote source to prove second call uses cache without downloading
    archive_src.unlink()
    path2, digest2, cached2 = download_archive(source, cache_dir, show_progress=False)
    assert path2 == path1
    assert digest2 == sha256
    assert cached2 is True


def test_download_rejects_checksum_mismatch(tmp_path: Path) -> None:
    remote_dir = tmp_path / "remote"
    remote_dir.mkdir()
    archive_src = remote_dir / "bad.tar.gz"
    _make_tar_gz(archive_src, {"images/dog_1.jpg": b"bytes"})

    source = ArchiveSource(
        name="bad",
        url=archive_src.as_uri(),
        filename="bad.tar.gz",
        expected_bytes=archive_src.stat().st_size,
        expected_sha256="0" * 64,
    )

    cache_dir = tmp_path / "cache"
    with pytest.raises(ArtifactIntegrityError, match="SHA-256 mismatch"):
        download_archive(source, cache_dir, show_progress=False)
    assert not (cache_dir / "bad.tar.gz").exists()


def test_corrupted_cache_is_detected_and_not_silently_accepted(tmp_path: Path) -> None:
    remote_dir = tmp_path / "remote"
    remote_dir.mkdir()
    archive_src = remote_dir / "sample.tar.gz"
    sha256 = _make_tar_gz(archive_src, {"images/cat_1.jpg": b"valid-data"})

    source = ArchiveSource(
        name="sample",
        url=archive_src.as_uri(),
        filename="sample.tar.gz",
        expected_bytes=archive_src.stat().st_size,
        expected_sha256=sha256,
    )

    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    (cache_dir / "sample.tar.gz").write_bytes(b"corrupted")

    with pytest.raises(ArtifactIntegrityError, match="corrupted or incomplete"):
        download_archive(source, cache_dir, show_progress=False)

    # With force=True, valid remote overwrites corrupted cache
    path, digest, cached = download_archive(source, cache_dir, force=True, show_progress=False)
    assert digest == sha256
    assert cached is False
    assert path.is_file()


def test_safe_extract_tar_gz_blocks_traversal_and_symlinks(tmp_path: Path) -> None:
    traversal_tar = tmp_path / "traversal.tar.gz"
    _make_tar_gz(traversal_tar, {"../evil.txt": b"pwned"})

    with pytest.raises(DataPipelineError, match="Unsafe path traversal"):
        safe_extract_tar_gz(traversal_tar, tmp_path / "out1")

    symlink_tar = tmp_path / "symlink.tar.gz"
    with tarfile.open(symlink_tar, "w:gz") as tar:
        info = tarfile.TarInfo(name="images/link.txt")
        info.type = tarfile.SYMTYPE
        info.linkname = "/etc/passwd"
        tar.addfile(info)

    with pytest.raises(DataPipelineError, match="Unsafe link member"):
        safe_extract_tar_gz(symlink_tar, tmp_path / "out2")


def test_pull_pets_dataset_with_synthetic_archives(tmp_path: Path) -> None:
    remote_dir = tmp_path / "remote"
    remote_dir.mkdir()
    img_tar = remote_dir / "images.tar.gz"
    ann_tar = remote_dir / "annotations.tar.gz"

    img_sha = _make_tar_gz(img_tar, {"images/Abyssinian_1.jpg": b"imgdata"})
    ann_sha = _make_tar_gz(ann_tar, {"annotations/list.txt": b"Abyssinian_1 1 1 1\n"})

    sources = (
        ArchiveSource(
            name="images",
            url=img_tar.as_uri(),
            filename="images.tar.gz",
            expected_bytes=img_tar.stat().st_size,
            expected_sha256=img_sha,
        ),
        ArchiveSource(
            name="annotations",
            url=ann_tar.as_uri(),
            filename="annotations.tar.gz",
            expected_bytes=ann_tar.stat().st_size,
            expected_sha256=ann_sha,
        ),
    )

    summary = pull_pets_dataset(tmp_path / "data", sources=sources, show_progress=False)
    assert len(summary["archives"]) == 2
    assert (tmp_path / "data" / "pets" / "extracted" / "images" / "Abyssinian_1.jpg").is_file()
    assert (tmp_path / "data" / "pets" / "extracted" / "annotations" / "list.txt").is_file()
