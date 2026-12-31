"""PostgreSQL-independent unit tests for test DB URL safety, Alembic pathing, and CI mode."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from _pytest.outcomes import Failed, Skipped
from tests.control_plane.test_postgres_integration import (
    _alembic_cfg,
    resolve_pg_test_url,
    validate_test_postgres_url,
)


@pytest.mark.parametrize(
    "conflicting_var",
    [
        "MODELSHIP_CP_DATABASE_URL",
        "MODELSHIP_SERVE_DATABASE_URL",
        "DATABASE_URL",
    ],
)
def test_rejects_url_matching_any_application_db_even_with_different_credentials(
    monkeypatch: pytest.MonkeyPatch,
    conflicting_var: str,
) -> None:
    for var in (
        "MODELSHIP_CP_DATABASE_URL",
        "MODELSHIP_SERVE_DATABASE_URL",
        "DATABASE_URL",
    ):
        monkeypatch.delenv(var, raising=False)

    monkeypatch.setenv(
        conflicting_var,
        "postgresql+psycopg://app_user:app_pw@db.internal:5432/modelship_test",
    )
    candidate = "postgresql+psycopg://other_user:other_pw@DB.INTERNAL/modelship_test"
    with patch("tests.control_plane.test_postgres_integration.create_db_engine") as mock_engine:
        with pytest.raises(ValueError, match=conflicting_var):
            validate_test_postgres_url(candidate)
        mock_engine.assert_not_called()


@pytest.mark.parametrize(
    "bad_url",
    [
        "sqlite:///local.db",
        "sqlite+pysqlite:///:memory:",
        "mysql+pymysql://user:pw@localhost:3306/modelship_test",
        "not-a-valid-url://",
        "postgresql+psycopg://user:pw@/modelship_test",
        "postgresql+psycopg://user:pw@localhost:5432/",
        "postgresql+psycopg://user:pw@localhost:5432/modelship_deploy",
        "postgresql+psycopg://user:pw@localhost:5432/postgres",
        "postgresql+psycopg://user:pw@localhost:5432/production",
    ],
)
def test_rejects_sqlite_malformed_ambiguous_or_non_test_db_names_before_connecting(
    monkeypatch: pytest.MonkeyPatch,
    bad_url: str,
) -> None:
    for var in (
        "MODELSHIP_CP_DATABASE_URL",
        "MODELSHIP_SERVE_DATABASE_URL",
        "DATABASE_URL",
    ):
        monkeypatch.delenv(var, raising=False)

    with patch("tests.control_plane.test_postgres_integration.create_db_engine") as mock_engine:
        with pytest.raises(ValueError):
            validate_test_postgres_url(bad_url)
        mock_engine.assert_not_called()


@pytest.mark.parametrize(
    "good_url",
    [
        "postgresql+psycopg://modelship:ci@localhost:5432/modelship_ci",
        "postgresql+psycopg://modelship:pw@localhost:5432/modelship_test",
        "postgresql+psycopg://modelship:pw@localhost:5432/control_plane-ci",
        "postgresql+psycopg://modelship:pw@localhost:5432/test_modelship",
    ],
)
def test_accepts_dedicated_test_postgres_urls(
    monkeypatch: pytest.MonkeyPatch,
    good_url: str,
) -> None:
    monkeypatch.setenv(
        "MODELSHIP_CP_DATABASE_URL",
        "postgresql+psycopg://modelship:pw@localhost:5432/modelship_deploy",
    )
    assert validate_test_postgres_url(good_url) == good_url


def test_resolve_pg_test_url_local_skip_vs_required_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("MODELSHIP_TEST_POSTGRES_URL", raising=False)
    monkeypatch.delenv("MODELSHIP_REQUIRE_POSTGRES", raising=False)
    with pytest.raises(Skipped):
        resolve_pg_test_url()

    monkeypatch.setenv("MODELSHIP_REQUIRE_POSTGRES", "1")
    with pytest.raises(Failed, match="MODELSHIP_REQUIRE_POSTGRES"):
        resolve_pg_test_url()


def test_alembic_cfg_resolves_from_other_working_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    cfg = _alembic_cfg("postgresql+psycopg://modelship:pw@localhost:5432/modelship_test")
    assert cfg.config_file_name is not None
    assert Path(cfg.config_file_name).is_file()
    assert Path(cfg.config_file_name).name == "alembic.ini"
