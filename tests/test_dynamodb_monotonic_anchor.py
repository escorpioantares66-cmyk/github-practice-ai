import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from stage2_sdk_ai import audit_checkpoint_integrity as checkpoint
from stage2_sdk_ai.dynamodb_monotonic_anchor import (
    DynamoDBAnchorBootstrapper,
    DynamoDBAnchorStore,
)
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
    head = "0" * 64 if sequence == 0 else "1" * 64
    return {
        "authority": AUTH,
        "store_id": STORE,
        "sequence": sequence,
        "head_hash": head,
        "legacy_entries": 0,
        "created_at": created,
        "checkpoint_id": checkpoint_id,
        "candidate_version_id": f"candidate-version-{sequence}",
        "candidate_checkpoint_id": checkpoint_id,
        "candidate_sequence": sequence,
        "candidate_head_hash": head,
        "candidate_created_at": created,
        "candidate_legacy_entries": 0,
    }


def candidate_envelope(f):
    return {
        "format_version": checkpoint.CHECKPOINT_FORMAT_VERSION,
        "authority": AUTH,
        "store_id": STORE,
        "sequence": f["candidate_sequence"],
        "head_hash": f["candidate_head_hash"],
        "legacy_entries": f["candidate_legacy_entries"],
        "created_at": f["candidate_created_at"],
        "checkpoint_id": f["candidate_checkpoint_id"],
    }


def mock_history(monkeypatch):
    monkeypatch.setattr(checkpoint, "verify_checkpoint", lambda *a, **kw: {"valid": True})


def test_runtime_anchor_store_has_no_bootstrap_capability():
    store = DynamoDBAnchorStore(FakeDynamo(), table_name="external-anchor-table")
    assert not hasattr(store, "bootstrap")


def test_bootstrapper_requires_explicit_bootstrap_client():
    with pytest.raises(MonotonicAnchorUnavailable, match="explicit bootstrap-authorized"):
        DynamoDBAnchorBootstrapper(None, table_name="external-anchor-table")


def test_dynamodb_anchor_read_is_strong_and_validates_generation():
    client = FakeDynamo()
    anchor = build_anchor(make_floor(), authority=AUTH, store_id=STORE, generation=1)
    client.item = {
        "store_id": {"S": STORE},
        "generation": {"N": "1"},
        "anchor_json": {"S": json.dumps(anchor)},
    }
    store = DynamoDBAnchorStore(client, table_name="external-anchor-table")
    bootstrapper = DynamoDBAnchorBootstrapper(client, table_name="external-anchor-table")
    assert store.read(store_id=STORE) == anchor
    assert client.calls[0][1]["ConsistentRead"] is True


def test_bootstrap_is_once_only_and_does_not_overwrite(monkeypatch):
    mock_history(monkeypatch)
    client = FakeDynamo()
    store = DynamoDBAnchorStore(client, table_name="external-anchor-table")
    bootstrapper = DynamoDBAnchorBootstrapper(client, table_name="external-anchor-table")
    initial_floor = make_floor()
    initial = bootstrapper.bootstrap(
        initial_floor, authority=AUTH, store_id=STORE,
        candidate_checkpoint=candidate_envelope(initial_floor),
    )
    assert initial["generation"] == 1
    later_floor = make_floor(sequence=2, created=102.0, checkpoint_id="c" * 32)
    with pytest.raises(MonotonicAnchorUnavailable):
        bootstrapper.bootstrap(
            later_floor, authority=AUTH, store_id=STORE,
            candidate_checkpoint=candidate_envelope(later_floor),
        )
    assert client.item["generation"]["N"] == "1"


def test_advance_requires_configured_atomic_intent_and_proof_authorities(monkeypatch):
    mock_history(monkeypatch)
    client = FakeDynamo()
    store = DynamoDBAnchorStore(client, table_name="external-anchor-table")
    bootstrapper = DynamoDBAnchorBootstrapper(client, table_name="external-anchor-table")
    floor = make_floor()
    current = bootstrapper.bootstrap(
        floor, authority=AUTH, store_id=STORE,
        candidate_checkpoint=candidate_envelope(floor),
    )
    next_floor = make_floor(sequence=1, created=101.0, checkpoint_id="b" * 32)
    with pytest.raises(MonotonicAnchorUnavailable, match="publication-intent broker"):
        store.advance(
            current, next_floor, authority=AUTH, store_id=STORE,
            candidate_checkpoint=candidate_envelope(next_floor),
            intent_id="publish-1",
            transition_proof_factory=lambda reservation: {},
        )
    assert client.item["generation"]["N"] == "1"



def test_advance_rejects_same_generation_but_tampered_anchor_payload(monkeypatch):
    mock_history(monkeypatch)
    client = FakeDynamo()
    store = DynamoDBAnchorStore(client, table_name="external-anchor-table")
    bootstrapper = DynamoDBAnchorBootstrapper(client, table_name="external-anchor-table")
    initial_floor = make_floor()
    current = bootstrapper.bootstrap(
        initial_floor, authority=AUTH, store_id=STORE,
        candidate_checkpoint=candidate_envelope(initial_floor),
    )
    tampered = dict(current, floor_head_hash="f" * 64)
    client.item["anchor_json"]["S"] = json.dumps(tampered)
    new_floor = make_floor(sequence=1, created=101.0, checkpoint_id="b" * 32)
    with pytest.raises(MonotonicAnchorUnavailable):
        store.advance(
            current, new_floor, authority=AUTH, store_id=STORE,
            candidate_checkpoint=candidate_envelope(new_floor),
        )


def test_bootstrap_rejects_incomplete_candidate_pin_before_write():
    class Client:
        def put_item(self, **kwargs):
            pytest.fail("bootstrap must reject incomplete candidate pin before persistence")

    bootstrapper = DynamoDBAnchorBootstrapper(Client(), table_name="anchor")
    floor_without_pin = {
        "authority": AUTH, "store_id": STORE, "sequence": 0, "head_hash": "0" * 64,
        "legacy_entries": 0, "created_at": 100.0, "checkpoint_id": "a" * 32,
    }
    with pytest.raises(MonotonicAnchorUnavailable):
        bootstrapper.bootstrap(
            floor_without_pin, authority=AUTH, store_id=STORE, candidate_checkpoint=None,
        )


def test_bootstrap_rejects_candidate_envelope_mismatch_before_write(monkeypatch):
    mock_history(monkeypatch)
    class Client:
        def put_item(self, **kwargs):
            pytest.fail("mismatched candidate must not be persisted")

    bootstrapper = DynamoDBAnchorBootstrapper(Client(), table_name="anchor")
    f = make_floor()
    mismatched = dict(candidate_envelope(f), head_hash="f" * 64)
    with pytest.raises(checkpoint.AuditCheckpointIntegrityError):
        bootstrapper.bootstrap(f, authority=AUTH, store_id=STORE, candidate_checkpoint=mismatched)


def test_anchor_read_fails_closed_when_item_missing():
    store = DynamoDBAnchorStore(FakeDynamo(), table_name="external-anchor-table")
    with pytest.raises(MonotonicAnchorUnavailable):
        store.read(store_id=STORE)



def test_v2_anchor_is_preserved_while_v3_bootstraps_in_new_namespace(monkeypatch):
    """Migration must create a new v3 trust namespace, never reset the v2 row."""
    mock_history(monkeypatch)
    legacy_client = FakeDynamo()
    legacy_client.item = {
        "store_id": {"S": STORE},
        "generation": {"N": "7"},
        "anchor_json": {"S": json.dumps({
            "format_version": 2, "authority": AUTH, "store_id": STORE,
            "generation": 7, "floor_sequence": 4,
            "floor_head_hash": "4" * 64, "floor_checkpoint_id": "d" * 32,
            "floor_created_at": 104.0, "candidate_version_id": "legacy-version",
            "candidate_sequence": 4, "candidate_head_hash": "4" * 64,
            "candidate_checkpoint_id": "d" * 32, "candidate_created_at": 104.0,
        })},
    }
    preserved = json.loads(legacy_client.item["anchor_json"]["S"])
    legacy_generation = legacy_client.item["generation"]["N"]

    # The legacy namespace must not be overwritten by either bootstrap or advance.
    legacy_store = DynamoDBAnchorStore(legacy_client, table_name="legacy-v2-anchor-table")
    legacy_bootstrapper = DynamoDBAnchorBootstrapper(legacy_client, table_name="legacy-v2-anchor-table")
    floor = make_floor()
    with pytest.raises(MonotonicAnchorUnavailable):
        legacy_bootstrapper.bootstrap(
            floor, authority=AUTH, store_id=STORE,
            candidate_checkpoint=candidate_envelope(floor),
        )
    with pytest.raises(checkpoint.AuditCheckpointIntegrityError):
        legacy_store.advance(
            preserved, floor, authority=AUTH, store_id=STORE,
            candidate_checkpoint=candidate_envelope(floor),
        )
    assert json.loads(legacy_client.item["anchor_json"]["S"]) == preserved
    assert legacy_client.item["generation"]["N"] == legacy_generation

    # A distinct namespace represents the operator-reviewed v3 cutover.
    v3_client = FakeDynamo()
    v3_bootstrapper = DynamoDBAnchorBootstrapper(v3_client, table_name="new-v3-anchor-table")
    migrated = v3_bootstrapper.bootstrap(
        floor, authority=AUTH, store_id=STORE,
        candidate_checkpoint=candidate_envelope(floor),
    )

    assert migrated["format_version"] == 3
    assert migrated["generation"] == 1
    assert json.loads(legacy_client.item["anchor_json"]["S"]) == preserved
    assert legacy_client.item["generation"]["N"] == legacy_generation
    assert v3_client.item["generation"]["N"] == "1"


def test_unconditional_publisher_put_can_bypass_application_cas():
    """Document the AWS IAM trust boundary: PutItem credentials can bypass wrapper CAS."""
    client = FakeDynamo()
    store = DynamoDBAnchorStore(client, table_name="external-anchor-table")
    first = build_anchor(make_floor(), authority=AUTH, store_id=STORE, generation=1)
    client.put_item(
        TableName=store.table_name,
        Item={
            "store_id": {"S": STORE}, "generation": {"N": "1"},
            "anchor_json": {"S": json.dumps(first, sort_keys=True, separators=(",", ":"))},
        },
        ConditionExpression="attribute_not_exists(store_id)",
    )
    forged = dict(first, generation=0, floor_head_hash="f" * 64)
    # The fake mirrors DynamoDB PutItem semantics: without a condition, replacement succeeds.
    client.put_item(
        TableName=store.table_name,
        Item={
            "store_id": {"S": STORE}, "generation": {"N": "0"},
            "anchor_json": {"S": json.dumps(forged, sort_keys=True, separators=(",", ":"))},
        },
    )
    assert json.loads(client.item["anchor_json"]["S"]) == forged



class AtomicRaceDynamo(FakeDynamo):
    """Thread-safe conditional-write model with a barrier for competing reads."""

    def __init__(self):
        super().__init__()
        self.lock = threading.Lock()
        self.read_barrier = None

    def get_item(self, **kwargs):
        with self.lock:
            response = {} if self.item is None else {"Item": dict(self.item)}
            barrier = self.read_barrier
        if barrier is not None:
            barrier.wait(timeout=5)
        return response

    def put_item(self, **kwargs):
        with self.lock:
            return super().put_item(**kwargs)


def test_two_concurrent_bootstraps_only_one_wins_atomically(monkeypatch):
    mock_history(monkeypatch)
    client = AtomicRaceDynamo()
    client.read_barrier = threading.Barrier(2)
    bootstrapper = DynamoDBAnchorBootstrapper(client, table_name="external-anchor-table")
    floor = make_floor()

    def publish():
        try:
            return bootstrapper.bootstrap(
                floor, authority=AUTH, store_id=STORE,
                candidate_checkpoint=candidate_envelope(floor),
            )
        except MonotonicAnchorUnavailable:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: publish(), range(2)))

    assert sum(result is not None for result in results) == 1
    assert client.item["generation"]["N"] == "1"


def test_direct_advancement_is_disabled_without_atomic_intent_adapter(monkeypatch):
    mock_history(monkeypatch)
    client = AtomicRaceDynamo()
    store = DynamoDBAnchorStore(client, table_name="external-anchor-table")
    bootstrapper = DynamoDBAnchorBootstrapper(client, table_name="external-anchor-table")
    floor = make_floor()
    current = bootstrapper.bootstrap(
        floor, authority=AUTH, store_id=STORE,
        candidate_checkpoint=candidate_envelope(floor),
    )
    next_floor = make_floor(sequence=1, created=101.0, checkpoint_id="b" * 32)
    with pytest.raises(MonotonicAnchorUnavailable):
        store.advance(
            current, next_floor, authority=AUTH, store_id=STORE,
            candidate_checkpoint=candidate_envelope(next_floor),
        )
    assert client.item["generation"]["N"] == "1"
