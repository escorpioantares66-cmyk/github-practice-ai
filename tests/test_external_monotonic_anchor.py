import pytest

from stage2_sdk_ai import audit_checkpoint_integrity as checkpoint
from stage2_sdk_ai import external_monotonic_anchor as anchor

AUTH = checkpoint.SANDBOX_AUTHORITY
STORE = "sandbox-store-test"


def floor(sequence=3, created=100.0, head=None, checkpoint_id="a" * 32):
    value = {
        "authority": AUTH,
        "store_id": STORE,
        "sequence": sequence,
        "head_hash": head or (str(sequence % 10) * 64),
        "legacy_entries": 0,
        "created_at": created,
        "checkpoint_id": checkpoint_id,
    }
    value.update(candidate_pin(
        sequence, created, head or (str(sequence % 10) * 64), checkpoint_id
    ))
    return value


def candidate_envelope(a):
    return {
        "format_version": checkpoint.CHECKPOINT_FORMAT_VERSION,
        "authority": AUTH,
        "store_id": STORE,
        "sequence": a["candidate_sequence"],
        "head_hash": a["candidate_head_hash"],
        "legacy_entries": 0,
        "created_at": a["candidate_created_at"],
        "checkpoint_id": a["candidate_checkpoint_id"],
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


def test_anchor_generation_must_advance_exactly_one(monkeypatch):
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


def test_anchor_advancement_rejects_sequence_rollback_and_same_sequence_fork(monkeypatch):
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


def test_anchor_advance_rejects_timestamp_regression(monkeypatch):
    current = anchored(floor(created=100.0))
    proposed = anchor.build_anchor(
        floor(sequence=4, created=99.0, checkpoint_id="c" * 32),
        authority=AUTH, store_id=STORE, generation=2,
    )
    with pytest.raises(checkpoint.AuditCheckpointRollbackError):
        anchor.validate_advancement(
            current, proposed, authority=AUTH, store_id=STORE
        )


def test_same_sequence_anchor_cannot_refresh_checkpoint_timestamp(monkeypatch):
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

def candidate_pin(sequence=3, created=100.0, head=None, checkpoint_id="b" * 32, version="version-1"):
    return {
        "candidate_version_id": version,
        "candidate_checkpoint_id": checkpoint_id,
        "candidate_sequence": sequence,
        "candidate_head_hash": head or (str(sequence % 10) * 64),
        "candidate_created_at": created,
    }


def pinned_floor(sequence=3, created=100.0, head=None, checkpoint_id="a" * 32,
                 candidate_sequence=None, candidate_created=None, candidate_head=None,
                 candidate_checkpoint_id="b" * 32, version="version-1"):
    f = floor(sequence, created, head, checkpoint_id)
    f.update(candidate_pin(
        sequence if candidate_sequence is None else candidate_sequence,
        created if candidate_created is None else candidate_created,
        candidate_head,
        candidate_checkpoint_id,
        version,
    ))
    return f


def test_anchor_binds_candidate_checkpoint_identity():
    f = pinned_floor()
    a = anchor.build_anchor(f, authority=AUTH, store_id=STORE, generation=1)
    assert a["candidate_sequence"] == f["candidate_sequence"]
    assert a["candidate_head_hash"] == f["candidate_head_hash"]
    assert a["candidate_checkpoint_id"] == f["candidate_checkpoint_id"]
    assert a["candidate_created_at"] == f["candidate_created_at"]
    assert a["candidate_version_id"] == f["candidate_version_id"]


def test_advancement_rejects_candidate_sequence_regression(monkeypatch):
    current_floor = pinned_floor(candidate_sequence=5, candidate_created=101.0,
                                 candidate_checkpoint_id="c" * 32)
    current = anchor.build_anchor(current_floor, authority=AUTH, store_id=STORE, generation=1)
    regressed_floor = pinned_floor(sequence=3, created=102.0, candidate_sequence=4,
                                   candidate_created=102.0, candidate_checkpoint_id="d" * 32,
                                   version="version-2")
    proposed = anchor.build_anchor(regressed_floor, authority=AUTH, store_id=STORE, generation=2)
    with pytest.raises(checkpoint.AuditCheckpointRollbackError):
        anchor.validate_advancement(current, proposed, authority=AUTH, store_id=STORE)


def test_advancement_rejects_candidate_fork_at_same_sequence():
    current = anchor.build_anchor(
        pinned_floor(candidate_sequence=5, candidate_created=101.0, candidate_checkpoint_id="c" * 32),
        authority=AUTH, store_id=STORE, generation=1,
    )
    proposed = anchor.build_anchor(
        pinned_floor(sequence=3, created=102.0, candidate_sequence=5, candidate_created=102.0,
                      candidate_head="f" * 64, candidate_checkpoint_id="d" * 32,
                      version="version-2"),
        authority=AUTH, store_id=STORE, generation=2,
    )
    with pytest.raises(checkpoint.AuditCheckpointRollbackError):
        anchor.validate_advancement(current, proposed, authority=AUTH, store_id=STORE)


def test_advancement_requires_verified_candidate_history(monkeypatch):
    current = anchor.build_anchor(pinned_floor(), authority=AUTH, store_id=STORE, generation=1)
    proposed_floor = pinned_floor(sequence=4, created=101.0, candidate_sequence=4,
                                   candidate_created=101.0, candidate_checkpoint_id="c" * 32,
                                   version="version-2")
    proposed = anchor.build_anchor(proposed_floor, authority=AUTH, store_id=STORE, generation=2)
    with pytest.raises(checkpoint.AuditCheckpointIntegrityError):
        anchor.validate_advancement(
            current, proposed, authority=AUTH, store_id=STORE,
            candidate_checkpoint=None,
        )


def test_bootstrap_requires_complete_candidate_pin():
    from stage2_sdk_ai.dynamodb_monotonic_anchor import DynamoDBAnchorStore
    from stage2_sdk_ai.external_monotonic_anchor import MonotonicAnchorUnavailable
    class Client:
        def put_item(self, **kwargs):
            pytest.fail("bootstrap must reject incomplete candidate pin before persistence")
    floor_without_pin = floor()
    store = DynamoDBAnchorStore(Client(), table_name="anchor")
    with pytest.raises(MonotonicAnchorUnavailable):
        store.bootstrap(floor_without_pin, authority=AUTH, store_id=STORE,
                        candidate_checkpoint=None)
