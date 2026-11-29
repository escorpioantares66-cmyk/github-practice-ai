"""Canonical, versioned event schema for the independent publication audit.

This module is intentionally separate from the application's existing local
JSONL audit formats. It defines validation/canonicalization primitives only;
it does not write storage, sign receipts, publish checkpoints, or migrate data.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from typing import Any

SCHEMA_VERSION = 1
MAX_SAFE_INTEGER = 9_007_199_254_740_991
MAX_JSON_BYTES = 1_048_576
MAX_DEPTH = 64
EVENT_HASH_DOMAIN = b"F03-AUDIT-EVENT-V1\x00"
RECEIPT_HASH_DOMAIN = b"F03-AUDIT-RECEIPT-V1\x00"
MANIFEST_HASH_DOMAIN = b"F03-AUDIT-MANIFEST-V1\x00"
BARRIER_HASH_DOMAIN = b"F03-AUDIT-BARRIER-V1\x00"
_DECIMAL_SAFE = re.compile(r"^(0|[1-9][0-9]*)$")
_HASH = re.compile(r"^[0-9a-f]{64}$")
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_EVENT_FIELDS = {
    "schema_version",
    "store_id",
    "authority",
    "seq",
    "previous_hash",
    "producer_identity",
    "producer_key_id",
    "event_time",
    "action",
    "approval_id",
    "actor",
    "scope_sha256",
    "details",
    "hash",
}


class AuditSchemaError(ValueError):
    """Audit JSON or event violates the canonical schema."""


def _check_string(value: str, *, field: str = "string") -> None:
    if unicodedata.normalize("NFC", value) != value:
        raise AuditSchemaError(f"{field} must be NFC-normalized")
    try:
        value.encode("utf-8", errors="strict")
    except UnicodeEncodeError as exc:
        raise AuditSchemaError(f"{field} contains an invalid Unicode scalar") from exc


def _validate_tree(value: Any, depth: int = 0) -> None:
    if depth > MAX_DEPTH:
        raise AuditSchemaError("JSON nesting exceeds the maximum depth")
    if value is None or isinstance(value, bool):
        return
    if isinstance(value, int):
        if abs(value) > MAX_SAFE_INTEGER:
            raise AuditSchemaError("integer is outside the interoperable safe range")
        return
    if isinstance(value, float):
        raise AuditSchemaError("floating-point values are not permitted in this schema")
    if isinstance(value, str):
        _check_string(value)
        return
    if isinstance(value, list):
        for item in value:
            _validate_tree(item, depth + 1)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise AuditSchemaError("JSON object keys must be strings")
            _check_string(key, field="object key")
            _validate_tree(item, depth + 1)
        return
    raise AuditSchemaError(f"unsupported JSON value type: {type(value).__name__}")


def _utf16_sort_key(value: str) -> bytes:
    _check_string(value, field="object key")
    return value.encode("utf-16-be")


def canonicalize(value: Any) -> bytes:
    """Serialize the restricted JCS-compatible tree deterministically as UTF-8.

    The schema intentionally rejects floats, unsafe integers and non-NFC text,
    making numeric/string representations unambiguous across implementations.
    Object keys are ordered by UTF-16 code units as required by RFC 8785.
    """
    _validate_tree(value)

    def emit(item: Any) -> str:
        if item is None:
            return "null"
        if item is True:
            return "true"
        if item is False:
            return "false"
        if isinstance(item, int):
            return str(item)
        if isinstance(item, str):
            return json.dumps(item, ensure_ascii=False, separators=(",", ":"))
        if isinstance(item, list):
            return "[" + ",".join(emit(part) for part in item) + "]"
        if isinstance(item, dict):
            keys = sorted(item, key=_utf16_sort_key)
            return "{" + ",".join(
                json.dumps(key, ensure_ascii=False) + ":" + emit(item[key])
                for key in keys
            ) + "}"
        raise AuditSchemaError("unsupported value during canonical serialization")

    try:
        encoded = emit(value).encode("utf-8", errors="strict")
    except (UnicodeError, TypeError, ValueError) as exc:
        if isinstance(exc, AuditSchemaError):
            raise
        raise AuditSchemaError("value cannot be canonically encoded") from exc
    if len(encoded) > MAX_JSON_BYTES:
        raise AuditSchemaError("canonical JSON exceeds the maximum size")
    return encoded


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    parsed: dict[str, Any] = {}
    for key, value in pairs:
        if key in parsed:
            raise AuditSchemaError("duplicate JSON object key")
        parsed[key] = value
    return parsed


def _reject_float(value: str) -> Any:
    raise AuditSchemaError("floating-point JSON numbers are not permitted")


def _reject_constant(value: str) -> Any:
    raise AuditSchemaError(f"non-standard JSON constant is not permitted: {value}")


def parse_json(payload: bytes | str) -> Any:
    """Parse bounded JSON while rejecting duplicates, floats and invalid UTF-8."""
    if isinstance(payload, bytes):
        raw = payload
    elif isinstance(payload, str):
        try:
            raw = payload.encode("utf-8", errors="strict")
        except UnicodeEncodeError as exc:
            raise AuditSchemaError("input is not valid UTF-8 text") from exc
    else:
        raise AuditSchemaError("JSON input must be bytes or text")
    if len(raw) > MAX_JSON_BYTES:
        raise AuditSchemaError("JSON input exceeds the maximum size")
    try:
        value = json.loads(
            raw.decode("utf-8", errors="strict"),
            object_pairs_hook=_reject_duplicate_keys,
            parse_float=_reject_float,
            parse_constant=_reject_constant,
        )
    except AuditSchemaError:
        raise
    except (UnicodeError, json.JSONDecodeError, ValueError, TypeError, RecursionError) as exc:
        raise AuditSchemaError("invalid JSON input") from exc
    _validate_tree(value)
    return value


def event_hash(event: dict[str, Any]) -> str:
    """Hash an event using its versioned purpose-specific domain prefix."""
    if not isinstance(event, dict):
        raise AuditSchemaError("event must be an object")
    payload = {key: value for key, value in event.items() if key != "hash"}
    return hashlib.sha256(EVENT_HASH_DOMAIN + canonicalize(payload)).hexdigest()


def validate_event(
    event: Any,
    *,
    store_id: str,
    authority: str,
) -> dict[str, Any]:
    """Validate exact event schema, expected store/authority, and content hash."""
    if not isinstance(event, dict) or set(event) != _EVENT_FIELDS:
        raise AuditSchemaError("event has missing or unexpected fields")
    _validate_tree(event)

    if (
        event["schema_version"] != SCHEMA_VERSION
        or isinstance(event["schema_version"], bool)
        or event["store_id"] != store_id
        or event["authority"] != authority
        or authority not in {"main", "sandbox"}
        or not isinstance(store_id, str)
        or not _ID.fullmatch(store_id)
    ):
        raise AuditSchemaError("event schema or trusted identity mismatch")

    for field in ("seq", "event_time"):
        value = event[field]
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise AuditSchemaError(f"{field} must be a non-negative safe integer")
        if value > MAX_SAFE_INTEGER:
            raise AuditSchemaError(f"{field} exceeds the safe integer limit")
    if event["seq"] == 0:
        raise AuditSchemaError("event sequence must start at one")

    for field in ("producer_identity", "producer_key_id", "action", "approval_id", "actor"):
        value = event[field]
        if not isinstance(value, str) or not value or len(value) > 256:
            raise AuditSchemaError(f"{field} must be a non-empty bounded string")
    for field in ("previous_hash", "scope_sha256", "hash"):
        value = event[field]
        if not isinstance(value, str) or not _HASH.fullmatch(value):
            raise AuditSchemaError(f"{field} must be a lowercase SHA-256 digest")
    if not isinstance(event["details"], dict):
        raise AuditSchemaError("details must be an object")

    calculated = event_hash(event)
    if not hashlib.compare_digest(event["hash"], calculated):
        # compare_digest is exposed by hmac, not hashlib, on supported Python.
        import hmac

        if not hmac.compare_digest(event["hash"], calculated):
            raise AuditSchemaError("event content hash does not match")
    return dict(event)
