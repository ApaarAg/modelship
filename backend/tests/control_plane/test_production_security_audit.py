"""Regression tests for production security and configuration audit findings."""

import io
import json
import logging
from pathlib import Path

import pytest
from pydantic import ValidationError

from modelship.control_plane.config import ControlPlaneSettings
from modelship.control_plane.security.authentication import hash_password, verify_password
from modelship.logging import StructuredConsoleFormatter, StructuredJsonFormatter
from modelship.serve.config import ServingSettings


def test_control_plane_rejects_weak_secrets_and_unsafe_cors(tmp_path: Path) -> None:
    # Low-entropy repeated-character JWT secret rejected
    with pytest.raises(ValidationError, match="Low-entropy JWT secret"):
        ControlPlaneSettings(
            environment="production",
            jwt_secret="a" * 40,
        )

    # Missing jwt_secret_file fails clearly
    missing = tmp_path / "missing.secret"
    with pytest.raises(ValidationError, match="does not exist"):
        ControlPlaneSettings(
            environment="production",
            jwt_secret_file=missing,
        )

    # Placeholder DB password rejected in production
    with pytest.raises(ValidationError, match="Placeholder database password"):
        ControlPlaneSettings(
            environment="production",
            jwt_secret="xK9#mP2$vL5@qR8!nW3^yT6&zB1*cD4%",
            database_url="postgresql+psycopg://modelship:modelship_local_dev_pw@db:5432/prod",
        )

    # Wildcard subdomain CORS rejected
    with pytest.raises(ValidationError, match="Wildcard CORS"):
        ControlPlaneSettings(
            environment="development",
            cors_origins=["https://*.example.com"],
        )

    # Non-http(s) CORS origin rejected
    with pytest.raises(ValidationError, match="http:// or https://"):
        ControlPlaneSettings(
            environment="development",
            cors_origins=["javascript:alert(1)"],
        )

    # Valid production config accepted
    cfg = ControlPlaneSettings(
        environment="production",
        jwt_secret="xK9#mP2$vL5@qR8!nW3^yT6&zB1*cD4%",
        database_url="postgresql+psycopg://modelship:S3cureUniquePr0dPw!@db:5432/modelship_prod",
        cors_origins=["https://app.modelship.example"],
    )
    assert cfg.environment == "production"


def test_serving_settings_enforce_production_posture() -> None:
    # Unsigned packages forbidden in production
    with pytest.raises(ValidationError, match="MODELSHIP_SERVE_REQUIRE_SIGNATURE"):
        ServingSettings(
            environment="production",
            require_signature=False,
            monitoring_auth_token="strong-monitoring-token-12345",
        )

    # Missing monitoring token forbidden when metrics/summaries enabled
    with pytest.raises(ValidationError, match="MODELSHIP_SERVE_MONITORING_AUTH_TOKEN"):
        ServingSettings(
            environment="production",
            require_signature=True,
            enable_metrics=True,
            monitoring_auth_token=None,
        )

    # Short/placeholder monitoring token forbidden in production
    with pytest.raises(ValidationError, match="at least 16 characters"):
        ServingSettings(
            environment="production",
            require_signature=True,
            enable_metrics=True,
            monitoring_auth_token="changeme",
        )

    # Placeholder DB password forbidden in production
    with pytest.raises(ValidationError, match="Placeholder database password"):
        ServingSettings(
            environment="production",
            require_signature=True,
            monitoring_auth_token="strong-monitoring-token-12345",
            database_url="postgresql+psycopg://modelship:modelship_local_dev_pw@db:5432/prod",
        )

    # Valid production settings accepted
    valid = ServingSettings(
        environment="production",
        require_signature=True,
        monitoring_auth_token="strong-monitoring-token-12345",
        database_url="postgresql+psycopg://modelship:S3cureUniquePr0dPw!@db:5432/prod",
    )
    assert valid.require_signature is True

    # Non-production defaults stay usable
    staging = ServingSettings(environment="staging")
    assert staging.require_signature is False


def test_verify_password_bounds_scrypt_parameters(monkeypatch: pytest.MonkeyPatch) -> None:
    import base64
    import hashlib

    valid_hash = hash_password("StrongPass!2026")
    assert verify_password("StrongPass!2026", valid_hash) is True
    assert verify_password("WrongPass!2026", valid_hash) is False

    parts = valid_hash.split("$")
    assert len(parts) == 6

    def _mutate(idx: int, new_val: str) -> str:
        clone = list(parts)
        clone[idx] = new_val
        return "$".join(clone)

    short_digest = base64.b64encode(b"too-short").decode("ascii")
    rejected_cases = [
        _mutate(1, "134217728"),  # N > 2**20
        _mutate(1, "512"),  # N < 1024
        _mutate(1, "15000"),  # N not power of 2
        _mutate(2, "99"),  # r > 32
        _mutate(3, "99"),  # p > 16
        _mutate(5, short_digest),  # digest length < 16
    ]

    def _fail_scrypt(*_args: object, **_kwargs: object) -> bytes:
        raise AssertionError("hashlib.scrypt must not be invoked for out-of-bounds parameters")

    monkeypatch.setattr(hashlib, "scrypt", _fail_scrypt)
    for bad_hash in rejected_cases:
        assert verify_password("StrongPass!2026", bad_hash) is False


def test_structured_logging_redacts_secrets_and_url_credentials() -> None:
    record = logging.LogRecord(
        name="modelship.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="config_loaded",
        args=(),
        exc_info=None,
    )
    record.password = "super-secret-pw"
    record.nested = {"api_key": "tok_live_123", "authorization": "Bearer abc"}
    record.db_url = "postgresql+psycopg://admin:MySecretPw@db.internal:5432/app"

    json_out = json.loads(StructuredJsonFormatter().format(record))
    ctx = json_out["context"]
    assert ctx["password"] == "[REDACTED]"
    assert ctx["nested"]["api_key"] == "[REDACTED]"
    assert ctx["nested"]["authorization"] == "[REDACTED]"
    assert ctx["db_url"] == "postgresql+psycopg://admin:***@db.internal:5432/app"

    stream = io.StringIO()
    stream.write(StructuredConsoleFormatter().format(record))
    console_out = stream.getvalue()
    assert "super-secret-pw" not in console_out
    assert "tok_live_123" not in console_out
    assert "MySecretPw" not in console_out
    assert "[REDACTED]" in console_out
