"""Tests for the ``mship`` CLI commands."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from modelship.cli.app import app
from modelship.cli.doctor import check_python_version
from modelship.hashing import hash_directory, hash_file
from modelship.version import __version__
from tests.test_manifest import _build_valid_candidate

runner = CliRunner()


def test_cli_help() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "ModelShip" in result.stdout
    assert "version" in result.stdout
    assert "doctor" in result.stdout


def test_cli_version() -> None:
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0
    assert result.stdout.strip() == f"modelship {__version__}"


def test_doctor_fails_when_directories_missing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MODELSHIP_WORK_DIR", str(tmp_path / "work"))
    monkeypatch.setenv("MODELSHIP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("MODELSHIP_ARTIFACTS_DIR", str(tmp_path / "artifacts"))

    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 1
    assert "[PASS] python_version:" in result.stdout
    assert "[PASS] configuration:" in result.stdout
    assert "[FAIL] dir:work_dir:" in result.stdout


def test_doctor_passes_with_create_dirs(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    work_dir = tmp_path / "work"
    data_dir = tmp_path / "data"
    artifacts_dir = tmp_path / "artifacts"
    monkeypatch.setenv("MODELSHIP_WORK_DIR", str(work_dir))
    monkeypatch.setenv("MODELSHIP_DATA_DIR", str(data_dir))
    monkeypatch.setenv("MODELSHIP_ARTIFACTS_DIR", str(artifacts_dir))

    result = runner.invoke(app, ["doctor", "--create-dirs"])
    assert result.exit_code == 0
    assert "[PASS] python_version:" in result.stdout
    assert "[PASS] configuration:" in result.stdout
    assert "[PASS] dir:work_dir:" in result.stdout
    assert "[PASS] dir:data_dir:" in result.stdout
    assert "[PASS] dir:artifacts_dir:" in result.stdout
    assert work_dir.is_dir()
    assert data_dir.is_dir()
    assert artifacts_dir.is_dir()


def test_doctor_fails_on_missing_env_file(tmp_path: Path) -> None:
    missing_env = tmp_path / "missing.env"
    result = runner.invoke(app, ["doctor", "--env-file", str(missing_env)])
    assert result.exit_code == 1
    assert "[FAIL] configuration:" in result.stdout
    assert "[FAIL] directories:" in result.stdout


def test_check_python_version_rejects_older_minimum() -> None:
    check = check_python_version(min_version=(99, 0))
    assert check.passed is False
    assert "below required >= 99.0" in check.detail


def test_cli_hash_file_and_directory_on_windows_paths(tmp_path: Path) -> None:
    spaced_dir = tmp_path / "model artifacts" / "sub dir"
    spaced_dir.mkdir(parents=True)
    target_file = spaced_dir / "weights.bin"
    target_file.write_bytes(b"cli-hash-payload")

    file_result = runner.invoke(app, ["hash", "file", str(target_file)])
    assert file_result.exit_code == 0
    assert file_result.stdout.strip() == hash_file(target_file)

    dir_result = runner.invoke(app, ["hash", "directory", str(tmp_path / "model artifacts")])
    assert dir_result.exit_code == 0
    assert dir_result.stdout.strip() == hash_directory(tmp_path / "model artifacts")

    missing_result = runner.invoke(app, ["hash", "file", str(tmp_path / "nope.bin")])
    assert missing_result.exit_code == 1


def test_cli_candidate_validate(tmp_path: Path) -> None:
    candidate_dir = tmp_path / "cand 001"
    _, manifest_path = _build_valid_candidate(candidate_dir)

    ok_result = runner.invoke(app, ["candidate", "validate", str(manifest_path)])
    assert ok_result.exit_code == 0
    assert "Valid candidate 'cand-pets-001'" in ok_result.stdout

    # Tamper with checkpoint and verify CLI exits non-zero
    (candidate_dir / "artifacts" / "model.bin").write_bytes(b"tampered")
    bad_result = runner.invoke(app, ["candidate", "validate", str(manifest_path)])
    assert bad_result.exit_code == 1
