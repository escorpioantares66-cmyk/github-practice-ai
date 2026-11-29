"""Test-first contract for the independent publication audit-event schema.

This is a new, isolated schema. Existing local audit formats must remain
backward-compatible and must not be silently migrated by this work package.
"""
import hashlib

import pytest

from stage2_sdk_ai import publication_audit_schema as schema


def event_without_hash(**overrides):
    value = {
        "schema_version": 1,
        "store_id": "store-abc",
        "authority": "sandbox",
        "seq": 1,
        "previous_hash": "0" * 64,
        "producer_identity": "workload:approval-api",
        "producer_key_id": "producer-key-01",
        "event_time": 1_700_000_000,
        "action": "approval_requested",
        "approval_id": "a" * 32,
        "actor": "requester",
        "scope_sha256": "b" * 64,
        "details": {"path": "notes/example.md"},
    }
    value.update(overrides)
    return value


def make_event(**overrides):
    value = event_without_hash(**overrides)
    value["hash"] = schema.event_hash(value)
    return value


def test_canonical_json_uses_utf16_key_order_not_python_codepoint_order():
    value = {"\ue000": 4, "\U00010000": 3, "z": 2, "a": 1}
    assert schema.canonicalize(value) == (
        '{"a":1,"z":2,"𐀀":3,"":4}'.encode()
    )


def test_canonical_json_is_compact_utf8_and_stable():
    assert schema.canonicalize({"é": "雪", "a": [True, None]}) == (
        '{"a":[true,null],"é":"雪"}'.encode()
    )


@pytest.mark.parametrize("value", [1.0, -0.0, float("nan"), float("inf"), float("-inf")])
def test_canonical_json_rejects_floats(value):
    with pytest.raises(schema.AuditSchemaError):
        schema.canonicalize({"value": value})


@pytest.mark.parametrize("value", [schema.MAX_SAFE_INTEGER + 1, -(schema.MAX_SAFE_INTEGER + 1)])
def test_canonical_json_rejects_unsafe_integer(value):
    with pytest.raises(schema.AuditSchemaError):
        schema.canonicalize({"value": value})


def test_canonical_json_rejects_non_nfc_strings():
    with pytest.raises(schema.AuditSchemaError):
        schema.canonicalize({"value": "e\u0301"})


def test_canonical_json_rejects_unpaired_surrogates():
    with pytest.raises(schema.AuditSchemaError):
        schema.canonicalize({"value": "\ud800"})


def test_canonical_json_rejects_non_string_object_keys():
    with pytest.raises(schema.AuditSchemaError):
        schema.canonicalize({1: "not-json-object-key"})


def test_parser_rejects_duplicate_keys():
    with pytest.raises(schema.AuditSchemaError):
        schema.parse_json(b'{"x":1,"x":2}')


def test_parser_rejects_invalid_utf8_and_non_json_constant():
    with pytest.raises(schema.AuditSchemaError):
        schema.parse_json(b'{"x":"\xff"}')
    with pytest.raises(schema.AuditSchemaError):
        schema.parse_json(b'{"x":NaN}')


def test_parser_round_trips_canonical_value():
    raw = schema.canonicalize({"k": [1, "v"]})
    assert schema.parse_json(raw) == {"k": [1, "v"]}


def test_event_hash_is_domain_separated_sha256():
    event = event_without_hash()
    expected = hashlib.sha256(schema.EVENT_HASH_DOMAIN + schema.canonicalize(event)).hexdigest()
    assert schema.event_hash(event) == expected
    assert schema.EVENT_HASH_DOMAIN != schema.RECEIPT_HASH_DOMAIN


def test_valid_event_accepts_expected_store_authority_and_digest():
    value = make_event()
    assert schema.validate_event(value, store_id="store-abc", authority="sandbox") == value


@pytest.mark.parametrize(
    "field,alteration",
    [
        ("schema_version", True),
        ("schema_version", 2),
        ("seq", True),
        ("seq", 0),
        ("seq", schema.MAX_SAFE_INTEGER + 1),
        ("event_time", -1),
        ("event_time", 1.5),
        ("previous_hash", "A" * 64),
        ("scope_sha256", "x" * 64),
        ("producer_identity", ""),
        ("producer_key_id", ""),
        ("store_id", "other-store"),
        ("authority", "main"),
        ("action", ""),
        ("approval_id", ""),
        ("actor", ""),
        ("details", []),
        ("unexpected", "field"),
    ],
)
def test_event_validation_rejects_bad_schema_or_scope(field, alteration):
    value = make_event()
    value[field] = alteration
    with pytest.raises(schema.AuditSchemaError):
        schema.validate_event(value, store_id="store-abc", authority="sandbox")


def test_event_validation_rejects_hash_mismatch():
    value = make_event()
    value["action"] = "changed"
    with pytest.raises(schema.AuditSchemaError):
        schema.validate_event(value, store_id="store-abc", authority="sandbox")


def test_event_validation_rejects_missing_hash():
    value = event_without_hash()
    with pytest.raises(schema.AuditSchemaError):
        schema.validate_event(value, store_id="store-abc", authority="sandbox")


def test_event_hash_ignores_only_hash_field():
    value = event_without_hash()
    first = schema.event_hash(value)
    value["hash"] = "ignored"
    assert schema.event_hash(value) == first


def test_event_details_must_be_canonical_json_tree():
    value = event_without_hash(details={"bad": float("nan")})
    value["hash"] = "0" * 64
    with pytest.raises(schema.AuditSchemaError):
        schema.validate_event(value, store_id="store-abc", authority="sandbox")


@pytest.mark.parametrize(
    "value,expected",
    [({"a": 1}, b'{"a":1}'), ({"a": 10}, b'{"a":10}')],
)
def test_canonicalize_accepts_exact_output_limit_and_rejects_one_over(monkeypatch, value, expected):
    monkeypatch.setattr(schema, "MAX_JSON_BYTES", len(expected))
    assert schema.canonicalize(value) == expected
    monkeypatch.setattr(schema, "MAX_JSON_BYTES", len(expected) - 1)
    with pytest.raises(schema.AuditSchemaError, match="maximum size"):
        schema.canonicalize(value)


def test_canonicalize_stops_when_escaped_string_exceeds_budget(monkeypatch):
    # Each newline expands to two output bytes (\\n), plus JSON quotes.
    monkeypatch.setattr(schema, "MAX_JSON_BYTES", 12)
    with pytest.raises(schema.AuditSchemaError, match="maximum size"):
        schema.canonicalize({"x": "\\n" * 100})


def test_canonicalize_rejects_oversized_direct_input_before_emitting(monkeypatch):
    monkeypatch.setattr(schema, "MAX_JSON_BYTES", 32)
    oversized = "x" * 100_000
    with pytest.raises(schema.AuditSchemaError, match="maximum size"):
        schema.canonicalize({"payload": oversized})
