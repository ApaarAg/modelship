"""Salted scrypt password hashing and short-lived JWT + opaque token helpers."""

import base64
import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt

from modelship.exceptions import AuthenticationError

_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32


def hash_password(password: str) -> str:
    """Hash a plaintext password using salted RFC 7914 scrypt."""
    if not isinstance(password, str) or len(password) < 8:
        raise ValueError("Password must be at least 8 characters long.")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    salt_b64 = base64.b64encode(salt).decode("ascii")
    digest_b64 = base64.b64encode(digest).decode("ascii")
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt_b64}${digest_b64}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Constant-time verification of ``password`` against a stored scrypt digest."""
    try:
        parts = stored_hash.split("$")
        if len(parts) != 6 or parts[0] != "scrypt":
            return False
        n_val = int(parts[1])
        r_val = int(parts[2])
        p_val = int(parts[3])
        salt = base64.b64decode(parts[4].encode("ascii"), validate=True)
        expected = base64.b64decode(parts[5].encode("ascii"), validate=True)
        if (
            n_val < 1024
            or n_val > (1 << 20)
            or (n_val & (n_val - 1)) != 0
            or not (1 <= r_val <= 32)
            or not (1 <= p_val <= 16)
            or not (16 <= len(expected) <= 128)
        ):
            return False
    except (ValueError, TypeError):
        return False

    computed = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=n_val,
        r=r_val,
        p=p_val,
        dklen=len(expected),
    )
    return secrets.compare_digest(computed, expected)


def hash_token(raw_token: str) -> str:
    """Compute SHA-256 hex digest for storing opaque refresh tokens safely."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def create_access_token(
    *,
    user_id: str,
    username: str,
    role: str,
    session_id: str,
    secret: str,
    issuer: str,
    ttl_seconds: int,
) -> str:
    """Mint a short-lived signed HS256 JWT access token."""
    now = datetime.now(tz=UTC)
    payload: dict[str, Any] = {
        "sub": user_id,
        "username": username,
        "role": role,
        "sid": session_id,
        "iss": issuer,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=ttl_seconds)).timestamp()),
        "jti": uuid.uuid4().hex,
    }
    return str(jwt.encode(payload, secret, algorithm="HS256"))


def decode_access_token(
    token: str,
    *,
    secret: str,
    issuer: str,
) -> dict[str, Any]:
    """Validate and decode an HS256 JWT access token."""
    try:
        decoded = jwt.decode(
            token,
            secret,
            algorithms=["HS256"],
            issuer=issuer,
            options={"require": ["sub", "username", "role", "sid", "exp", "iat", "iss"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthenticationError("Access token has expired.") from exc
    except jwt.PyJWTError as exc:
        raise AuthenticationError("Invalid authentication token.") from exc

    if not isinstance(decoded, dict):
        raise AuthenticationError("Malformed authentication token payload.")
    return decoded
