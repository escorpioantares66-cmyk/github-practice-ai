"""Test-first contract for the isolated F-03 custodian append protocol."""
import copy
from concurrent.futures import ThreadPoolExecutor

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from stage2_sdk_ai import custodian_append_protocol as protocol

STORE = "store-wp2"
AUTHORITY = "sandbox"
CREDENTIAL = "credential-A"


def key_pair():
    private = Ed25519PrivateKey.generate()
    return private, private.public_key()


def make_submission(transition_id, key, **body_overrides):
    body = {
        "schema_version": 1,
        "store_id": STORE,
        "authority": AUTHORITY,
        "action": "approval_requested",
        "approval_id": "approval-" + transition_id,
        "actor": "requester",
        "scope_sha256": "a" * 64,
        "details": {"transition": transition_id},
    }
    body.update(body_overrides)
    return protocol.EventSubmission(transition_id, key, body)


@pytest.fixture
def custodian():
    private, public = key_pair()
    store = protocol.InMemoryCustodianStore()
    principals = {CREDENTIAL: protocol.Principal("workload:approval-api", "producer-key-1")}

    def authenticate(credential):
        if credential not in principals:
            raise protocol.AuthenticationError("invalid credential")
        return principals[credential]

    def authorize(principal, store_id, authority, submissions):
        if principal.producer_identity != "workload:approval-api":
            raise protocol.AuthorizationError("not permitted")

    service = protocol.CustodianAppendProtocol(
        store=store,
        authenticate=authenticate,
        authorize=authorize,
        signer=protocol.Ed25519ReceiptSigner("custodian-key-1", private),
        clock=lambda: 1_700_000_123,
    )
    return service, store, {"custodian-key-1": public}


def append(service, *submissions, credential=CREDENTIAL):
    return service.append(STORE, AUTHORITY, submissions, credential=credential)


def test_first_append_genesis_sequence_and_signed_receipt(custodian):
    service, store, keys = custodian
    receipt = append(service, make_submission("transition-1", "idem-1"))
    events = store.read_events(STORE, AUTHORITY)
    assert len(events) == 1
    assert events[0]["seq"] == 1
    assert events[0]["previous_hash"] == "0" * 64
    assert events[0]["producer_identity"] == "workload:approval-api"
    assert events[0]["producer_key_id"] == "producer-key-1"
    assert events[0]["event_time"] == 1_700_000_123
    assert protocol.verify_receipt(
        receipt, keys, expected_store_id=STORE, expected_authority=AUTHORITY
    )
    claims = receipt["claims"]
    assert claims["seq_start"] == claims["seq_end"] == 1
    assert claims["event_count"] == 1
    assert claims["previous_hash"] == "0" * 64
    assert claims["head_hash"] == events[0]["hash"]
    assert claims["commit_outcome"] == "atomic_commit_reference"


def test_batch_commit_assigns_contiguous_chain_and_single_receipt(custodian):
    service, store, keys = custodian
    receipt = append(
        service,
        make_submission("t1", "k1"),
        make_submission("t2", "k2"),
        make_submission("t3", "k3"),
    )
    events = store.read_events(STORE, AUTHORITY)
    assert [e["seq"] for e in events] == [1, 2, 3]
    assert [e["previous_hash"] for e in events] == ["0" * 64, events[0]["hash"], events[1]["hash"]]
    assert receipt["claims"]["event_count"] == 3
    assert receipt["claims"]["seq_start"] == 1
    assert receipt["claims"]["seq_end"] == 3
    assert protocol.verify_receipt(receipt, keys)


def test_exact_replay_returns_original_receipt_without_second_append(custodian):
    service, store, _ = custodian
    submission = make_submission("t-replay", "key-replay")
    first = append(service, submission)
    replay = append(service, submission)
    assert first == replay
    assert len(store.read_events(STORE, AUTHORITY)) == 1


def test_idempotency_conflict_same_key_different_body_rejected(custodian):
    service, store, _ = custodian
    append(service, make_submission("t1", "same-key"))
    conflicting = make_submission("t1", "same-key", details={"changed": True})
    with pytest.raises(protocol.IdempotencyConflict):
        append(service, conflicting)
    assert len(store.read_events(STORE, AUTHORITY)) == 1


def test_idempotency_key_reuse_with_different_transition_rejected(custodian):
    service, store, _ = custodian
    append(service, make_submission("transition-A", "shared-key"))
    with pytest.raises(protocol.IdempotencyConflict):
        append(service, make_submission("transition-B", "shared-key"))
    assert len(store.read_events(STORE, AUTHORITY)) == 1


def test_mixed_replay_and_new_submission_is_rejected_atomically(custodian):
    service, store, _ = custodian
    old = make_submission("old", "old-key")
    append(service, old)
    with pytest.raises(protocol.IdempotencyConflict):
        append(service, old, make_submission("new", "new-key"))
    assert len(store.read_events(STORE, AUTHORITY)) == 1


def test_duplicate_keys_or_transition_ids_inside_batch_rejected(custodian):
    service, store, _ = custodian
    with pytest.raises(protocol.AppendProtocolError):
        append(service, make_submission("same", "k1"), make_submission("same", "k2"))
    with pytest.raises(protocol.AppendProtocolError):
        append(service, make_submission("t1", "same-key"), make_submission("t2", "same-key"))
    assert store.read_events(STORE, AUTHORITY) == []


def test_authentication_is_required(custodian):
    service, store, _ = custodian
    with pytest.raises(protocol.AuthenticationError):
        append(service, make_submission("t1", "k1"), credential="bad")
    assert store.read_events(STORE, AUTHORITY) == []


def test_authorization_is_required(custodian):
    service, store, _ = custodian
    def deny(principal, store_id, authority, submissions):
        raise protocol.AuthorizationError("denied")
    service.authorize = deny
    with pytest.raises(protocol.AuthorizationError):
        append(service, make_submission("t1", "k1"))
    assert store.read_events(STORE, AUTHORITY) == []


@pytest.mark.parametrize(
    "field",
    ["producer_identity", "producer_key_id", "seq", "previous_hash", "event_time", "hash"],
)
def test_caller_cannot_inject_sink_owned_fields(custodian, field):
    service, store, _ = custodian
    with pytest.raises(protocol.AppendProtocolError):
        append(service, make_submission("t1", "k1", **{field: "spoofed"}))
    assert store.read_events(STORE, AUTHORITY) == []


@pytest.mark.parametrize("field,value", [
    ("store_id", "other-store"),
    ("authority", "main"),
    ("schema_version", 99),
    ("action", ""),
    ("scope_sha256", "bad"),
    ("details", []),
])
def test_invalid_event_body_rejected(custodian, field, value):
    service, store, _ = custodian
    with pytest.raises(protocol.AppendProtocolError):
        append(service, make_submission("t1", "k1", **{field: value}))
    assert store.read_events(STORE, AUTHORITY) == []


def test_batch_limit_rejects_without_commit(custodian):
    service, store, _ = custodian
    service.max_batch_size = 2
    with pytest.raises(protocol.AppendProtocolError):
        append(service, *(make_submission(f"t{i}", f"k{i}") for i in range(3)))
    assert store.read_events(STORE, AUTHORITY) == []


def test_backend_commit_failure_leaves_no_partial_records(monkeypatch, custodian):
    service, store, _ = custodian
    original = store.commit_batch
    def fail(*args, **kwargs):
        raise protocol.StorageCommitError("simulated commit failure")
    monkeypatch.setattr(store, "commit_batch", fail)
    with pytest.raises(protocol.StorageCommitError):
        append(service, make_submission("t1", "k1"), make_submission("t2", "k2"))
    assert store.read_events(STORE, AUTHORITY) == []
    monkeypatch.setattr(store, "commit_batch", original)
    receipt = append(service, make_submission("t1", "k1"), make_submission("t2", "k2"))
    assert receipt["claims"]["seq_end"] == 2


def test_receipt_tampering_wrong_store_and_unknown_key_rejected(custodian):
    service, store, keys = custodian
    receipt = append(service, make_submission("t1", "k1"))
    altered = copy.deepcopy(receipt)
    altered["claims"]["event_count"] = 99
    assert not protocol.verify_receipt(altered, keys)
    assert not protocol.verify_receipt(receipt, keys, expected_store_id="wrong")
    assert not protocol.verify_receipt(receipt, {"other-key": keys["custodian-key-1"]})


def test_concurrent_appends_have_unique_contiguous_sequences(custodian):
    service, store, _ = custodian
    submissions = [make_submission(f"parallel-{i}", f"key-{i}") for i in range(16)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        receipts = list(pool.map(lambda item: append(service, item), submissions))
    events = store.read_events(STORE, AUTHORITY)
    assert sorted(e["seq"] for e in events) == list(range(1, 17))
    assert len({r["claims"]["receipt_id"] for r in receipts}) == 16
    ordered = sorted(events, key=lambda e: e["seq"])
    for previous, current in zip(ordered, ordered[1:]):
        assert current["previous_hash"] == previous["hash"]


def test_receipt_batch_digest_and_transition_binding(custodian):
    service, store, _ = custodian
    submissions = [make_submission("t1", "k1"), make_submission("t2", "k2")]
    receipt = append(service, *submissions)
    claims = receipt["claims"]
    assert claims["idempotency_keys"] == ["k1", "k2"]
    assert claims["transition_ids"] == ["t1", "t2"]
    assert len(claims["batch_digest"]) == 64
    assert claims["receipt_id"]


def test_idempotency_is_scoped_to_authenticated_producer(custodian):
    service, store, keys = custodian
    original = make_submission("same-transition", "same-key")
    original_receipt = append(service, original)

    def authenticate_second(credential):
        if credential == "credential-B":
            return protocol.Principal("workload:other-api", "producer-key-2")
        return service.authenticate(credential)

    def authorize_both(principal, store_id, authority, submissions):
        if principal.producer_identity not in {"workload:approval-api", "workload:other-api"}:
            raise protocol.AuthorizationError("not permitted")

    service.authenticate = authenticate_second
    service.authorize = authorize_both
    second = make_submission("same-transition", "same-key")
    second_receipt = append(service, second, credential="credential-B")
    assert second_receipt != original_receipt
    events = store.read_events(STORE, AUTHORITY)
    assert [event["producer_identity"] for event in events] == [
        "workload:approval-api", "workload:other-api"
    ]
    assert protocol.verify_receipt(second_receipt, keys)


def test_invalid_trusted_clock_prevents_commit(custodian):
    service, store, _ = custodian
    service.clock = lambda: -1
    with pytest.raises(protocol.AppendProtocolError, match="trusted clock"):
        append(service, make_submission("bad-time", "bad-time-key"))
    assert store.read_events(STORE, AUTHORITY) == []


def test_receipt_rejects_malformed_signature_encoding(custodian):
    service, store, keys = custodian
    receipt = append(service, make_submission("t1", "k1"))
    receipt["signature"] = "!"
    assert not protocol.verify_receipt(receipt, keys)


def test_partial_or_reordered_batch_replay_is_rejected(custodian):
    service, store, _ = custodian
    first = make_submission("batch-A", "batch-key-A")
    second = make_submission("batch-B", "batch-key-B")
    original_receipt = append(service, first, second)
    with pytest.raises(protocol.IdempotencyConflict):
        append(service, first)
    with pytest.raises(protocol.IdempotencyConflict):
        append(service, second, first)
    assert len(store.read_events(STORE, AUTHORITY)) == 2
    assert original_receipt["claims"]["event_count"] == 2


def test_same_producer_key_rotation_conflicts_with_exact_replay(custodian):
    service, store, _ = custodian
    original = make_submission("rotate-transition", "rotate-key")
    append(service, original)

    def authenticate_rotated(credential):
        if credential == "credential-B":
            return protocol.Principal("workload:approval-api", "producer-key-rotated")
        return service.authenticate(credential)

    service.authenticate = authenticate_rotated
    with pytest.raises(protocol.IdempotencyConflict):
        append(service, original, credential="credential-B")
    assert len(store.read_events(STORE, AUTHORITY)) == 1


def test_authorizer_enforces_store_and_event_class(custodian):
    service, store, _ = custodian

    def authorize_scoped(principal, store_id, authority, submissions):
        if store_id != STORE or any(\n            item.body["action"] != "approval_requested" for item in submissions\n        ):
            raise protocol.AuthorizationError("scope or event class denied")

    service.authorize = authorize_scoped
    wrong_store = make_submission("wrong-store", "wrong-store-key", store_id="other-store")
    with pytest.raises(protocol.AuthorizationError):
        service.append("other-store", AUTHORITY, (wrong_store,), credential=CREDENTIAL)
    forbidden = make_submission("forbidden", "forbidden-key", action="approval_revoked")
    with pytest.raises(protocol.AuthorizationError):
        append(service, forbidden)
    assert store.read_events(STORE, AUTHORITY) == []
