"""Tests for custom exception hierarchy and structured logging."""

import io
import json

import pytest

from modelship.exceptions import (
    CLIError,
    ConfigError,
    EnvironmentCheckError,
    ModelShipError,
)
from modelship.logging import configure_logging, get_logger


def test_exception_inheritance() -> None:
    assert issubclass(ConfigError, ModelShipError)
    assert issubclass(EnvironmentCheckError, ModelShipError)
    assert issubclass(CLIError, ModelShipError)


def test_exception_formatting_with_and_without_details() -> None:
    plain = ConfigError("missing value")
    assert str(plain) == "missing value"
    assert plain.details == {}

    detailed = ConfigError("invalid value", details={"field": "env", "got": "bad"})
    text = str(detailed)
    assert "invalid value" in text
    assert "field='env'" in text
    assert "got='bad'" in text


def test_cli_error_exit_code() -> None:
    err = CLIError("command failed", exit_code=2)
    assert err.exit_code == 2
    assert str(err) == "command failed"


def test_structured_logging_json_and_console() -> None:
    stream = io.StringIO()
    configure_logging(level="INFO", log_format="json", stream=stream)
    logger = get_logger("tests")
    logger.info("hello world", extra={"step": "init"})

    record = json.loads(stream.getvalue().strip())
    assert record["level"] == "INFO"
    assert record["logger"] == "modelship.tests"
    assert record["message"] == "hello world"
    assert record["context"] == {"step": "init"}

    console_stream = io.StringIO()
    configure_logging(level="DEBUG", log_format="console", stream=console_stream)
    logger.debug("debug msg", extra={"attempt": 1})
    line = console_stream.getvalue().strip()
    assert "DEBUG" in line
    assert "debug msg" in line
    assert "attempt=1" in line


def test_configure_logging_rejects_invalid_inputs() -> None:
    with pytest.raises(ValueError, match="Unsupported log level"):
        configure_logging(level="NOPE")

    with pytest.raises(ValueError, match="Unsupported log format"):
        configure_logging(level="INFO", log_format="xml")
