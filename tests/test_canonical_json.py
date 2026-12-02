"""Tests for restricted canonical JSON serialization."""

import math

import pytest

from modelship.contracts.canonical_json import canonical_dumps, canonical_dumps_bytes
from modelship.exceptions import CanonicalJSONError


def test_canonical_json_key_ordering_and_utf8() -> None:
    first = {"b": 1, "a": {"d": True, "c": None}, "list": [3, "café", False]}
    second = {"list": [3, "café", False], "a": {"c": None, "d": True}, "b": 1}

    out_first = canonical_dumps(first)
    out_second = canonical_dumps(second)

    assert out_first == out_second
    assert out_first == '{"a":{"c":null,"d":true},"b":1,"list":[3,"café",false]}'
    assert canonical_dumps_bytes(first) == out_first.encode("utf-8")


@pytest.mark.parametrize(
    "bad_float",
    [0.0, 1.5, -3.14, math.nan, math.inf, -math.inf],
)
def test_canonical_json_rejects_floats_and_special_numbers(bad_float: float) -> None:
    with pytest.raises(CanonicalJSONError, match="Floating-point values are not allowed"):
        canonical_dumps({"value": bad_float})


def test_canonical_json_rejects_non_nfc_unicode_values_and_keys() -> None:
    nfd_string = "Cafe\u0301"  # NFD decomposed 'e' + combining acute accent
    with pytest.raises(CanonicalJSONError, match="Non-NFC Unicode"):
        canonical_dumps({"name": nfd_string})

    with pytest.raises(CanonicalJSONError, match="Non-NFC Unicode"):
        canonical_dumps({nfd_string: 1})


def test_canonical_json_rejects_unsupported_types() -> None:
    with pytest.raises(CanonicalJSONError, match="Unsupported type"):
        canonical_dumps({"items": {1, 2, 3}})
