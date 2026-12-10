"""Pytest hooks ensuring required PostgreSQL tests cannot silently skip in CI."""

from __future__ import annotations

import os

import pytest

_PG_SKIPPED_ITEMS: list[str] = []


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    """Record any skipped PostgreSQL-marked test when MODELSHIP_REQUIRE_POSTGRES=1."""
    if (
        report.when in ("setup", "call")
        and report.skipped
        and "postgres" in report.keywords
        and os.environ.get("MODELSHIP_REQUIRE_POSTGRES", "").strip().lower() in ("1", "true", "yes")
    ):
        _PG_SKIPPED_ITEMS.append(report.nodeid)


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """Fail the session if required PostgreSQL tests were skipped."""
    if _PG_SKIPPED_ITEMS and exitstatus == 0:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
