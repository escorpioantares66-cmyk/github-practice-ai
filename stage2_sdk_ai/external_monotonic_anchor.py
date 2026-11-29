"""Independent monotonic checkpoint-anchor validation.

A separately administered backend must provide authenticated retrieval and
atomic compare-and-swap persistence. This module supplies validation rules.
"""
from __future__ import annotations

import math
from typing import Any

from . import audit_checkpoint_integrity as checkpoint_integrity
from .audit_checkpoint_integrity import (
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
    """Independent anchor cannot be retrieved; verification must fail closed."""


def validate_anchor(anchor: Any, *, authority: str, store_id: str) -> dict[str, Any]:
    if not isinstance(anchor, dict) or set(anchor) != ANCHOR_FIELDS:
        raise AuditCheckpointIntegrityError("external monotonic anchor schema invalid")
    timestamp = anchor.get("floor_created_at")
    candidate_version = anchor.get("candidate_version_id")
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
        or isinstance(timestamp, bool)
        or not isinstance(timestamp, (int, float))
        or not math.isfinite(timestamp)
        or timestamp <= 0
        or (candidate_version is not None and (
            not isinstance(candidate_version, str)
            or not candidate_version
            or candidate_version == "null"
        ))
    ):
        raise AuditCheckpointIntegrityError("external monotonic anchor fields invalid")
    return dict(anchor)


def validate_floor_against_anchor(
    floor: Any, anchor: Any, *, authority: str, store_id: str
) -> dict[str, Any]:
    """Reject floor replay/fork unless its identity exactly matches anchor."""
    checked_floor = validate_trusted_checkpoint_floor(
        floor, authority=authority, store_id=store_id
    )
    checked_anchor = validate_anchor(anchor, authority=authority, store_id=store_id)
    expected = {
        "floor_sequence": checked_floor["sequence"],
        "floor_head_hash": checked_floor["head_hash"],
        "floor_checkpoint_id": checked_floor["checkpoint_id"],
        "floor_created_at": checked_floor["created_at"],
        "candidate_version_id": checked_floor.get("candidate_version_id"),
    }
    if any(checked_anchor[key] != value for key, value in expected.items()):
        raise AuditCheckpointRollbackError(
            "trusted floor does not exactly match independent monotonic anchor"
        )
    return checked_floor


def build_anchor(
    floor: dict[str, Any], *, authority: str, store_id: str, generation: int
) -> dict[str, Any]:
    """Build an anchor payload; persistence must use an external atomic CAS."""
    checked = validate_trusted_checkpoint_floor(floor, authority=authority, store_id=store_id)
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


def validate_advancement(
    current: Any, proposed: Any, *, authority: str, store_id: str
) -> dict[str, Any]:
    """Validate advancement before a backend's atomic CAS write."""
    old = validate_anchor(current, authority=authority, store_id=store_id)
    new = validate_anchor(proposed, authority=authority, store_id=store_id)
    if new["generation"] != old["generation"] + 1:
        raise AuditCheckpointRollbackError("anchor generation must advance exactly one")
    if new["floor_sequence"] < old["floor_sequence"]:
        raise AuditCheckpointRollbackError("anchor floor sequence cannot regress")
    if new["floor_sequence"] == old["floor_sequence"] and (
        new["floor_head_hash"] != old["floor_head_hash"]
        or new["floor_checkpoint_id"] != old["floor_checkpoint_id"]
        or new["floor_created_at"] != old["floor_created_at"]
    ):
        raise AuditCheckpointRollbackError(
            "same-sequence anchor identity or timestamp change rejected"
        )
    if new["floor_created_at"] < old["floor_created_at"]:
        raise AuditCheckpointRollbackError("anchor timestamp cannot regress")
    if new["floor_sequence"] > old["floor_sequence"] and (
        new["floor_created_at"] <= old["floor_created_at"]
    ):
        raise AuditCheckpointRollbackError("advancing floor must have newer publication time")
    return new


def verify_checkpoint_with_anchor(
    candidate: Any,
    *,
    trusted_floor: Any,
    external_anchor: Any,
    authority: str,
    store_id: str,
    **policy: Any,
) -> dict[str, Any]:
    """Strict entry point: external anchor binding before existing policy.

    The caller must retrieve the anchor from the independent provider. Provider
    failure must raise MonotonicAnchorUnavailable; never use local fallback.
    """
    floor = validate_floor_against_anchor(
        trusted_floor, external_anchor, authority=authority, store_id=store_id
    )
    result = checkpoint_integrity.verify_checkpoint_with_policy(
        checkpoint=candidate,
        authority=authority,
        store_id=store_id,
        trusted_floor=floor,
        **policy,
    )
    result["external_anchor_verified"] = True
    result["external_anchor_generation"] = external_anchor["generation"]
    return result
