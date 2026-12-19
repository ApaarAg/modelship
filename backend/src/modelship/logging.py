"""Structured logging setup for ModelShip."""

import json
import logging
import re
import sys
from datetime import UTC, datetime
from typing import Any, TextIO

from modelship.config import LogFormat, LogLevel

_SENSITIVE_KEY_TOKENS = (
    "password",
    "secret",
    "token",
    "private_key",
    "authorization",
    "api_key",
    "credential",
    "passphrase",
    "cookie",
    "session_key",
)
_URL_CREDENTIALS_RE = re.compile(r"(://[^:/\s@]+:)([^@/\s]+)(@)")

_STANDARD_RECORD_ATTRS = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "module",
        "msecs",
        "message",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "taskName",
        "thread",
        "threadName",
    }
)


def _redact_log_value(value: Any) -> Any:
    if isinstance(value, dict):
        clean: dict[str, Any] = {}
        for k, v in value.items():
            lk = str(k).lower()
            if any(tok in lk for tok in _SENSITIVE_KEY_TOKENS):
                clean[str(k)] = "[REDACTED]"
            else:
                clean[str(k)] = _redact_log_value(v)
        return clean
    if isinstance(value, (list, tuple)):
        return [_redact_log_value(item) for item in value]
    if isinstance(value, str):
        return _URL_CREDENTIALS_RE.sub(r"\1***\3", value)
    return value


def _extract_extra(record: logging.LogRecord) -> dict[str, Any]:
    """Return user-supplied extra fields attached to a log record with secrets redacted."""
    raw = {
        key: value
        for key, value in record.__dict__.items()
        if key not in _STANDARD_RECORD_ATTRS and not key.startswith("_")
    }
    return _redact_log_value(raw)


class StructuredJsonFormatter(logging.Formatter):
    """Format log records as single-line JSON objects."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        extra = _extract_extra(record)
        if extra:
            payload["context"] = extra
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


class StructuredConsoleFormatter(logging.Formatter):
    """Format log records for human-readable console output with key-value context."""

    def format(self, record: logging.LogRecord) -> str:
        timestamp = datetime.fromtimestamp(record.created, tz=UTC).strftime("%Y-%m-%d %H:%M:%S")
        base = f"{timestamp} | {record.levelname:<8} | {record.name} | {record.getMessage()}"
        extra = _extract_extra(record)
        if extra:
            context = " ".join(f"{key}={value!r}" for key, value in extra.items())
            base = f"{base} | {context}"
        if record.exc_info:
            base = f"{base}\n{self.formatException(record.exc_info)}"
        return base


def configure_logging(
    level: LogLevel | str = "INFO",
    log_format: LogFormat | str = "console",
    stream: TextIO | None = None,
) -> logging.Logger:
    """Configure and return the root ``modelship`` logger.

    Args:
        level: Logging threshold (e.g., ``DEBUG``, ``INFO``).
        log_format: Output format (``console`` or ``json``).
        stream: Optional output stream (defaults to ``sys.stderr``).

    Returns:
        Configured ``modelship`` logger instance.
    """
    logger = logging.getLogger("modelship")
    numeric_level = getattr(logging, str(level).upper(), None)
    if not isinstance(numeric_level, int):
        raise ValueError(f"Unsupported log level: {level!r}")

    fmt = str(log_format).lower()
    if fmt == "json":
        formatter: logging.Formatter = StructuredJsonFormatter()
    elif fmt == "console":
        formatter = StructuredConsoleFormatter()
    else:
        raise ValueError(f"Unsupported log format: {log_format!r}")

    handler = logging.StreamHandler(stream if stream is not None else sys.stderr)
    handler.setFormatter(formatter)

    logger.handlers.clear()
    logger.addHandler(handler)
    logger.setLevel(numeric_level)
    logger.propagate = False
    return logger


def get_logger(name: str) -> logging.Logger:
    """Return a logger under the ``modelship`` namespace."""
    if name == "modelship" or name.startswith("modelship."):
        return logging.getLogger(name)
    return logging.getLogger(f"modelship.{name}")
