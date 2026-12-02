"""Tests for deterministic SHA-256 file and directory hashing."""

from pathlib import Path

import pytest

from modelship.exceptions import ArtifactIntegrityError
from modelship.hashing import hash_directory, hash_file, verify_file_hash


def test_same_file_produces_same_hash(tmp_path: Path) -> None:
    file_a = tmp_path / "a.bin"
    file_b = tmp_path / "b.bin"
    payload = b"modelship-deterministic-payload\n" * 100
    file_a.write_bytes(payload)
    file_b.write_bytes(payload)

    assert hash_file(file_a) == hash_file(file_a)
    assert hash_file(file_a) == hash_file(file_b)


def test_modified_file_produces_different_hash(tmp_path: Path) -> None:
    target = tmp_path / "weights.bin"
    target.write_bytes(b"initial-weights")
    first_hash = hash_file(target)

    target.write_bytes(b"modified-weights")
    second_hash = hash_file(target)

    assert first_hash != second_hash


def test_missing_file_raises_artifact_integrity_error(tmp_path: Path) -> None:
    missing = tmp_path / "missing.bin"
    with pytest.raises(ArtifactIntegrityError, match="File not found"):
        hash_file(missing)


def test_hash_file_rejects_directory(tmp_path: Path) -> None:
    with pytest.raises(ArtifactIntegrityError, match="not a regular file"):
        hash_file(tmp_path)


def test_directory_hash_is_deterministic_and_order_independent(tmp_path: Path) -> None:
    dir_one = tmp_path / "dir_one"
    dir_two = tmp_path / "dir_two"

    (dir_one / "nested").mkdir(parents=True)
    (dir_one / "a.txt").write_text("alpha", encoding="utf-8")
    (dir_one / "nested" / "z.txt").write_text("zeta", encoding="utf-8")
    (dir_one / "b.txt").write_text("beta", encoding="utf-8")

    # Create in reverse order in a separate directory
    (dir_two / "nested").mkdir(parents=True)
    (dir_two / "b.txt").write_text("beta", encoding="utf-8")
    (dir_two / "nested" / "z.txt").write_text("zeta", encoding="utf-8")
    (dir_two / "a.txt").write_text("alpha", encoding="utf-8")

    hash_one = hash_directory(dir_one)
    hash_two = hash_directory(dir_two)

    assert hash_one == hash_directory(dir_one)
    assert hash_one == hash_two


def test_directory_hash_changes_when_relative_path_changes(tmp_path: Path) -> None:
    dir_one = tmp_path / "one"
    dir_two = tmp_path / "two"
    dir_one.mkdir()
    dir_two.mkdir()

    (dir_one / "a.txt").write_text("same", encoding="utf-8")
    (dir_two / "b.txt").write_text("same", encoding="utf-8")

    assert hash_directory(dir_one) != hash_directory(dir_two)


def test_missing_directory_raises(tmp_path: Path) -> None:
    with pytest.raises(ArtifactIntegrityError, match="Directory not found"):
        hash_directory(tmp_path / "nonexistent")


def test_verify_file_hash_detects_mismatch(tmp_path: Path) -> None:
    target = tmp_path / "artifact.bin"
    target.write_bytes(b"hello")
    actual = hash_file(target)

    assert verify_file_hash(target, actual.upper()) == actual

    wrong = "0" * 64
    with pytest.raises(ArtifactIntegrityError, match="SHA-256 mismatch"):
        verify_file_hash(target, wrong)
