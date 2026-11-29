import json

import pytest

from stage2_sdk_ai import audit_checkpoint_integrity as checkpoint\nfrom stage2_sdk_ai.dynamodb_monotonic_anchor import DynamoDBAnchorStore
from stage2_sdk_ai.external_monotonic_anchor import (
    MonotonicAnchorUnavailable,
    build_anchor,
)

AUTH = "sandbox"
STORE = "test-store"


class FakeDynamo:
    def __init__(self):
        self.item = None
        self.calls = []

    def get_item(self, **kwargs):
        self.calls.append(("get", kwargs))
        if self.item is None:
            return {}
        return {"Item": self.item}

    def put_item(self, **kwargs):
        self.calls.append(("put", kwargs))
        condition = kwargs.get("ConditionExpression")
        if condition == "attribute_not_exists(store_id)" and self.item is not None:
            raise RuntimeError("conditional check failed")
        if condition == "generation = :expected AND anchor_json = :current_anchor":
            values = kwargs["ExpressionAttributeValues"]
            expected = values.get(":expected", {}).get("N")
            expected_anchor = values.get(":current_anchor", {}).get("S")
            if (
                self.item is None
                or self.item["generation"]["N"] != expected
                or self.item["anchor_json"]["S"] != expected_anchor
            ):
                raise RuntimeError("conditional check failed")
        self.item = kwargs["Item"]


def make_floor(sequence=0, created=100.0, checkpoint_id="a" * 32):
    return {
        "authority": AUTH,
        "store_id": STORE,
        "sequence": sequence,
        "head_hash": "0" * 64 if sequence == 0 else "1" * 64,
        "legacy_entries": 0,
        "created_at": created,
        "checkpoint_id": checkpoint_id,
        "candidate_version_id": "candidate-version-test",
        "candidate_checkpoint_id": checkpoint_id,
        "candidate_sequence": sequence,
        "candidate_head_hash": "0" * 64 if sequence == 0 else "1" * 64,
        "candidate_created_at": created,
    }



def candidate_envelope(f):
    return {
        "format_version": checkpoint.CHECKPOINT_FORMAT_VERSION,
        "authority": AUTH,
        "store_id": STORE,
        "sequence": f["candidate_sequence"],
        "head_hash": f["candidate_head_hash"],
        "legacy_entries": 0,
        "created_at": f["candidate_created_at"],
        "checkpoint_id": f["candidate_checkpoint_id"],
    }


def mock_history(monkeypatch):
    monkeypatch.setattr(checkpoint, "verify_checkpoint", lambda *a, **kw: {"valid": True})


def test_dynamodb_anchor_read_is_strong_and_validates_generation():
    client = FakeDynamo()
    anchor = build_anchor(make_floor(), authority=AUTH, store_id=STORE, generation=1)
    client.item = {
        "store_id": {"S": STORE},
        "generation": {"N": "1"},
        "anchor_json": {"S": json.dumps(anchor)},
    }
    store = DynamoDBAnchorStore(client, table_name="external-anchor-table")
    assert store.read(store_id=STORE) == anchor
    assert client.calls[0][1]["ConsistentRead"] is True


def test_bootstrap_is_once_only_and_does_not_overwrite(monkeypatch):\n    mock_history(monkeypatch)
    client = FakeDynamo()
    store = DynamoDBAnchorStore(client, table_name="external-anchor-table")
    initial = store.bootstrap(make_floor(), authority=AUTH, store_id=STORE, candidate_checkpoint=candidate_envelope(make_floor()))
    assert initial["generation"] == 1
    with pytest.raises(MonotonicAnchorUnavailable):
        store.bootstrap(make_floor(sequence=2), authority=AUTH, store_id=STORE, candidate_checkpoint=candidate_envelope(make_floor(sequence=2)))
    assert client.item["generation"]["N"] == "1"


def test_advance_uses_generation_cas_and_rejects_stale_writer(monkeypatch):\n    mock_history(monkeypatch)
    client = FakeDynamo()
    store = DynamoDBAnchorStore(client, table_name="external-anchor-table")
    current = store.bootstrap(make_floor(), authority=AUTH, store_id=STORE, candidate_checkpoint=candidate_envelope(make_floor()))
    next_floor = make_floor(sequence=1, created=101.0, checkpoint_id="b" * 32)
    next_anchor = store.advance(current, next_floor, authority=AUTH, store_id=STORE, candidate_checkpoint=candidate_envelope(next_floor))
    assert next_anchor["generation"] == 2
    with pytest.raises(MonotonicAnchorUnavailable):
        store.advance(current, make_floor(sequence=2, created=102.0, checkpoint_id="c" * 32),
                      authority=AUTH, store_id=STORE)
    assert client.item["generation"]["N"] == "2"


def test_advance_rejects_same_generation_but_tampered_anchor_payload(monkeypatch):\n    mock_history(monkeypatch)
    client = FakeDynamo()
    store = DynamoDBAnchorStore(client, table_name="external-anchor-table")
    current = store.bootstrap(make_floor(), authority=AUTH, store_id=STORE, candidate_checkpoint=candidate_envelope(make_floor()))
    tampered = dict(current, floor_head_hash="f" * 64)
    client.item["anchor_json"]["S"] = json.dumps(tampered)
    with pytest.raises(MonotonicAnchorUnavailable):
        store.advance(
            current,
            make_floor(sequence=1, created=101.0, checkpoint_id="b" * 32),
            authority=AUTH,
            store_id=STORE,
        )


def test_anchor_read_fails_closed_when_item_missing():
    store = DynamoDBAnchorStore(FakeDynamo(), table_name="external-anchor-table")
    with pytest.raises(MonotonicAnchorUnavailable):
        store.read(store_id=STORE)
