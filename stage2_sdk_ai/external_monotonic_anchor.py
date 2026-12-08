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
    validate_checkpoint_envelope,
    validate_trusted_checkpoint_floor,
)

ANCHOR_FIELDS = {
    "format_version", "authority", "store_id", "generation",
    "floor_sequence", "floor_head_hash", "floor_checkpoint_id",
    "floor_created_at", "floor_legacy_entries", "candidate_version_id", "candidate_sequence",
    "candidate_head_hash", "candidate_checkpoint_id", "candidate_created_at",
    "candidate_legacy_entries",
}
FORMAT_VERSION = 3


class MonotonicAnchorUnavailable(RuntimeError):
    """Independent anchor cannot be retrieved; verification must fail closed."""


def validate_anchor(anchor: Any, *, authority: str, store_id: str) -> dict[str, Any]:
    if not isinstance(anchor, dict) or set(anchor) != ANCHOR_FIELDS:
        raise AuditCheckpointIntegrityError("external monotonic anchor schema invalid")
    timestamp = anchor.get("floor_created_at")
    candidate_timestamp = anchor.get("candidate_created_at")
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
        or isinstance(anchor.get("floor_legacy_entries"), bool)
        or not isinstance(anchor.get("floor_legacy_entries"), int)
        or anchor["floor_legacy_entries"] < 0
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
        or not isinstance(candidate_version, str)
        or not candidate_version
        or candidate_version == "null"
        or len(candidate_version) > 1024
        or any(ord(char) < 0x21 or ord(char) > 0x7E for char in candidate_version)
        or isinstance(anchor.get("candidate_sequence"), bool)
        or not isinstance(anchor.get("candidate_sequence"), int)
        or anchor["candidate_sequence"] < anchor["floor_sequence"]
        or isinstance(anchor.get("candidate_legacy_entries"), bool)
        or not isinstance(anchor.get("candidate_legacy_entries"), int)
        or anchor["candidate_legacy_entries"] < 0
        or not isinstance(anchor.get("candidate_head_hash"), str)
        or len(anchor["candidate_head_hash"]) != 64
        or any(c not in "0123456789abcdef" for c in anchor["candidate_head_hash"])
        or not isinstance(anchor.get("candidate_checkpoint_id"), str)
        or len(anchor["candidate_checkpoint_id"]) != 32
        or any(c not in "0123456789abcdef" for c in anchor["candidate_checkpoint_id"])
        or isinstance(candidate_timestamp, bool)
        or not isinstance(candidate_timestamp, (int, float))
        or not math.isfinite(candidate_timestamp)
        or candidate_timestamp <= 0
        or candidate_timestamp < timestamp
        or (
            anchor["candidate_sequence"] == anchor["floor_sequence"]
            and (
                anchor["candidate_head_hash"] != anchor["floor_head_hash"]
                or anchor["candidate_legacy_entries"] != anchor["floor_legacy_entries"]
            )
        )
    ):
        raise AuditCheckpointIntegrityError("external monotonic anchor fields invalid")
    if authority == checkpoint_integrity.SANDBOX_AUTHORITY and (
        anchor["floor_legacy_entries"] != 0 or anchor["candidate_legacy_entries"] != 0
    ):
        raise AuditCheckpointIntegrityError(
            "sandbox anchor cannot contain legacy main-audit entries"
        )
    return dict(anchor)


def _floor_candidate_envelope(floor: dict[str, Any]) -> dict[str, Any]:
    """Reconstruct the exact candidate envelope from a fully pinned floor."""
    return {
        "format_version": checkpoint_integrity.CHECKPOINT_FORMAT_VERSION,
        "authority": floor["authority"],
        "store_id": floor["store_id"],
        "sequence": floor["candidate_sequence"],
        "head_hash": floor["candidate_head_hash"],
        "legacy_entries": floor["candidate_legacy_entries"],
        "created_at": floor["candidate_created_at"],
        "checkpoint_id": floor["candidate_checkpoint_id"],
    }


def _anchor_floor_envelope(anchor: dict[str, Any]) -> dict[str, Any]:
    return {
        "format_version": checkpoint_integrity.CHECKPOINT_FORMAT_VERSION,
        "authority": anchor["authority"],
        "store_id": anchor["store_id"],
        "sequence": anchor["floor_sequence"],
        "head_hash": anchor["floor_head_hash"],
        "legacy_entries": anchor["floor_legacy_entries"],
        "created_at": anchor["floor_created_at"],
        "checkpoint_id": anchor["floor_checkpoint_id"],
    }


def _anchor_candidate_envelope(anchor: dict[str, Any]) -> dict[str, Any]:
    return {
        "format_version": checkpoint_integrity.CHECKPOINT_FORMAT_VERSION,
        "authority": anchor["authority"],
        "store_id": anchor["store_id"],
        "sequence": anchor["candidate_sequence"],
        "head_hash": anchor["candidate_head_hash"],
        "legacy_entries": anchor["candidate_legacy_entries"],
        "created_at": anchor["candidate_created_at"],
        "checkpoint_id": anchor["candidate_checkpoint_id"],
    }


def _require_complete_candidate_pin(floor: Any, *, authority: str, store_id: str) -> dict[str, Any]:
    checked = validate_trusted_checkpoint_floor(floor, authority=authority, store_id=store_id)
    required = {
        "candidate_version_id", "candidate_checkpoint_id", "candidate_sequence",
        "candidate_head_hash", "candidate_created_at", "candidate_legacy_entries",
    }
    if not required.issubset(checked):
        raise AuditCheckpointIntegrityError("complete candidate checkpoint pin is required")
    if checked["candidate_sequence"] < checked["sequence"]:
        raise AuditCheckpointRollbackError("candidate checkpoint cannot precede trusted floor")
    if (
        checked["candidate_sequence"] == checked["sequence"]
        and (
            checked["candidate_head_hash"] != checked["head_hash"]
            or checked["candidate_legacy_entries"] != checked["legacy_entries"]
        )
    ):
        raise AuditCheckpointRollbackError(
            "candidate at floor sequence must match the trusted floor head"
        )
    return checked


def verify_candidate_bundle(
    floor: Any,
    candidate_checkpoint: Any,
    *,
    authority: str,
    store_id: str,
) -> dict[str, Any]:
    """Require a complete pin and verify the floor and candidate against local history."""
    checked_floor = _require_complete_candidate_pin(
        floor, authority=authority, store_id=store_id
    )
    candidate = validate_checkpoint_envelope(
        candidate_checkpoint, authority=authority, store_id=store_id
    )
    expected = _floor_candidate_envelope(checked_floor)
    if candidate != expected:
        raise AuditCheckpointIntegrityError(
            "candidate checkpoint does not exactly match trusted floor pin"
        )
    floor_envelope = {
        "format_version": checkpoint_integrity.CHECKPOINT_FORMAT_VERSION,
        "authority": checked_floor["authority"],
        "store_id": checked_floor["store_id"],
        "sequence": checked_floor["sequence"],
        "head_hash": checked_floor["head_hash"],
        "legacy_entries": checked_floor["legacy_entries"],
        "created_at": checked_floor["created_at"],
        "checkpoint_id": checked_floor["checkpoint_id"],
    }
    checkpoint_integrity.verify_checkpoint(
        floor_envelope, authority=authority, store_id=store_id
    )
    checkpoint_integrity.verify_checkpoint(candidate, authority=authority, store_id=store_id)
    return candidate


def validate_floor_against_anchor(
    floor: Any, anchor: Any, *, authority: str, store_id: str
) -> dict[str, Any]:
    """Reject floor replay/fork unless its identity exactly matches anchor."""
    checked_floor = _require_complete_candidate_pin(
        floor, authority=authority, store_id=store_id
    )
    checked_anchor = validate_anchor(anchor, authority=authority, store_id=store_id)
    expected = {
        "floor_sequence": checked_floor["sequence"],
        "floor_head_hash": checked_floor["head_hash"],
        "floor_checkpoint_id": checked_floor["checkpoint_id"],
        "floor_created_at": checked_floor["created_at"],
        "candidate_version_id": checked_floor["candidate_version_id"],
        "candidate_sequence": checked_floor["candidate_sequence"],
        "candidate_head_hash": checked_floor["candidate_head_hash"],
        "candidate_checkpoint_id": checked_floor["candidate_checkpoint_id"],
        "candidate_created_at": checked_floor["candidate_created_at"],
        "floor_legacy_entries": checked_floor["legacy_entries"],
        "candidate_legacy_entries": checked_floor["candidate_legacy_entries"],
    }
    if any(checked_anchor[key] != value for key, value in expected.items()):
        raise AuditCheckpointRollbackError(
            "trusted floor does not exactly match independent monotonic anchor"
        )
    return checked_floor


def build_anchor(
    floor: dict[str, Any], *, authority: str, store_id: str, generation: int
) -> dict[str, Any]:
    """Build anchor payload; persistence must use external atomic CAS."""
    checked = _require_complete_candidate_pin(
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
        "floor_legacy_entries": checked["legacy_entries"],
        "candidate_version_id": checked["candidate_version_id"],
        "candidate_sequence": checked["candidate_sequence"],
        "candidate_head_hash": checked["candidate_head_hash"],
        "candidate_checkpoint_id": checked["candidate_checkpoint_id"],
        "candidate_created_at": checked["candidate_created_at"],
        "candidate_legacy_entries": checked["candidate_legacy_entries"],
    }


def _validate_advancement_metadata(
    current: Any,
    proposed: Any,
    *,
    authority: str,
    store_id: str,
    candidate_checkpoint: Any,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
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
        or new["floor_legacy_entries"] != old["floor_legacy_entries"]
    ):
        raise AuditCheckpointRollbackError("same-sequence floor identity change rejected")
    if new["floor_created_at"] < old["floor_created_at"]:
        raise AuditCheckpointRollbackError("anchor floor timestamp cannot regress")
    if new["floor_sequence"] > old["floor_sequence"] and (
        new["floor_created_at"] <= old["floor_created_at"]
    ):
        raise AuditCheckpointRollbackError(
            "advancing floor must have newer publication time"
        )

    if new["candidate_sequence"] < old["candidate_sequence"]:
        raise AuditCheckpointRollbackError("candidate checkpoint sequence cannot regress")
    if new["candidate_sequence"] == old["candidate_sequence"] and any(
        new[key] != old[key] for key in (
            "candidate_head_hash", "candidate_checkpoint_id",
            "candidate_created_at", "candidate_version_id", "candidate_legacy_entries",
        )
    ):
        raise AuditCheckpointRollbackError("same-sequence candidate identity fork rejected")
    if new["candidate_sequence"] > old["candidate_sequence"] and (
        new["candidate_created_at"] <= old["candidate_created_at"]
    ):
        raise AuditCheckpointRollbackError("advancing candidate must have newer timestamp")

    candidate = validate_checkpoint_envelope(
        candidate_checkpoint, authority=authority, store_id=store_id
    )
    if any(candidate[key] != new[f"candidate_{key}"] for key in (
        "sequence", "head_hash", "checkpoint_id", "created_at", "legacy_entries"
    )):
        raise AuditCheckpointIntegrityError(
            "proposed candidate envelope does not match pinned candidate metadata"
        )
    return old, new, candidate


def validate_advancement_metadata(
    current: Any,
    proposed: Any,
    *,
    authority: str,
    store_id: str,
    candidate_checkpoint: Any,
) -> dict[str, Any]:
    """Validate monotonic metadata after an external trust store verifies both pins.

    This function deliberately does not inspect a local audit file. Callers
    must first authenticate the trusted floor independently and retrieve the
    exact candidate object version bound by that floor.
    """
    _, new, _ = _validate_advancement_metadata(
        current,
        proposed,
        authority=authority,
        store_id=store_id,
        candidate_checkpoint=candidate_checkpoint,
    )
    return new


def validate_advancement(
    current: Any,
    proposed: Any,
    *,
    authority: str,
    store_id: str,
    candidate_checkpoint: Any,
) -> dict[str, Any]:
    """Validate monotonic fields and verify both checkpoint pins against history."""
    old, new, candidate = _validate_advancement_metadata(
        current,
        proposed,
        authority=authority,
        store_id=store_id,
        candidate_checkpoint=candidate_checkpoint,
    )
    # Verify both old and new candidates against the local audit authority.
    # This prevents a metadata-only forward rebaseline/fork.
    checkpoint_integrity.verify_checkpoint(
        _anchor_floor_envelope(old), authority=authority, store_id=store_id
    )
    checkpoint_integrity.verify_checkpoint(
        _anchor_floor_envelope(new), authority=authority, store_id=store_id
    )
    checkpoint_integrity.verify_checkpoint(
        _anchor_candidate_envelope(old), authority=authority, store_id=store_id
    )
    checkpoint_integrity.verify_checkpoint(
        candidate, authority=authority, store_id=store_id
    )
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
    """Strict entry point: external anchor binding before existing policy."""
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
