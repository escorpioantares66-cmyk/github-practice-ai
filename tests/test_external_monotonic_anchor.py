import pytest

from stage2_sdk_ai import audit_checkpoint_integrity as checkpoint
from stage2_sdk_ai import external_monotonic_anchor as anchor

AUTH = checkpoint.SANDBOX_AUTHORITY
STORE = "sandbox-store-test"


def floor(sequence=3, created=100.0, head=None, checkpoint_id="a" * 32):
    return {
        "authority": AUTH,
        "store_id": STORE,
        "sequence": sequence,
        "head_hash": head or (str(sequence % 10) * 64),
        "legacy_entries": 0,
        "created_at": created,
        "checkpoint_id": checkpoint_id,
    }


def anchored(f):
    return anchor.build_anchor(f, authority=AUTH, store_id=STORE, generation=1)


def test_anchor_exactly_binds_floor_identity():
    f = floor()
    a = anchored(f)
    assert anchor.validate_floor_against_anchor(f, a, authority=AUTH, store_id=STORE) == f
    for altered in (
        dict(f, sequence=2),
        dict(f, head_hash="f" * 64),
        dict(f, checkpoint_id="b" * 32),
        dict(f, created_at=99.0),
    ):
        with pytest.raises(checkpoint.AuditCheckpointRollbackError):
            anchor.validate_floor_against_anchor(
                altered, a, authority=AUTH, store_id=STORE
            )


def test_anchor_rejects_missing_or_malformed_external_state():
    with pytest.raises(checkpoint.AuditCheckpointIntegrityError):
        anchor.validate_floor_against_anchor(
            floor(), None, authority=AUTH, store_id=STORE
        )
    invalid = dict(anchored(floor()), generation=0)
    with pytest.raises(checkpoint.AuditCheckpointIntegrityError):
        anchor.validate_floor_against_anchor(
            floor(), invalid, authority=AUTH, store_id=STORE
        )


def test_anchor_generation_must_advance_exactly_one():
    current = anchored(floor())
    proposed = anchor.build_anchor(
        floor(sequence=4, created=101.0, checkpoint_id="c" * 32),
        authority=AUTH, store_id=STORE, generation=2,
    )
    assert anchor.validate_advancement(
        current, proposed, authority=AUTH, store_id=STORE
    ) == proposed
    for bad_generation in (1, 3):
        bad = dict(proposed, generation=bad_generation)
        with pytest.raises(checkpoint.AuditCheckpointRollbackError):
            anchor.validate_advancement(
                current, bad, authority=AUTH, store_id=STORE
            )


def test_anchor_advancement_rejects_sequence_rollback_and_same_sequence_fork():
    current = anchored(floor())
    rollback = anchor.build_anchor(
        floor(sequence=2, created=101.0, checkpoint_id="c" * 32),
        authority=AUTH, store_id=STORE, generation=2,
    )
    fork = anchor.build_anchor(
        floor(sequence=3, created=101.0, head="f" * 64, checkpoint_id="c" * 32),
        authority=AUTH, store_id=STORE, generation=2,
    )
    for bad in (rollback, fork):
        with pytest.raises(checkpoint.AuditCheckpointRollbackError):
            anchor.validate_advancement(
                current, bad, authority=AUTH, store_id=STORE
            )


def test_anchor_advance_rejects_timestamp_regression():
    current = anchored(floor(created=100.0))
    proposed = anchor.build_anchor(
        floor(sequence=4, created=99.0, checkpoint_id="c" * 32),
        authority=AUTH, store_id=STORE, generation=2,
    )
    with pytest.raises(checkpoint.AuditCheckpointRollbackError):
        anchor.validate_advancement(
            current, proposed, authority=AUTH, store_id=STORE
        )


def test_same_sequence_anchor_cannot_refresh_checkpoint_timestamp():
    current = anchored(floor(created=100.0))
    proposed = anchor.build_anchor(
        floor(sequence=3, created=101.0, head="3" * 64, checkpoint_id="a" * 32),
        authority=AUTH, store_id=STORE, generation=2,
    )
    with pytest.raises(checkpoint.AuditCheckpointRollbackError):
        anchor.validate_advancement(
            current, proposed, authority=AUTH, store_id=STORE
        )


def test_anchor_requires_candidate_version_pin_match_when_present():
    f = floor()
    f.update({
        "candidate_version_id": "s3-version-7",
        "candidate_checkpoint_id": "d" * 32,
        "candidate_sequence": 3,
        "candidate_head_hash": f["head_hash"],
        "candidate_created_at": 100.0,
    })
    a = anchored(f)
    assert anchor.validate_floor_against_anchor(f, a, authority=AUTH, store_id=STORE)
    changed = dict(f, candidate_version_id="older-version")
    with pytest.raises(checkpoint.AuditCheckpointRollbackError):
        anchor.validate_floor_against_anchor(changed, a, authority=AUTH, store_id=STORE)
