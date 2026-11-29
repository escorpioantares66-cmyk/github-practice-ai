"""Canonical, versioned event schema for the independent publication audit.

This module is intentionally separate from the application's existing local
JSONL audit formats. It defines validation/canonicalization primitives only;
it does not write storage, sign receipts, publish checkpoints, or migrate data.
"""
from __future__ import annotations

import hashlib
import hmac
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


def _preflight_size(value: Any) -> None:
    """Cheap lower-bound size check before normalization or string encoding."""
    budget = 0

    def account(amount: int) -> None:
        nonlocal budget
        budget += amount
        if budget > MAX_JSON_BYTES:
            raise AuditSchemaError("canonical JSON exceeds the maximum size")

    def visit(item: Any, depth: int = 0) -> None:
        if depth > MAX_DEPTH:
            raise AuditSchemaError("JSON nesting exceeds the maximum depth")
        if item is None:
            account(4)
        elif isinstance(item, bool):
            account(4 if item else 5)
        elif isinstance(item, int):
            account(len(str(item)))
        elif isinstance(item, float):
            raise AuditSchemaError("floating-point values are not permitted in this schema")
        elif isinstance(item, str):
            account(len(item) + 2)
        elif isinstance(item, list):
            account(2 + max(0, len(item) - 1))
            for part in item:
                visit(part, depth + 1)
        elif isinstance(item, dict):
            account(2 + max(0, len(item) - 1) + len(item))
            for key, part in item.items():
                if not isinstance(key, str):
                    raise AuditSchemaError("JSON object keys must be strings")
                account(len(key) + 2)
                visit(part, depth + 1)
        else:
            raise AuditSchemaError(f"unsupported JSON value type: {type(item).__name__}")

    visit(value)


def _utf16_sort_key(value: str) -> bytes:
    _check_string(value, field="object key")
    return value.encode("utf-16-be")


def canonicalize(value: Any) -> bytes:
    """Serialize deterministically, aborting as soon as the byte budget is exceeded.

    A bounded byte writer avoids materializing the full JSON document (or a
    giant escaped string) before enforcing MAX_JSON_BYTES.
    """
    _preflight_size(value)
    _validate_tree(value)
    chunks: list[bytes] = []
    total = 0

    def write(fragment: bytes) -> None:
        nonlocal total
        if len(fragment) > MAX_JSON_BYTES - total:
            raise AuditSchemaError("canonical JSON exceeds the maximum size")
        if fragment:
            chunks.append(fragment)
            total += len(fragment)

    def emit_string(value: str) -> None:
        # A single input string longer than the output budget cannot fit even
        # before JSON escaping; reject without allocating a second large copy.
        if len(value) > MAX_JSON_BYTES - total:
            raise AuditSchemaError("canonical JSON exceeds the maximum size")
        write(b'"')
        escapes = {
            '"': b'\\"',
            "\\": b'\\\\',
            "\b": b'\\b',
            "\f": b'\\f',
            "\n": b'\\n',
            "\r": b'\\r',
            "\t": b'\\t',
        }
        buffer = bytearray()

        def flush() -> None:
            if buffer:
                write(bytes(buffer))
                buffer.clear()

        for char in value:
            escaped = escapes.get(char)
            if escaped is not None:
                fragment = escaped
            elif ord(char) < 0x20:
                fragment = f"\\u{ord(char):04x}".encode("ascii")
            else:
                fragment = char.encode("utf-8", errors="strict")
            if len(buffer) + len(fragment) > 4096:
                flush()
            buffer.extend(fragment)
        flush()
        write(b'"')

    def emit(item: Any) -> None:
        if item is None:
            write(b"null")
        elif item is True:
            write(b"true")
        elif item is False:
            write(b"false")
        elif isinstance(item, int):
            write(str(item).encode("ascii"))
        elif isinstance(item, str):
            emit_string(item)
        elif isinstance(item, list):
            write(b"[")
            for index, part in enumerate(item):
                if index:
                    write(b",")
                emit(part)
            write(b"]")
        elif isinstance(item, dict):
            write(b"{")
            for index, key in enumerate(sorted(item, key=_utf16_sort_key)):
                if index:
                    write(b",")
                emit_string(key)
                write(b":")
                emit(item[key])
            write(b"}")
        else:
            raise AuditSchemaError("unsupported value during canonical serialization")

    try:
        emit(value)
    except (UnicodeError, TypeError, ValueError) as exc:
        if isinstance(exc, AuditSchemaError):
            raise
        raise AuditSchemaError("value cannot be canonically encoded") from exc
    return b"".join(chunks)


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
    if not hmac.compare_digest(event["hash"], calculated):
        raise AuditSchemaError("event content hash does not match")
    return dict(event)
