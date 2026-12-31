"""Tests for environment-based configuration loading and validation."""

from pathlib import Path

import pytest

from modelship.config import ModelShipConfig, load_config
from modelship.exceptions import ConfigError


def test_load_config_defaults(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    for key in (
        "MODELSHIP_ENV",
        "MODELSHIP_LOG_LEVEL",
        "MODELSHIP_LOG_FORMAT",
        "MODELSHIP_WORK_DIR",
        "MODELSHIP_DATA_DIR",
        "MODELSHIP_ARTIFACTS_DIR",
    ):
        monkeypatch.delenv(key, raising=False)

    cfg = load_config()
    assert isinstance(cfg, ModelShipConfig)
    assert cfg.env == "development"
    assert cfg.log_level == "INFO"
    assert cfg.log_format == "console"
    assert cfg.work_dir == Path(".modelship")
    assert cfg.data_dir == Path(".modelship") / "data"
    assert cfg.artifacts_dir == Path(".modelship") / "artifacts"


def test_load_config_from_env_vars(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MODELSHIP_ENV", "PRODUCTION")
    monkeypatch.setenv("MODELSHIP_LOG_LEVEL", "debug")
    monkeypatch.setenv("MODELSHIP_LOG_FORMAT", "JSON")
    monkeypatch.setenv("MODELSHIP_WORK_DIR", str(tmp_path / "work"))
    monkeypatch.setenv("MODELSHIP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("MODELSHIP_ARTIFACTS_DIR", str(tmp_path / "artifacts"))

    cfg = load_config()
    assert cfg.env == "production"
    assert cfg.log_level == "DEBUG"
    assert cfg.log_format == "json"
    assert cfg.work_dir == tmp_path / "work"


def test_load_config_from_explicit_env_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for key in ("MODELSHIP_ENV", "MODELSHIP_LOG_LEVEL", "MODELSHIP_LOG_FORMAT"):
        monkeypatch.delenv(key, raising=False)

    env_file = tmp_path / "custom.env"
    env_file.write_text(
        "MODELSHIP_ENV=staging\nMODELSHIP_LOG_LEVEL=WARNING\nMODELSHIP_LOG_FORMAT=json\n",
        encoding="utf-8",
    )

    cfg = load_config(env_file=env_file)
    assert cfg.env == "staging"
    assert cfg.log_level == "WARNING"
    assert cfg.log_format == "json"


def test_load_config_missing_explicit_env_file_raises(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist.env"
    with pytest.raises(ConfigError, match="Configuration file not found"):
        load_config(env_file=missing)


def test_load_config_invalid_env_raises(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MODELSHIP_ENV", "invalid-env")

    with pytest.raises(ConfigError, match="Invalid ModelShip configuration"):
        load_config()


def test_load_config_empty_directory_raises(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MODELSHIP_WORK_DIR", "   ")

    with pytest.raises(ConfigError, match="Invalid ModelShip configuration"):
        load_config()
