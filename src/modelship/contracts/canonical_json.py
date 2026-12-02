"""Restricted canonical JSON serializer for ModelShip contracts.

Supported subset:
    - ``dict`` with ``str`` keys (keys sorted lexicographically)
    - ``list`` and ``tuple`` (serialized as JSON arrays)
    - ``str`` (must already be in Unicode NFC normal form)
    - ``int`` (arbitrary-precision integers, excluding ``bool``)
    - ``bool`` and ``None``

Explicitly rejected:
    - ``float`` values (including ``NaN``, ``Infinity``, ``-Infinity``)
    - Non-NFC Unicode strings (in either dictionary keys or string values)
    - Non-string dictionary keys and any other Python types

Output is UTF-8 encoded, compact (``separators=(",", ":")``), and deterministic
across repeated executions. This is a restricted subset and is NOT full RFC 8785
(JCS), because floating-point numbers are disallowed rather than formatted.
"""

import json
import unicodedata
from typing import Any

from modelship.exceptions import CanonicalJSONError


def _validate_nfc(text: str, *, path: str) -> str:
    """Ensure ``text`` is already in Unicode NFC normal form."""
    if unicodedata.normalize("NFC", text) != text:
        raise CanonicalJSONError(
            f"Non-NFC Unicode string rejected at {path}.",
            details={"path": path},
        )
    return text


def _normalize_value(value: Any, *, path: str) -> Any:
    """Validate and normalize a Python value for restricted canonical JSON."""
    if value is None or isinstance(value, bool):
        return value

    if isinstance(value, int):
        return value

    if isinstance(value, float):
        raise CanonicalJSONError(
            f"Floating-point values are not allowed in canonical JSON at {path}.",
            details={"path": path, "value": repr(value)},
        )

    if isinstance(value, str):
        return _validate_nfc(value, path=path)

    if isinstance(value, (list, tuple)):
        return [_normalize_value(item, path=f"{path}[{idx}]") for idx, item in enumerate(value)]

    if isinstance(value, dict):
        normalized_items: list[tuple[str, Any]] = []
        for key, val in value.items():
            if not isinstance(key, str):
                raise CanonicalJSONError(
                    f"Dictionary keys must be strings in canonical JSON at {path}.",
                    details={"path": path, "key_type": type(key).__name__},
                )
            checked_key = _validate_nfc(key, path=f"{path}.{key!r}")
            normalized_val = _normalize_value(val, path=f"{path}.{checked_key}")
            normalized_items.append((checked_key, normalized_val))

        normalized_items.sort(key=lambda item: item[0])
        return dict(normalized_items)

    raise CanonicalJSONError(
        f"Unsupported type {type(value).__name__!r} in canonical JSON at {path}.",
        details={"path": path, "type": type(value).__name__},
    )


def canonical_dumps(value: Any) -> str:
    """Serialize ``value`` to a deterministic, restricted canonical JSON string."""
    normalized = _normalize_value(value, path="$")
    return json.dumps(
        normalized,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def canonical_dumps_bytes(value: Any) -> bytes:
    """Serialize ``value`` to UTF-8 encoded restricted canonical JSON bytes."""
    return canonical_dumps(value).encode("utf-8")
