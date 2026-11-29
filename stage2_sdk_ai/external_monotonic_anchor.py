"""External monotonic checkpoint anchor validation and advancement rules.

Storage/transport is deliberately abstract: production must provide a separately
administered CAS/append-only service. This module validates anchor claims only.
"""
from __future__ import annotations

from typing import Any

from . import audit_checkpoint_integrity as checkpoint_integrity\nfrom .audit_checkpoint_integrity import (
    AuditCheckpointIntegrityError,
    AuditCheckpointRollbackError,
    validate_trusted_checkpoint_floor,
)

ANCHOR_FIELDS = {
    "format_version", "authority", "store_id", "generation",
    "floor_sequence", "floor_head_hash", "floor_checkpoint_id",
    "floor_created_at", "candidate_version_id",
}
FORMAT_VERSION = 1


class MonotonicAnchorUnavailable(RuntimeError):
    """The independent anchor could not be read; verification must fail closed."""


def validate_anchor(anchor: Any, *, authority: str, store_id: str) -> dict[str, Any]:
    if not isinstance(anchor, dict) or set(anchor) != ANCHOR_FIELDS:
        raise AuditCheckpointIntegrityError("external monotonic anchor schema invalid")
    if (
        anchor.get("format_version") != FORMAT_VERSION
        or isinstance(anchor.get("format_version"), bool)
        or anchor.get("authority") != authority
        or anchor.get("store_id") != store_id
        or isinstance(anchor.get("generation"), bool)
        or not isinstance(anchor.get("generation"), int)
        or anchor["generation"] < 1
        or isinstance(anchor.get("floor_sequence"), bool)
        or not isinstance(anchor.get("floor_sequence"), int)
        or anchor["floor_sequence"] < 0
        or not isinstance(anchor.get("floor_head_hash"), str)
        or len(anchor["floor_head_hash"]) != 64
        or any(c not in "0123456789abcdef" for c in anchor["floor_head_hash"])
        or not isinstance(anchor.get("floor_checkpoint_id"), str)
        or len(anchor["floor_checkpoint_id"]) != 32
        or any(c not in "0123456789abcdef" for c in anchor["floor_checkpoint_id"])
        or isinstance(anchor.get("floor_created_at"), bool)
        or not isinstance(anchor.get("floor_created_at"), (int, float))
        or not math.isfinite(anchor["floor_created_at"])\n        or anchor["floor_created_at"] <= 0
        or not isinstance(anchor.get("candidate_version_id"), str)
        or not anchor["candidate_version_id"]
        or anchor["candidate_version_id"] == "null"
    ):
        raise AuditCheckpointIntegrityError("external monotonic anchor fields invalid")
    return dict(anchor)


def validate_floor_against_anchor(
    floor: Any, anchor: Any, *, authority: str, store_id: str
) -> dict[str, Any]:
    """Reject any floor replay/fork not exactly named by external anchor."""
    trusted_floor = validate_trusted_checkpoint_floor(
        floor, authority=authority, store_id=store_id
    )
    trusted_anchor = validate_anchor(anchor, authority=authority, store_id=store_id)
    comparisons = {
        "floor_sequence": trusted_floor["sequence"],
        "floor_head_hash": trusted_floor["head_hash"],
        "floor_checkpoint_id": trusted_floor["checkpoint_id"],
        "floor_created_at": trusted_floor["created_at"],
        "candidate_version_id": trusted_floor.get("candidate_version_id"),
    }
    if any(trusted_anchor[key] != value for key, value in comparisons.items()):
        raise AuditCheckpointRollbackError(
            "trusted floor does not exactly match independent monotonic anchor"
        )
    return trusted_floor


def build_anchor(
    floor: dict[str, Any], *, authority: str, store_id: str, generation: int
) -> dict[str, Any]:
    """Construct next anchor payload; persistence must use external atomic CAS."""
    checked = validate_trusted_checkpoint_floor(
        floor, authority=authority, store_id=store_id
    )
    if isinstance(generation, bool) or not isinstance(generation, int) or generation < 1:
        raise AuditCheckpointIntegrityError("anchor generation must be positive")
    return {
        "format_version": FORMAT_VERSION,
        "authority": authority,
        "store_id": store_id,
        "generation": generation,
        "floor_sequence": checked["sequence"],
        "floor_head_hash": checked["head_hash"],
        "floor_checkpoint_id": checked["checkpoint_id"],
        "floor_created_at": checked["created_at"],
        "candidate_version_id": checked.get("candidate_version_id"),
    }


def validate_advancement(current: Any, proposed: Any, *, authority: str, store_id: str) -> dict[str, Any]:
    """Enforce monotonic generations and checkpoint progression before CAS.

    This is not the CAS itself. A durable provider must atomically compare the
    current generation and replace it, rejecting concurrent/stale writers.
    """
    old = validate_anchor(current, authority=authority, store_id=store_id)
    new = validate_anchor(proposed, authority=authority, store_id=store_id)
    if new["generation"] != old["generation"] + 1:
        raise AuditCheckpointRollbackError("anchor generation must advance exactly one")
    if new["floor_sequence"] < old["floor_sequence"]:
        raise AuditCheckpointRollbackError("anchor floor sequence cannot regress")
    if new["floor_sequence"] == old["floor_sequence"] and (
        new["floor_head_hash"] != old["floor_head_hash"]
        or new["floor_checkpoint_id"] != old["floor_checkpoint_id"]
    ):
        raise AuditCheckpointRollbackError("same-sequence anchor fork rejected")
    if new["floor_created_at"] < old["floor_created_at"]:
        raise AuditCheckpointRollbackError("anchor timestamp cannot regress")
    if new["floor_sequence"] > old["floor_sequence"] and (
        new["floor_created_at"] <= old["floor_created_at"]
    ):
        raise AuditCheckpointRollbackError("advancing floor must have newer publication time")
    return new
