import pytest

from stage2_sdk_ai import audit_checkpoint_integrity as checkpoint
from stage2_sdk_ai import external_monotonic_anchor as anchor

AUTH = checkpoint.SANDBOX_AUTHORITY
STORE = "sandbox-store-test"


def floor(sequence=3, created=100.0, head=None, checkpoint_id="a" * 32,
          candidate_sequence=None, candidate_created=None, candidate_head=None,
          candidate_checkpoint_id=None, version="version-1"):
    value = {
        "authority": AUTH,
        "store_id": STORE,
        "sequence": sequence,
        "head_hash": head or (str(sequence % 10) * 64),
        "legacy_entries": 0,
        "created_at": created,
        "checkpoint_id": checkpoint_id,
    }
    value.update({
        "candidate_version_id": version,
        "candidate_checkpoint_id": candidate_checkpoint_id or checkpoint_id,
        "candidate_sequence": sequence if candidate_sequence is None else candidate_sequence,
        "candidate_head_hash": candidate_head or value["head_hash"],
        "candidate_created_at": created if candidate_created is None else candidate_created,
        "candidate_legacy_entries": 0,
    })
    return value


def candidate_envelope(a):
    return {
        "format_version": checkpoint.CHECKPOINT_FORMAT_VERSION,
        "authority": AUTH,
        "store_id": STORE,
        "sequence": a["candidate_sequence"],
        "head_hash": a["candidate_head_hash"],
        "legacy_entries": a["candidate_legacy_entries"],
        "created_at": a["candidate_created_at"],
        "checkpoint_id": a["candidate_checkpoint_id"],
    }


def anchored(f):
    return anchor.build_anchor(f, authority=AUTH, store_id=STORE, generation=1)


def mock_history(monkeypatch):
    monkeypatch.setattr(checkpoint, "verify_checkpoint", lambda *a, **kw: {"valid": True})


def test_anchor_exactly_binds_floor_and_candidate_identity():
    f = floor()
    a = anchored(f)
    assert anchor.validate_floor_against_anchor(f, a, authority=AUTH, store_id=STORE) == f
    for altered in (
        dict(f, sequence=2),
        dict(f, head_hash="f" * 64),
        dict(f, checkpoint_id="b" * 32),
        dict(f, created_at=99.0),
        dict(f, candidate_version_id="version-old"),
        dict(f, candidate_sequence=2),
        dict(f, candidate_head_hash="f" * 64),
        dict(f, candidate_checkpoint_id="b" * 32),
        dict(f, candidate_created_at=99.0),
    ):
        with pytest.raises(checkpoint.AuditCheckpointRollbackError):
            anchor.validate_floor_against_anchor(altered, a, authority=AUTH, store_id=STORE)


def test_anchor_rejects_candidate_metadata_inconsistent_with_floor():
    inconsistent = anchor.build_anchor(floor(), authority=AUTH, store_id=STORE, generation=1)
    inconsistent["candidate_created_at"] = 99.0
    with pytest.raises(checkpoint.AuditCheckpointIntegrityError):
        anchor.validate_anchor(inconsistent, authority=AUTH, store_id=STORE)
    inconsistent = anchor.build_anchor(floor(), authority=AUTH, store_id=STORE, generation=1)
    inconsistent["candidate_head_hash"] = "f" * 64
    with pytest.raises(checkpoint.AuditCheckpointIntegrityError):
        anchor.validate_anchor(inconsistent, authority=AUTH, store_id=STORE)


def test_expanded_candidate_anchor_schema_requires_format_v2():
    a = anchored(floor())
    assert a["format_version"] == 3
    old_schema = dict(a, format_version=1)
    with pytest.raises(checkpoint.AuditCheckpointIntegrityError):
        anchor.validate_anchor(old_schema, authority=AUTH, store_id=STORE)


def test_anchor_rejects_missing_or_malformed_external_state():
    with pytest.raises(checkpoint.AuditCheckpointIntegrityError):
        anchor.validate_floor_against_anchor(floor(), None, authority=AUTH, store_id=STORE)
    invalid = dict(anchored(floor()), generation=0)
    with pytest.raises(checkpoint.AuditCheckpointIntegrityError):
        anchor.validate_floor_against_anchor(floor(), invalid, authority=AUTH, store_id=STORE)


def test_anchor_generation_must_advance_exactly_one(monkeypatch):
    mock_history(monkeypatch)
    current = anchored(floor())
    proposed_floor = floor(sequence=4, created=101.0, checkpoint_id="c" * 32,
                           candidate_checkpoint_id="c" * 32, version="version-2")
    proposed = anchor.build_anchor(proposed_floor, authority=AUTH, store_id=STORE, generation=2)
    assert anchor.validate_advancement(
        current, proposed, authority=AUTH, store_id=STORE,
        candidate_checkpoint=candidate_envelope(proposed),
    ) == proposed
    for bad_generation in (1, 3):
        bad = dict(proposed, generation=bad_generation)
        with pytest.raises(checkpoint.AuditCheckpointRollbackError):
            anchor.validate_advancement(
                current, bad, authority=AUTH, store_id=STORE,
                candidate_checkpoint=candidate_envelope(bad),
            )


def test_anchor_advancement_rejects_floor_rollback_and_fork():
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
                current, bad, authority=AUTH, store_id=STORE,
                candidate_checkpoint=candidate_envelope(bad),
            )


def test_anchor_advance_rejects_timestamp_regression():
    current = anchored(floor(created=100.0))
    proposed = anchor.build_anchor(
        floor(sequence=4, created=99.0, checkpoint_id="c" * 32),
        authority=AUTH, store_id=STORE, generation=2,
    )
    with pytest.raises(checkpoint.AuditCheckpointRollbackError):
        anchor.validate_advancement(
            current, proposed, authority=AUTH, store_id=STORE,
            candidate_checkpoint=candidate_envelope(proposed),
        )


def test_same_sequence_anchor_cannot_refresh_floor_timestamp():
    current = anchored(floor(created=100.0))
    proposed = anchor.build_anchor(
        floor(sequence=3, created=101.0, head="3" * 64, checkpoint_id="a" * 32),
        authority=AUTH, store_id=STORE, generation=2,
    )
    with pytest.raises(checkpoint.AuditCheckpointRollbackError):
        anchor.validate_advancement(
            current, proposed, authority=AUTH, store_id=STORE,
            candidate_checkpoint=candidate_envelope(proposed),
        )


def test_advancement_rejects_candidate_sequence_regression():
    current = anchored(floor(candidate_sequence=5, candidate_created=101.0,
                             candidate_checkpoint_id="c" * 32))
    proposed = anchor.build_anchor(
        floor(sequence=3, created=100.0, candidate_sequence=4, candidate_created=102.0,
              candidate_checkpoint_id="d" * 32, version="version-2"),
        authority=AUTH, store_id=STORE, generation=2,
    )
    with pytest.raises(checkpoint.AuditCheckpointRollbackError):
        anchor.validate_advancement(
            current, proposed, authority=AUTH, store_id=STORE,
            candidate_checkpoint=candidate_envelope(proposed),
        )


def test_advancement_rejects_candidate_fork_at_same_sequence():
    current = anchored(floor(candidate_sequence=5, candidate_created=101.0,
                             candidate_checkpoint_id="c" * 32))
    proposed = anchor.build_anchor(
        floor(sequence=3, created=100.0, candidate_sequence=5, candidate_created=102.0,
              candidate_head="f" * 64, candidate_checkpoint_id="d" * 32,
              version="version-2"),
        authority=AUTH, store_id=STORE, generation=2,
    )
    with pytest.raises(checkpoint.AuditCheckpointRollbackError):
        anchor.validate_advancement(
            current, proposed, authority=AUTH, store_id=STORE,
            candidate_checkpoint=candidate_envelope(proposed),
        )


def test_advancement_requires_candidate_checkpoint_and_history_proof(monkeypatch):
    current = anchored(floor())
    proposed = anchor.build_anchor(
        floor(sequence=4, created=101.0, checkpoint_id="c" * 32,
              candidate_checkpoint_id="c" * 32, version="version-2"),
        authority=AUTH, store_id=STORE, generation=2,
    )
    with pytest.raises(checkpoint.AuditCheckpointIntegrityError):
        anchor.validate_advancement(
            current, proposed, authority=AUTH, store_id=STORE,
            candidate_checkpoint=None,
        )
    mock_history(monkeypatch)
    with pytest.raises(checkpoint.AuditCheckpointIntegrityError):
        anchor.validate_advancement(
            current, proposed, authority=AUTH, store_id=STORE,
            candidate_checkpoint=dict(candidate_envelope(proposed), head_hash="f" * 64),
        )


def test_advancement_calls_history_verifier_for_old_and_new_candidate(monkeypatch):
    current = anchored(floor())
    proposed = anchor.build_anchor(
        floor(sequence=4, created=101.0, checkpoint_id="c" * 32,
              candidate_checkpoint_id="c" * 32, version="version-2"),
        authority=AUTH, store_id=STORE, generation=2,
    )
    calls = []
    monkeypatch.setattr(
        checkpoint, "verify_checkpoint",
        lambda cp, **kw: calls.append(cp) or {"valid": True},
    )
    anchor.validate_advancement(
        current, proposed, authority=AUTH, store_id=STORE,
        candidate_checkpoint=candidate_envelope(proposed),
    )
    assert len(calls) == 4



def test_anchor_rejects_candidate_pin_older_than_floor_or_invalid_timestamp():
    with pytest.raises(checkpoint.AuditCheckpointRollbackError):
        anchor.build_anchor(
            floor(candidate_sequence=2), authority=AUTH, store_id=STORE, generation=1
        )
    bad_timestamp = floor(candidate_created=float("nan"))
    with pytest.raises(checkpoint.AuditCheckpointIntegrityError):
        anchor.build_anchor(bad_timestamp, authority=AUTH, store_id=STORE, generation=1)


def test_bootstrap_requires_complete_candidate_pin():
    from stage2_sdk_ai.dynamodb_monotonic_anchor import (
        DynamoDBAnchorBootstrapper,
        DynamoDBAnchorStore,
    )
    from stage2_sdk_ai.external_monotonic_anchor import MonotonicAnchorUnavailable

    class Client:
        def put_item(self, **kwargs):
            pytest.fail("bootstrap must reject incomplete candidate pin before persistence")

    client = Client()
    store = DynamoDBAnchorStore(client, table_name="anchor")
    assert not hasattr(store, "bootstrap")
    with pytest.raises(MonotonicAnchorUnavailable):
        DynamoDBAnchorBootstrapper(client, table_name="anchor").bootstrap(
            {"authority": AUTH, "store_id": STORE, "sequence": 0, "head_hash": "0" * 64,
             "legacy_entries": 0, "created_at": 100.0, "checkpoint_id": "a" * 32},
            authority=AUTH, store_id=STORE, candidate_checkpoint=None,
        )


def test_main_authority_anchor_preserves_nonzero_legacy_history_metadata(monkeypatch):
    main_authority = checkpoint.MAIN_AUTHORITY
    main_store = "main-store-legacy-regression"
    main_floor = {
        "authority": main_authority,
        "store_id": main_store,
        "sequence": 12,
        "head_hash": "1" * 64,
        "legacy_entries": 7,
        "created_at": 200.0,
        "checkpoint_id": "a" * 32,
        "candidate_version_id": "s3-version-12",
        "candidate_sequence": 12,
        "candidate_head_hash": "1" * 64,
        "candidate_checkpoint_id": "b" * 32,
        "candidate_created_at": 201.0,
        "candidate_legacy_entries": 7,
    }
    candidate = {
        "format_version": checkpoint.CHECKPOINT_FORMAT_VERSION,
        "authority": main_authority,
        "store_id": main_store,
        "sequence": 12,
        "head_hash": "1" * 64,
        "legacy_entries": 7,
        "created_at": 201.0,
        "checkpoint_id": "b" * 32,
    }
    calls = []
    monkeypatch.setattr(
        checkpoint, "verify_checkpoint",
        lambda envelope, **kwargs: calls.append(dict(envelope)) or {"valid": True},
    )

    built = anchor.build_anchor(
        main_floor, authority=main_authority, store_id=main_store, generation=1
    )
    assert built["format_version"] == 3
    assert built["floor_legacy_entries"] == 7
    assert built["candidate_legacy_entries"] == 7
    assert anchor.validate_anchor(
        built, authority=main_authority, store_id=main_store
    ) == built
    assert anchor._anchor_floor_envelope(built)["legacy_entries"] == 7
    assert anchor._anchor_candidate_envelope(built)["legacy_entries"] == 7
    assert anchor.verify_candidate_bundle(
        main_floor, candidate, authority=main_authority, store_id=main_store
    ) == candidate
    assert calls and all(item["legacy_entries"] == 7 for item in calls)


def test_main_candidate_pin_rejects_legacy_metadata_substitution():
    main_authority = checkpoint.MAIN_AUTHORITY
    main_store = "main-store-legacy-pin"
    trusted_floor = {
        "authority": main_authority,
        "store_id": main_store,
        "sequence": 12,
        "head_hash": "1" * 64,
        "legacy_entries": 7,
        "created_at": 200.0,
        "checkpoint_id": "a" * 32,
        "candidate_version_id": "s3-version-12",
        "candidate_sequence": 12,
        "candidate_head_hash": "1" * 64,
        "candidate_checkpoint_id": "b" * 32,
        "candidate_created_at": 201.0,
        "candidate_legacy_entries": 7,
    }
    substituted = {
        "format_version": checkpoint.CHECKPOINT_FORMAT_VERSION,
        "authority": main_authority,
        "store_id": main_store,
        "sequence": 12,
        "head_hash": "1" * 64,
        "legacy_entries": 6,
        "created_at": 201.0,
        "checkpoint_id": "b" * 32,
    }
    with pytest.raises(checkpoint.AuditCheckpointRollbackError):
        checkpoint.verify_checkpoint_with_policy(
            substituted,
            authority=main_authority,
            store_id=main_store,
            trusted_floor=trusted_floor,
            now=202.0,
            max_age_seconds=60.0,
            max_unanchored_suffix=10,
            candidate_version_id="s3-version-12",
        )
