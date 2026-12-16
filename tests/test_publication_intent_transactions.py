"""Test-first coverage for atomic publication-intent fencing."""
from __future__ import annotations

import copy
import hashlib
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from stage2_sdk_ai.publication_intent_broker import dispatch_broker_request
from stage2_sdk_ai.publication_intent_security import CertificateScopeRegistry
from stage2_sdk_ai.publication_intent_transactions import (
    IntentConflict,
    IntentTransactionAdapter,
    IntentUnavailable,
)


def _scopes():
    return CertificateScopeRegistry({"c" * 64: frozenset({("sandbox", "s1")})})


class DeterministicDynamo:
    """Lock-serialized transaction model with no network/AWS calls."""
    def __init__(self):
        self.lock = threading.RLock()
        self.items = {}
        self.transactions = []
        self.fail_next_transaction = False
        self.fail_after_transaction = False

    def get_item(self, *, TableName, Key, ConsistentRead=False):
        assert ConsistentRead is True
        with self.lock:
            key = tuple((k, v["S"]) for k, v in sorted(Key.items()))
            item = self.items.get((TableName, key))
            return {"Item": copy.deepcopy(item)} if item else {}

    def put_item(self, *, TableName, Item, ConditionExpression=None):
        with self.lock:
            key = tuple((k, v["S"]) for k, v in sorted(
                {k: Item[k] for k in ("store_id", "intent_id") if k in Item}.items()
            ))
            if ConditionExpression and "attribute_not_exists" in ConditionExpression:
                if (TableName, key) in self.items:
                    raise IntentConflict("conditional put conflict")
            self.items[(TableName, key)] = copy.deepcopy(Item)
            return {"ResponseMetadata": {"HTTPStatusCode": 200}}

    def transact_write_items(self, *, TransactItems, ClientRequestToken=None):
        with self.lock:
            if self.fail_next_transaction:
                self.fail_next_transaction = False
                raise RuntimeError("injected transaction outage")
            staged = []
            for action in TransactItems:
                op, spec = next(iter(action.items()))
                table = spec["TableName"]
                item = spec.get("Item") or spec.get("Key")
                key = tuple((k, v["S"]) for k, v in sorted(
                    {k: item[k] for k in ("store_id", "intent_id") if k in item}.items()
                ))
                old = self.items.get((table, key))
                cond = spec.get("ConditionExpression", "")
                values = spec.get("ExpressionAttributeValues", {})
                names = spec.get("ExpressionAttributeNames", {})
                if "attribute_not_exists" in cond and old is not None:
                    raise IntentConflict("conditional transaction conflict")
                if "#status = :open" in cond and (old is None or old.get(names.get("#status", "status")) != values[":open"]):  # noqa: E501
                    raise IntentConflict("intent is not open")
                if "#status = :terminal" in cond and (old is None or old.get(names.get("#status", "status")) != values[":terminal"]):  # noqa: E501
                    raise IntentConflict("pointer is not terminal")
                if "#version = :version" in cond and (old is None or old.get(names.get("#version", "transition_version")) != values[":version"]):  # noqa: E501
                    raise IntentConflict("version mismatch")
                if "#counter = :counter" in cond and (old is None or old.get(names.get("#counter", "fence_counter")) != values[":counter"]):  # noqa: E501
                    raise IntentConflict("fence counter mismatch")
                if "#version = :version" in cond and (old is None or old.get(names.get("#version", "transition_version")) != values[":version"]):  # noqa: E501
                    raise IntentConflict("transition version mismatch")
                if "#counter = :counter" in cond and (old is None or old.get(names.get("#counter", "fence_counter")) != values[":counter"]):  # noqa: E501
                    raise IntentConflict("fencing counter mismatch")
                if "#status = :fenced" in cond and (old is None or old.get(names.get("#status", "status")) != values[":fenced"]):  # noqa: E501
                    raise IntentConflict("intent is not fenced")
                if "#current = :intent" in cond and (old is None or old.get(names.get("#current", "current_intent_id")) != values[":intent"]):  # noqa: E501
                    raise IntentConflict("current intent changed")
                if "#generation = :expected" in cond and (old is None or old.get(names.get("#generation", "generation")) != values[":expected"]):  # noqa: E501
                    raise IntentConflict("anchor generation changed")
                if "#anchor = :expected_anchor" in cond and (old is None or old.get(names.get("#anchor", "anchor_json")) != values[":expected_anchor"]):  # noqa: E501
                    raise IntentConflict("anchor bytes changed")
                if "#anchor = :expected_anchor" in cond and (old is None or old.get(names.get("#anchor", "anchor_json")) != values[":expected_anchor"]):  # noqa: E501
                    raise IntentConflict("anchor bytes changed")
                if op == "ConditionCheck":
                    staged.append((op, table, key, None, spec))
                    continue
                staged.append((op, table, key, copy.deepcopy(item), spec))
            for op, table, key, item, spec in staged:
                if op == "Put":
                    self.items[(table, key)] = item
                elif op == "ConditionCheck":
                    pass
                elif op == "Delete":
                    self.items.pop((table, key), None)
                elif op == "Update":
                    self.items[(table, key)] = copy.deepcopy(spec["_test_replacement"])
            self.transactions.append(copy.deepcopy(TransactItems))
            if self.fail_after_transaction:
                self.fail_after_transaction = False
                raise RuntimeError("simulated response loss after atomic commit")
            return {"ResponseMetadata": {"HTTPStatusCode": 200}}


def make_adapter(client=None, *, proof_verifier=None, custodian=None):
    client = client or DeterministicDynamo()
    adapter = IntentTransactionAdapter(
        client, anchor_table="anchor", intent_table="intents",
        proof_verifier=proof_verifier or (lambda p: p.get("signature_valid") is True),
        custodian_verifier=custodian or (lambda p: p.get("custodian_verified") is True),
        clock=lambda: 100,
    )
    return adapter, client


def proof_for(client, intent_id, action, *, token=None, proof_id=None):
    item = client.items[("intents", (("intent_id", intent_id), ("store_id", "s1")))]
    if token is None:
        token = int(item.get("fenced_token", item["fencing_token"])["N"])
    claims = {
        "action": action,
        "authority": item["authority"]["S"],
        "store_id": "s1",
        "intent_id": intent_id,
        "expected_generation": int(item["expected_generation"]["N"]),
        "transition_version": int(item["transition_version"]["N"]),
        "fencing_token": token,
        "anchor_sha256": hashlib.sha256(item["expected_anchor_json"]["S"].encode()).hexdigest(),
        "proposed_anchor_sha256": hashlib.sha256(item["proposed_anchor_json"]["S"].encode()).hexdigest(),  # noqa: E501
        "issued_at": 100,
        "nonce": f"nonce-{action}-{intent_id}",
    }
    return {
        "schema_version": 2,
        "claims": claims,
        "signature_valid": True,
        "custodian_verified": True,
        "proof_id": proof_id or f"proof-{action}-{intent_id}",
    }


def initial_anchor():
    return {
        "store_id": {"S": "s1"},
        "generation": {"N": "4"},
        "anchor_json": {"S": "{\"generation\":4}"},
    }


def test_open_intent_atomically_reserves_current_intent():
    adapter, client = make_adapter()
    client.items[("anchor", (("store_id", "s1"),))] = initial_anchor()
    item = adapter.open_intent(authority="sandbox", store_id="s1", intent_id="i1", expected_generation=4, expected_anchor_json='{"generation":4}', proposed_anchor={"generation": 5})  # noqa: E501
    assert item["status"] == "OPEN"
    assert len(client.transactions) == 1 and len(client.transactions[0]) == 3


def test_commit_atomically_updates_anchor_and_intent_state():
    adapter, client = make_adapter()
    client.items[("anchor", (("store_id", "s1"),))] = initial_anchor()
    adapter.open_intent(authority="sandbox", store_id="s1", intent_id="i1", expected_generation=4, expected_anchor_json='{"generation":4}', proposed_anchor={"generation": 5})  # noqa: E501
    result = adapter.commit_intent(store_id="s1", intent_id="i1", expected_generation=4, proof=proof_for(client, "i1", "commit"))  # noqa: E501
    assert result["status"] == "COMMITTED"
    assert client.items[("anchor", (("store_id", "s1"),))]["generation"]["N"] == "5"
    assert client.items[("intents", (("intent_id", "i1"), ("store_id", "s1")))]["status"] == {"S": "COMMITTED"}  # noqa: E501


def test_commit_proof_replay_is_idempotent_without_another_transaction():
    adapter, client = make_adapter()
    client.items[("anchor", (("store_id", "s1"),))] = initial_anchor()
    adapter.open_intent(
        authority="sandbox", store_id="s1", intent_id="i1",
        expected_generation=4, expected_anchor_json='{"generation":4}',
        proposed_anchor={"generation": 5},
    )
    proof = proof_for(client, "i1", "commit")
    first = adapter.commit_intent(
        store_id="s1", intent_id="i1", expected_generation=4, proof=proof
    )
    transaction_count = len(client.transactions)

    replay = adapter.commit_intent(
        store_id="s1", intent_id="i1", expected_generation=4, proof=proof
    )

    assert replay == first
    assert len(client.transactions) == transaction_count
    assert client.items[("anchor", (("store_id", "s1"),))]["generation"]["N"] == "5"


def test_commit_proof_replay_rejects_mismatched_expected_generation():
    adapter, client = make_adapter()
    client.items[("anchor", (("store_id", "s1"),))] = initial_anchor()
    adapter.open_intent(
        authority="sandbox", store_id="s1", intent_id="i1",
        expected_generation=4, expected_anchor_json='{"generation":4}',
        proposed_anchor={"generation": 5},
    )
    proof = proof_for(client, "i1", "commit")
    adapter.commit_intent(
        store_id="s1", intent_id="i1", expected_generation=4, proof=proof
    )
    transaction_count = len(client.transactions)
    anchor_before = copy.deepcopy(client.items[("anchor", (("store_id", "s1"),))])

    with pytest.raises(IntentConflict, match="generation"):
        adapter.commit_intent(
            store_id="s1", intent_id="i1", expected_generation=5, proof=proof
        )

    assert len(client.transactions) == transaction_count
    assert client.items[("anchor", (("store_id", "s1"),))] == anchor_before


def test_commit_vs_fence_race_has_one_winner():
    adapter, client = make_adapter()
    client.items[("anchor", (("store_id", "s1"),))] = initial_anchor()
    adapter.open_intent(authority="sandbox", store_id="s1", intent_id="i1", expected_generation=4, expected_anchor_json='{"generation":4}', proposed_anchor={"generation": 5})  # noqa: E501
    commit_proof = proof_for(client, "i1", "commit")
    fence_proof = proof_for(client, "i1", "fence")
    barrier = threading.Barrier(2)
    def run(fn):
        barrier.wait()
        try:
            return fn()
        except IntentConflict:
            return "lost"
    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(run, lambda: adapter.commit_intent(store_id="s1", intent_id="i1", expected_generation=4, proof=commit_proof))  # noqa: E501
        b = pool.submit(run, lambda: adapter.fence_intent(store_id="s1", intent_id="i1", proof=fence_proof))  # noqa: E501
        outcomes = [a.result(), b.result()]
    assert sum(x != "lost" for x in outcomes) == 1
    status = client.items[("intents", (("intent_id", "i1"), ("store_id", "s1")))]["status"]
    assert status["S"] in {"COMMITTED", "FENCED"}
    if status["S"] == "FENCED":
        assert client.items[("anchor", (("store_id", "s1"),))]["generation"]["N"] == "4"


def test_delayed_commit_is_fenced_after_abandon_and_new_intent():
    adapter, client = make_adapter()
    client.items[("anchor", (("store_id", "s1"),))] = initial_anchor()
    adapter.open_intent(authority="sandbox", store_id="s1", intent_id="old", expected_generation=4, expected_anchor_json='{"generation":4}', proposed_anchor={"generation": 5})  # noqa: E501
    proof = proof_for(client, "old", "fence", proof_id="fence-old")
    adapter.fence_intent(store_id="s1", intent_id="old", proof=proof)
    adapter.abandon_intent(store_id="s1", intent_id="old", proof=proof_for(client, "old", "abandon", proof_id="abandon-old"))  # noqa: E501
    adapter.open_intent(authority="sandbox", store_id="s1", intent_id="new", expected_generation=4, expected_anchor_json='{"generation":4}', proposed_anchor={"generation": 5})  # noqa: E501
    with pytest.raises(IntentConflict):
        adapter.commit_intent(store_id="s1", intent_id="old", expected_generation=4, proof=proof_for(client, "old", "commit", token=1))  # noqa: E501
    assert client.items[("anchor", (("store_id", "s1"),))]["generation"]["N"] == "4"


def test_abandon_requires_custodian_witness_and_preserves_fenced_state():
    adapter, client = make_adapter(custodian=lambda p: p.get("custodian_verified") is True)
    client.items[("anchor", (("store_id", "s1"),))] = initial_anchor()
    adapter.open_intent(authority="sandbox", store_id="s1", intent_id="i1", expected_generation=4, expected_anchor_json='{"generation":4}', proposed_anchor={"generation": 5})  # noqa: E501
    adapter.fence_intent(store_id="s1", intent_id="i1", proof=proof_for(client, "i1", "fence"))
    with pytest.raises(IntentUnavailable):
        adapter.abandon_intent(store_id="s1", intent_id="i1", proof={**proof_for(client, "i1", "abandon"), "custodian_verified": False})  # noqa: E501
    assert client.items[("intents", (("intent_id", "i1"), ("store_id", "s1")))]["status"] == {"S": "FENCED"}  # noqa: E501


@pytest.mark.parametrize("proof", [{}, {"signature_valid": False, "custodian_verified": True}, {"signature_valid": True, "custodian_verified": False}])  # noqa: E501
def test_proof_validation_fails_closed(proof):
    adapter, client = make_adapter()
    client.items[("anchor", (("store_id", "s1"),))] = initial_anchor()
    adapter.open_intent(authority="sandbox", store_id="s1", intent_id="i1", expected_generation=4, expected_anchor_json='{"generation":4}', proposed_anchor={"generation": 5})  # noqa: E501
    with pytest.raises(IntentUnavailable):
        adapter.fence_intent(store_id="s1", intent_id="i1", proof=proof)


def test_transaction_outage_does_not_partially_commit():
    adapter, client = make_adapter()
    client.items[("anchor", (("store_id", "s1"),))] = initial_anchor()
    adapter.open_intent(authority="sandbox", store_id="s1", intent_id="i1", expected_generation=4, expected_anchor_json='{"generation":4}', proposed_anchor={"generation": 5})  # noqa: E501
    client.fail_next_transaction = True
    with pytest.raises(IntentUnavailable):
        adapter.commit_intent(store_id="s1", intent_id="i1", expected_generation=4, proof=proof_for(client, "i1", "commit"))  # noqa: E501
    assert client.items[("anchor", (("store_id", "s1"),))]["generation"]["N"] == "4"
    assert client.items[("intents", (("intent_id", "i1"), ("store_id", "s1")))]["status"] == {"S": "OPEN"}  # noqa: E501


def test_proof_replay_idempotent_and_conflicting_replay_rejected():
    adapter, client = make_adapter()
    client.items[("anchor", (("store_id", "s1"),))] = initial_anchor()
    adapter.open_intent(authority="sandbox", store_id="s1", intent_id="i1", expected_generation=4, expected_anchor_json='{"generation":4}', proposed_anchor={"generation": 5})  # noqa: E501
    proof = proof_for(client, "i1", "fence", proof_id="p1")
    first = adapter.fence_intent(store_id="s1", intent_id="i1", proof=proof)
    assert adapter.fence_intent(store_id="s1", intent_id="i1", proof=proof) == first
    with pytest.raises(IntentConflict):
        adapter.fence_intent(store_id="s1", intent_id="i1", proof={**proof, "proof_id": "different"})  # noqa: E501



def test_commit_rejects_same_generation_anchor_payload_tamper():
    adapter, client = make_adapter()
    client.items[("anchor", (("store_id", "s1"),))] = initial_anchor()
    adapter.open_intent(authority="sandbox", store_id="s1", intent_id="i1", expected_generation=4, expected_anchor_json='{"generation":4}', proposed_anchor={"generation": 5})  # noqa: E501
    # Simulate an out-of-band replacement that kept the generation but changed payload.
    client.items[("anchor", (("store_id", "s1"),))]["anchor_json"] = {"S": "{\"generation\":4,\"tampered\":true}"}  # noqa: E501
    with pytest.raises(IntentConflict):
        adapter.commit_intent(store_id="s1", intent_id="i1", expected_generation=4, proof=proof_for(client, "i1", "commit"))  # noqa: E501
    assert client.items[("anchor", (("store_id", "s1"),))]["generation"]["N"] == "4"
    assert client.items[("intents", (("intent_id", "i1"), ("store_id", "s1")))]["status"] == {"S": "OPEN"}  # noqa: E501


def test_commit_recovers_when_transaction_committed_but_response_was_lost():
    adapter, client = make_adapter()
    client.items[("anchor", (("store_id", "s1"),))] = initial_anchor()
    adapter.open_intent(authority="sandbox", store_id="s1", intent_id="i1", expected_generation=4, expected_anchor_json='{"generation":4}', proposed_anchor={"generation": 5})  # noqa: E501
    client.fail_after_transaction = True
    result = adapter.commit_intent(store_id="s1", intent_id="i1", expected_generation=4, proof=proof_for(client, "i1", "commit"))  # noqa: E501
    assert result["status"] == "COMMITTED"
    assert client.items[("anchor", (("store_id", "s1"),))]["generation"]["N"] == "5"


def test_open_recovers_after_transaction_response_loss():
    adapter, client = make_adapter()
    client.items[("anchor", (("store_id", "s1"),))] = initial_anchor()
    client.fail_after_transaction = True
    result = adapter.open_intent(authority="sandbox", store_id="s1", intent_id="i1", expected_generation=4, expected_anchor_json='{"generation":4}', proposed_anchor={"generation": 5})  # noqa: E501
    assert result["status"] == "OPEN"
    assert client.items[("intents", (("intent_id", "i1"), ("store_id", "s1")))]["status"] == {"S": "OPEN"}  # noqa: E501


def test_fence_recovers_after_transaction_response_loss():
    adapter, client = make_adapter()
    client.items[("anchor", (("store_id", "s1"),))] = initial_anchor()
    adapter.open_intent(authority="sandbox", store_id="s1", intent_id="i1", expected_generation=4, expected_anchor_json='{"generation":4}', proposed_anchor={"generation": 5})  # noqa: E501
    client.fail_after_transaction = True
    result = adapter.fence_intent(store_id="s1", intent_id="i1", proof=proof_for(client, "i1", "fence"))  # noqa: E501
    assert result["status"] == "FENCED"


def test_abandon_recovers_after_transaction_response_loss():
    adapter, client = make_adapter()
    client.items[("anchor", (("store_id", "s1"),))] = initial_anchor()
    adapter.open_intent(authority="sandbox", store_id="s1", intent_id="i1", expected_generation=4, expected_anchor_json='{"generation":4}', proposed_anchor={"generation": 5})  # noqa: E501
    adapter.fence_intent(store_id="s1", intent_id="i1", proof=proof_for(client, "i1", "fence"))
    client.fail_after_transaction = True
    result = adapter.abandon_intent(store_id="s1", intent_id="i1", proof=proof_for(client, "i1", "abandon"))  # noqa: E501
    assert result["status"] == "ABANDONED"


def test_fencing_token_is_never_reused_across_abandonment():
    adapter, client = make_adapter()
    client.items[("anchor", (("store_id", "s1"),))] = initial_anchor()
    opened1 = adapter.open_intent(authority="sandbox", 
        store_id="s1", intent_id="first", expected_generation=4,
        expected_anchor_json='{"generation":4}', proposed_anchor={"generation":5},
    )
    assert opened1["fencing_token"] == 1
    adapter.fence_intent(
        store_id="s1", intent_id="first", proof=proof_for(client, "first", "fence")
    )
    abandoned = adapter.abandon_intent(
        store_id="s1", intent_id="first", proof=proof_for(client, "first", "abandon")
    )
    assert abandoned["status"] == "ABANDONED"
    opened2 = adapter.open_intent(authority="sandbox", 
        store_id="s1", intent_id="second", expected_generation=4,
        expected_anchor_json='{"generation":4}', proposed_anchor={"generation":5},
    )
    assert opened2["fencing_token"] == 3
    assert opened2["fencing_token"] > int(client.items[
        ("intents", (("intent_id", "first"), ("store_id", "s1")))
    ]["fenced_token"]["N"])


def test_proof_claim_scope_and_freshness_are_enforced():
    adapter, client = make_adapter()
    client.items[("anchor", (("store_id", "s1"),))] = initial_anchor()
    adapter.open_intent(authority="sandbox", 
        store_id="s1", intent_id="i1", expected_generation=4,
        expected_anchor_json='{"generation":4}', proposed_anchor={"generation":5},
    )
    proof = proof_for(client, "i1", "fence")
    proof["claims"]["action"] = "commit"
    with pytest.raises(IntentUnavailable, match="scope"):
        adapter.fence_intent(store_id="s1", intent_id="i1", proof=proof)
    proof = proof_for(client, "i1", "fence")
    proof["claims"]["issued_at"] = 0
    with pytest.raises(IntentUnavailable, match="freshness"):
        adapter.fence_intent(store_id="s1", intent_id="i1", proof=proof)


def test_anchor_store_advance_uses_reserved_token_and_atomic_transaction(monkeypatch):
    from stage2_sdk_ai import audit_checkpoint_integrity as integrity
    from stage2_sdk_ai.dynamodb_monotonic_anchor import (
        DynamoDBAnchorBootstrapper,
        DynamoDBAnchorStore,
    )

    monkeypatch.setattr(integrity, "verify_checkpoint", lambda *args, **kwargs: {"valid": True})
    floor0 = {
        "authority": "sandbox", "store_id": "s1", "sequence": 0,
        "head_hash": "0" * 64, "legacy_entries": 0, "created_at": 100,
        "checkpoint_id": "a" * 32, "candidate_version_id": "v0",
        "candidate_checkpoint_id": "a" * 32, "candidate_sequence": 0,
        "candidate_head_hash": "0" * 64, "candidate_created_at": 100,
        "candidate_legacy_entries": 0,
    }
    def envelope(floor):
        return {
            "format_version": integrity.CHECKPOINT_FORMAT_VERSION,
            "authority": floor["authority"], "store_id": floor["store_id"],
            "sequence": floor["candidate_sequence"], "head_hash": floor["candidate_head_hash"],
            "legacy_entries": floor["candidate_legacy_entries"],
            "created_at": floor["candidate_created_at"],
            "checkpoint_id": floor["candidate_checkpoint_id"],
        }
    floor1 = {
        **floor0, "sequence": 1, "head_hash": "1" * 64, "created_at": 101,
        "checkpoint_id": "b" * 32, "candidate_version_id": "v1",
        "candidate_checkpoint_id": "b" * 32, "candidate_sequence": 1,
        "candidate_head_hash": "1" * 64, "candidate_created_at": 101,
    }
    client = DeterministicDynamo()
    from stage2_sdk_ai.publication_intent_transactions import IntentTransactionAdapter

    adapter = IntentTransactionAdapter(
        client, anchor_table="anchor", intent_table="intents",
        proof_verifier=lambda proof: proof.get("signature_valid") is True,
        custodian_verifier=lambda proof: proof.get("custodian_verified") is True,
    )

    class TestBroker:
        def open_intent(self, **kwargs):
            assert kwargs["authority"] == "sandbox"
            assert kwargs["candidate_checkpoint"] == envelope(floor1)
            return adapter.open_intent(**{
                key: value for key, value in kwargs.items()
                if key != "candidate_checkpoint"
            })

        def commit_intent(self, **kwargs):
            return adapter.commit_intent(**kwargs)

    store = DynamoDBAnchorStore(
        client, table_name="anchor", intent_table_name="intents",
        publication_broker=TestBroker(),
    )
    current = DynamoDBAnchorBootstrapper(client, table_name="anchor").bootstrap(
        floor0, authority="sandbox", store_id="s1", candidate_checkpoint=envelope(floor0)
    )
    def issue(reservation):
        claims = {
            "action": "commit", "authority": "sandbox", "store_id": "s1", "intent_id": "intent-1",
            "expected_generation": 1, "transition_version": reservation["transition_version"],
            "fencing_token": reservation["fencing_token"],
            "anchor_sha256": reservation["anchor_sha256"],
            "proposed_anchor_sha256": reservation["proposed_anchor_sha256"],
            "issued_at": int(time.time()), "nonce": "commit-proof-1",
        }
        return {
            "schema_version": 2,
            "claims": claims,
            "signature_valid": True,
            "custodian_verified": True,
        }
    advanced = store.advance(
        current, floor1, authority="sandbox", store_id="s1",
        candidate_checkpoint=envelope(floor1), intent_id="intent-1",
        transition_proof_factory=issue,
    )
    assert advanced["generation"] == 2
    assert client.items[("anchor", (("store_id", "s1"),))]["generation"] == {"N": "2"}
    assert client.items[("intents", (("intent_id", "intent-1"), ("store_id", "s1")))]["status"] == {"S": "COMMITTED"}  # noqa: E501
    assert len(client.transactions) == 2




def test_broker_validation_to_reservation_anchor_race_fails_closed():
    adapter, client = make_adapter()
    client.items[("anchor", (("store_id", "s1"),))] = initial_anchor()
    expected_json = '{"generation":4}'
    payload = {
        "store_id": "s1", "intent_id": "race-intent",
        "expected_generation": 4, "expected_anchor_json": expected_json,
        "proposed_anchor": {"generation": 5}, "authority": "sandbox",
        "candidate_checkpoint": {"sequence": 5},
    }

    def validate_then_race(request):
        # Model successful broker validation followed by an out-of-band
        # replacement before the atomic reservation transaction is submitted.
        assert request["expected_anchor_json"] == expected_json
        live = client.items[("anchor", (("store_id", "s1"),))]
        assert live["generation"]["N"] == "4"
        live["anchor_json"] = {"S": '{"generation":4,"changed":true}'}
        return True

    with pytest.raises(IntentConflict):
        dispatch_broker_request(
            adapter, "/v1/intents/open", payload,
            open_intent_validator=validate_then_race,
            scope_registry=_scopes(), client_cert_sha256="c" * 64,
        )

    assert ("intents", (("intent_id", "race-intent"), ("store_id", "s1"))) not in client.items
    assert ("intents", (("intent_id", "CURRENT"), ("store_id", "s1"))) not in client.items
    assert client.items[("anchor", (("store_id", "s1"),))]["generation"]["N"] == "4"



def test_concurrent_open_intents_reserve_one_current_slot_and_token():
    adapter, client = make_adapter()
    client.items[("anchor", (("store_id", "s1"),))] = initial_anchor()
    barrier = threading.Barrier(2)

    def reserve(intent_id):
        barrier.wait()
        try:
            return adapter.open_intent(authority="sandbox", 
                store_id="s1", intent_id=intent_id, expected_generation=4,
                expected_anchor_json='{"generation":4}',
                proposed_anchor={"generation":5},
            )
        except IntentConflict:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(reserve, ("intent-a", "intent-b")))

    winners = [item for item in outcomes if item is not None]
    assert len(winners) == 1
    assert len(client.transactions) == 1
    pointer = client.items[("intents", (("intent_id", "CURRENT"), ("store_id", "s1")))]
    assert pointer["status"] == {"S": "OPEN"}
    assert pointer["current_intent_id"]["S"] == winners[0]["intent_id"]
    assert pointer["fence_counter"]["N"] == "1"


def test_open_recovery_is_durable_beyond_client_request_token_window():
    adapter, client = make_adapter()
    client.items[("anchor", (("store_id", "s1"),))] = initial_anchor()
    client.fail_after_transaction = True

    first = adapter.open_intent(authority="sandbox", 
        store_id="s1", intent_id="stable-operation", expected_generation=4,
        expected_anchor_json='{"generation":4}', proposed_anchor={"generation":5},
    )
    assert first["status"] == "OPEN"
    transaction_count = len(client.transactions)

    # A later invocation (including one outside DynamoDB's 10-minute
    # ClientRequestToken window) must reconcile the durable row before writing.
    second = adapter.open_intent(authority="sandbox", 
        store_id="s1", intent_id="stable-operation", expected_generation=4,
        expected_anchor_json='{"generation":4}', proposed_anchor={"generation":5},
    )
    assert second == first
    assert len(client.transactions) == transaction_count


def test_open_recovery_fails_closed_if_same_intent_is_no_longer_open():
    adapter, client = make_adapter()
    client.items[("anchor", (("store_id", "s1"),))] = initial_anchor()
    adapter.open_intent(authority="sandbox", 
        store_id="s1", intent_id="stable-operation", expected_generation=4,
        expected_anchor_json='{"generation":4}', proposed_anchor={"generation":5},
    )
    pointer_key = ("intents", (("intent_id", "CURRENT"), ("store_id", "s1")))
    client.items[pointer_key]["status"] = {"S": "FENCED"}
    with pytest.raises(IntentConflict, match="no longer open"):
        adapter.open_intent(authority="sandbox", 
            store_id="s1", intent_id="stable-operation", expected_generation=4,
            expected_anchor_json='{"generation":4}', proposed_anchor={"generation":5},
        )


@pytest.mark.parametrize(
    ("claim", "value"),
    [("fencing_token", 999), ("transition_version", 999)],
)
def test_proof_rejects_fencing_token_and_transition_version_mismatch(claim, value):
    adapter, client = make_adapter()
    client.items[("anchor", (("store_id", "s1"),))] = initial_anchor()
    adapter.open_intent(authority="sandbox", 
        store_id="s1", intent_id="i1", expected_generation=4,
        expected_anchor_json='{"generation":4}', proposed_anchor={"generation":5},
    )
    proof = proof_for(client, "i1", "fence")
    proof["claims"][claim] = value
    with pytest.raises(IntentUnavailable, match="scope or fencing token mismatch"):
        adapter.fence_intent(store_id="s1", intent_id="i1", proof=proof)


def test_broker_policy_grants_only_required_transaction_member_actions():
    import yaml

    class CloudFormationLoader(yaml.SafeLoader):
        pass

    CloudFormationLoader.add_multi_constructor(
        "!", lambda loader, tag_suffix, node: loader.construct_scalar(node)
    )
    policy_path = (
        Path(__file__).parents[1]
        / "infra"
        / "monotonic-anchor"
        / "publication-intent-runtime-policy.yaml"
    )
    template = yaml.load(
        policy_path.read_text(encoding="utf-8"), Loader=CloudFormationLoader
    )
    statements = template["Resources"]["PublicationIntentRuntimePolicy"]["Properties"][
        "PolicyDocument"
    ]["Statement"]
    by_sid = {statement["Sid"]: statement for statement in statements}
    table_resources = ["AnchorTableArn", "IntentTableArn"]

    # These are the complete Allow grants: DynamoDB transaction members plus
    # the two exact S3 reads required for trusted checkpoint verification.
    allow_statements = [s for s in statements if s["Effect"] == "Allow"]
    assert {s["Sid"] for s in allow_statements} == {
        "BrokerConsistentReads",
        "BrokerConditionCheckTransactionMember",
        "BrokerTransactionalPutMember",
        "BrokerReadTrustedFloorManifest",
        "BrokerReadPinnedCandidateVersion",
    }
    assert by_sid["BrokerConsistentReads"]["Action"] == ["dynamodb:GetItem"]
    assert by_sid["BrokerConditionCheckTransactionMember"]["Action"] == [
        "dynamodb:ConditionCheckItem"
    ]
    assert by_sid["BrokerTransactionalPutMember"]["Action"] == ["dynamodb:PutItem"]

    assert by_sid["BrokerReadTrustedFloorManifest"]["Action"] == ["s3:GetObject"]
    assert by_sid["BrokerReadTrustedFloorManifest"]["Resource"] == [
        "TrustedFloorObjectArn"
    ]
    assert by_sid["BrokerReadPinnedCandidateVersion"]["Action"] == [
        "s3:GetObjectVersion"
    ]
    assert by_sid["BrokerReadPinnedCandidateVersion"]["Resource"] == [
        "CandidateCheckpointObjectArn"
    ]

    assert by_sid["BrokerConsistentReads"]["Resource"] == table_resources
    assert by_sid["BrokerConditionCheckTransactionMember"]["Resource"] == [
        "AnchorTableArn"
    ]
    assert by_sid["BrokerTransactionalPutMember"]["Resource"] == table_resources

    # ConditionCheckItem is not assigned the undocumented condition key.
    assert "Condition" not in by_sid["BrokerConditionCheckTransactionMember"]
    # PutItem is constrained to TransactWriteItems and denied otherwise.
    assert by_sid["BrokerTransactionalPutMember"]["Condition"] == {
        "StringEquals": {
            "dynamodb:EnclosingOperation": "TransactWriteItems"
        }
    }
    assert by_sid["DenyNonTransactionalItemMutation"]["Action"] == [
        "dynamodb:PutItem"
    ]
    assert by_sid["DenyNonTransactionalItemMutation"]["Condition"] == {
        "StringNotEquals": {
            "dynamodb:EnclosingOperation": "TransactWriteItems"
        }
    }

    assert by_sid["DenyUnsupportedItemMutationActions"]["Action"] == [
        "dynamodb:UpdateItem",
        "dynamodb:DeleteItem",
    ]
    assert by_sid["DenyBatchBulkAndPartiQLMutation"]["Action"] == [
        "dynamodb:BatchWriteItem",
        "dynamodb:BulkPutItems",
        "dynamodb:PartiQLDelete",
        "dynamodb:PartiQLInsert",
        "dynamodb:PartiQLUpdate",
    ]
    for sid in (
        "DenyNonTransactionalItemMutation",
        "DenyUnsupportedItemMutationActions",
        "DenyBatchBulkAndPartiQLMutation",
    ):
        assert by_sid[sid]["Effect"] == "Deny"
        assert by_sid[sid]["Resource"] == table_resources

    # The adapter's actual TransactWriteItems payloads contain only Put and
    # ConditionCheck members; fail if a future code change adds a new member
    # without an explicit policy review.
    import re

    adapter_path = (
        Path(__file__).parents[1]
        / "stage2_sdk_ai"
        / "publication_intent_transactions.py"
    )
    adapter_source = adapter_path.read_text(encoding="utf-8")
    transaction_members = set(
        re.findall(r'"(Put|ConditionCheck|Update|Delete)"\s*:', adapter_source)
    )
    assert transaction_members == {"Put", "ConditionCheck"}

    # The only ConditionCheck emitted by the adapter targets the anchor table.
    condition_check_tables = re.findall(
        r'"ConditionCheck"\s*:\s*\{\s*"TableName"\s*:\s*self\.(\w+)',
        adapter_source,
    )
    assert condition_check_tables == ["anchor_table"]

    # No unsupported or standalone transaction API action can enter an Allow.
    allowed_actions = {
        action for statement in allow_statements for action in statement["Action"]
    }
    assert {
        action for action in allowed_actions if action.startswith("dynamodb:")
    } == {
        "dynamodb:GetItem",
        "dynamodb:ConditionCheckItem",
        "dynamodb:PutItem",
    }
    assert {
        action for action in allowed_actions if action.startswith("s3:")
    } == {"s3:GetObject", "s3:GetObjectVersion"}
    assert "dynamodb:TransactWriteItems" not in allowed_actions



def test_publisher_policy_is_read_only_and_denies_transaction_members():
    import yaml

    class CloudFormationLoader(yaml.SafeLoader):
        pass

    CloudFormationLoader.add_multi_constructor(
        "!", lambda loader, tag_suffix, node: loader.construct_scalar(node)
    )
    policy_path = (
        Path(__file__).parents[1]
        / "infra"
        / "monotonic-anchor"
        / "publication-intent-publisher-read-policy.yaml"
    )
    template = yaml.load(
        policy_path.read_text(encoding="utf-8"), Loader=CloudFormationLoader
    )
    statements = template["Resources"]["PublicationIntentPublisherReadPolicy"][
        "Properties"
    ]["PolicyDocument"]["Statement"]
    by_sid = {statement["Sid"]: statement for statement in statements}

    # Publisher code reads the anchor directly; it must not receive intent-table
    # read access. Every protected table remains explicitly write-denied.
    allow_statements = [s for s in statements if s["Effect"] == "Allow"]
    assert {s["Sid"] for s in allow_statements} == {"PublisherConsistentReads"}
    assert by_sid["PublisherConsistentReads"]["Action"] == ["dynamodb:GetItem"]
    assert by_sid["PublisherConsistentReads"]["Resource"] == ["AnchorTableArn"]

    assert by_sid["DenyPublisherProtectedTableWrites"]["Effect"] == "Deny"
    assert by_sid["DenyPublisherProtectedTableWrites"]["Resource"] == [
        "AnchorTableArn", "IntentTableArn"
    ]
    assert by_sid["DenyPublisherProtectedTableWrites"]["Action"] == [
        "dynamodb:ConditionCheckItem",
        "dynamodb:PutItem",
        "dynamodb:UpdateItem",
        "dynamodb:DeleteItem",
        "dynamodb:BatchWriteItem",
        "dynamodb:BulkPutItems",
        "dynamodb:PartiQLDelete",
        "dynamodb:PartiQLInsert",
        "dynamodb:PartiQLUpdate",
    ]
    for sid, action in (
        ("DenyPublisherBrokerRoleAssumption", "sts:AssumeRole"),
        ("DenyPublisherBrokerRolePass", "iam:PassRole"),
    ):
        assert by_sid[sid]["Effect"] == "Deny"
        assert by_sid[sid]["Action"] == [action]
        assert by_sid[sid]["Resource"] == ["BrokerRoleArn"]

    role_path = (
        Path(__file__).parents[1]
        / "infra"
        / "monotonic-anchor"
        / "publication-intent-broker-role.yaml"
    )
    role = role_path.read_text(encoding="utf-8")
    assert "BrokerWorkloadPrincipalArn" in role
    assert "sts:ExternalId" in role
    assert "BrokerRuntimePolicyArn" in role



@pytest.mark.parametrize("action", ["commit", "fence", "abandon"])
def test_transition_proof_is_bound_to_persisted_authority(action):
    adapter, client = make_adapter()
    client.items[("anchor", (("store_id", "s1"),))] = initial_anchor()
    adapter.open_intent(
        authority="sandbox", store_id="s1", intent_id="authority-bound",
        expected_generation=4, expected_anchor_json='{"generation":4}',
        proposed_anchor={"generation":5},
    )
    if action == "abandon":
        adapter.fence_intent(
            store_id="s1", intent_id="authority-bound",
            proof=proof_for(client, "authority-bound", "fence"),
        )
    proof = proof_for(client, "authority-bound", action)
    proof["claims"]["authority"] = "other-authority"
    with pytest.raises(IntentUnavailable, match="scope"):
        if action == "commit":
            adapter.commit_intent(
                store_id="s1", intent_id="authority-bound",
                expected_generation=4, proof=proof,
            )
        elif action == "fence":
            adapter.fence_intent(
                store_id="s1", intent_id="authority-bound", proof=proof
            )
        else:
            adapter.abandon_intent(
                store_id="s1", intent_id="authority-bound", proof=proof
            )


def test_open_recovery_does_not_reissue_transaction_after_token_window_expiry():
    class ExpiringRequestTokenDynamo:
        def __init__(self, inner):
            self.inner = inner
            self.now = 0
            self.token_times = {}
            self.transact_calls = 0

        def __getattr__(self, name):
            return getattr(self.inner, name)

        def get_item(self, **kwargs):
            return self.inner.get_item(**kwargs)

        def transact_write_items(self, *, TransactItems, ClientRequestToken=None):
            self.transact_calls += 1
            previous = self.token_times.get(ClientRequestToken)
            if previous is not None and self.now - previous < 600:
                return {"ResponseMetadata": {"HTTPStatusCode": 200}}
            self.token_times[ClientRequestToken] = self.now
            return self.inner.transact_write_items(
                TransactItems=TransactItems,
                ClientRequestToken=ClientRequestToken,
            )

    inner = DeterministicDynamo()
    client = ExpiringRequestTokenDynamo(inner)
    adapter, _ = make_adapter(client)
    inner.items[("anchor", (("store_id", "s1"),))] = initial_anchor()
    inner.fail_after_transaction = True

    first = adapter.open_intent(
        authority="sandbox", store_id="s1", intent_id="expired-token-window",
        expected_generation=4, expected_anchor_json='{"generation":4}',
        proposed_anchor={"generation":5},
    )
    assert first["status"] == "OPEN"
    assert len(inner.transactions) == 1

    client.now = 601
    second = adapter.open_intent(
        authority="sandbox", store_id="s1", intent_id="expired-token-window",
        expected_generation=4, expected_anchor_json='{"generation":4}',
        proposed_anchor={"generation":5},
    )
    assert second == first
    assert client.transact_calls == 1
    assert len(inner.transactions) == 1


def test_transition_proof_fails_closed_when_durable_authority_is_missing():
    adapter, client = make_adapter()
    client.items[("anchor", (("store_id", "s1"),))] = initial_anchor()
    adapter.open_intent(
        authority="sandbox", store_id="s1", intent_id="missing-authority",
        expected_generation=4, expected_anchor_json='{"generation":4}',
        proposed_anchor={"generation":5},
    )
    key = ("intents", (("intent_id", "missing-authority"), ("store_id", "s1")))
    proof = proof_for(client, "missing-authority", "fence")
    del client.items[key]["authority"]
    before = len(client.transactions)
    with pytest.raises(IntentUnavailable, match="durable intent authority"):
        adapter.fence_intent(
            store_id="s1", intent_id="missing-authority", proof=proof
        )
    assert len(client.transactions) == before


@pytest.mark.parametrize("schema_version", [1, 999, True, 2.0])
def test_transaction_adapter_rejects_non_v2_proof_before_verifier_calls(schema_version):
    client = DeterministicDynamo()
    verifier_calls = []
    adapter = IntentTransactionAdapter(
        client,
        anchor_table="anchor",
        intent_table="intents",
        proof_verifier=lambda proof: verifier_calls.append("publisher") or True,
        custodian_verifier=lambda proof: verifier_calls.append("custodian") or True,
        clock=lambda: 100,
    )
    client.items[("anchor", (("store_id", "s1"),))] = initial_anchor()
    adapter.open_intent(
        authority="sandbox", store_id="s1", intent_id="schema-bound",
        expected_generation=4, expected_anchor_json='{"generation":4}',
        proposed_anchor={"generation":5},
    )
    proof = proof_for(client, "schema-bound", "fence")
    proof["schema_version"] = schema_version
    before = len(client.transactions)
    with pytest.raises(IntentUnavailable, match="schema version"):
        adapter.fence_intent(
            store_id="s1", intent_id="schema-bound", proof=proof
        )
    assert verifier_calls == []
    assert len(client.transactions) == before
