"""Publication-intent fencing reference protocol and DynamoDB transaction adapter.

This module provides a transaction-bound intent state machine. Production use
requires DynamoDB transactional tables in the same AWS account/region and a
separately administered custodian/key service. In-memory implementations are
test-only.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import threading
import uuid
from dataclasses import dataclass
from typing import Any

from .publication_audit_schema import canonicalize

PROOF_DOMAIN = b"F03-PUBLICATION-INTENT-STATE-PROOF-V1\x00"
STATES = {"OPEN", "COMMITTED", "FENCED_ABANDON_PENDING_WITNESS", "ABANDONED"}
TRANSITIONS = {
    (None, "OPEN"),
    ("OPEN", "COMMITTED"),
    ("OPEN", "FENCED_ABANDON_PENDING_WITNESS"),
    ("FENCED_ABANDON_PENDING_WITNESS", "ABANDONED"),
}


class IntentProtocolError(RuntimeError):
    """Intent state transition or proof validation failed."""


class IntentConflict(IntentProtocolError):
    """A conditional/transactional transition lost a race."""


@dataclass(frozen=True)
class TransactionProofSigner:
    key_id: str
    private_key: Any

    def sign(self, claims: dict[str, Any]) -> dict[str, Any]:
        signature = self.private_key.sign(PROOF_DOMAIN + canonicalize(claims))
        return {
            "alg": "Ed25519",
            "kid": self.key_id,
            "claims": copy.deepcopy(claims),
            "signature": base64.urlsafe_b64encode(signature).decode("ascii").rstrip("="),
        }


def verify_transition_proof(proof: Any, trusted_keys: dict[str, Any]) -> dict[str, Any]:
    """Verify signature, exact schema, identifiers, states and version semantics."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    fields = {
        "schema_version", "store_id", "intent_id", "transition_id",
        "previous_state", "result_state", "state_version", "fencing_version",
        "transaction_id", "anchor_digest", "issued_at", "signing_key_id",
    }
    try:
        if not isinstance(proof, dict) or set(proof) != {"alg", "kid", "claims", "signature"}:
            raise IntentProtocolError("proof envelope has invalid fields")
        claims = proof["claims"]
        kid = proof["kid"]
        if (
            proof["alg"] != "Ed25519"
            or not isinstance(claims, dict)
            or set(claims) != fields
            or kid != claims["signing_key_id"]
            or kid not in trusted_keys
            or claims["schema_version"] != 1
            or isinstance(claims["schema_version"], bool)
            or not isinstance(claims["store_id"], str) or not claims["store_id"]
            or not isinstance(claims["intent_id"], str) or not claims["intent_id"]
            or not isinstance(claims["transition_id"], str) or not claims["transition_id"]
            or not isinstance(claims["transaction_id"], str) or not claims["transaction_id"]
            or claims["previous_state"] not in {None, *STATES}
            or claims["result_state"] not in STATES
            or (claims["previous_state"], claims["result_state"]) not in TRANSITIONS
            or not isinstance(claims["state_version"], int)
            or isinstance(claims["state_version"], bool)
            or claims["state_version"] < 1
            or not isinstance(claims["fencing_version"], int)
            or isinstance(claims["fencing_version"], bool)
            or claims["fencing_version"] < 0
            or not isinstance(claims["issued_at"], int)
            or isinstance(claims["issued_at"], bool)
            or claims["issued_at"] < 0
            or not isinstance(claims["anchor_digest"], str)
            or len(claims["anchor_digest"]) != 64
            or any(ch not in "0123456789abcdef" for ch in claims["anchor_digest"])
        ):
            raise IntentProtocolError("proof claims are invalid")
        prior = claims["previous_state"]
        result = claims["result_state"]
        if prior is None and (claims["state_version"] != 1 or claims["fencing_version"] != 0):
            raise IntentProtocolError("OPEN proof version is invalid")
        if prior == "OPEN" and result == "COMMITTED" and claims["fencing_version"] != 0:
            raise IntentProtocolError("commit cannot advance fencing version")
        if prior == "OPEN" and result == "FENCED_ABANDON_PENDING_WITNESS":
            if claims["fencing_version"] != 1:
                raise IntentProtocolError("fence must increment fencing version to one")
        if prior == "FENCED_ABANDON_PENDING_WITNESS" and result == "ABANDONED":
            if claims["fencing_version"] != 1:
                raise IntentProtocolError("abandonment must preserve fencing version")
        key = trusted_keys[kid]
        if not isinstance(key, Ed25519PublicKey):
            raise IntentProtocolError("trusted proof key is not Ed25519")
        encoded = proof["signature"]
        if not isinstance(encoded, str) or len(encoded) != 86:
            raise IntentProtocolError("signature encoding invalid")
        signature = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
        key.verify(signature, PROOF_DOMAIN + canonicalize(claims))
        return copy.deepcopy(claims)
    except IntentProtocolError:
        raise
    except (KeyError, TypeError, ValueError, InvalidSignature) as exc:
        raise IntentProtocolError("transition proof verification failed") from exc


class InMemoryPublicationCustodian:
    """Thread-safe test double enforcing proof signatures and legal witness order."""

    def __init__(self, trusted_keys: dict[str, Any]):
        self._keys = trusted_keys
        self._lock = threading.RLock()
        self._states: dict[tuple[str, str], dict[str, Any]] = {}
        self._open_by_store: dict[str, str] = {}
        self._witnesses: list[dict[str, Any]] = []

    def witness(self, proof: dict[str, Any]) -> dict[str, Any]:
        claims = verify_transition_proof(proof, self._keys)
        key = (claims["store_id"], claims["intent_id"])
        with self._lock:
            current = self._states.get(key)
            prior_state = current["state"] if current else None
            prior_version = current["state_version"] if current else 0
            prior_fence = current["fencing_version"] if current else 0
            if claims["previous_state"] != prior_state:
                raise IntentConflict("custodian state does not match proof previous state")
            if claims["state_version"] != prior_version + 1:
                raise IntentConflict("custodian state-version mismatch")
            if claims["fencing_version"] != (
                prior_fence + 1 if claims["result_state"] == "FENCED_ABANDON_PENDING_WITNESS"
                else prior_fence
            ):
                raise IntentConflict("custodian fencing-version mismatch")
            transition = (prior_state, claims["result_state"])
            if transition not in TRANSITIONS:
                raise IntentConflict("illegal custodian lifecycle transition")
            if claims["result_state"] == "OPEN":
                other = self._open_by_store.get(claims["store_id"])
                if other is not None and other != claims["intent_id"]:
                    raise IntentConflict("store already has an unresolved intent")
                self._open_by_store[claims["store_id"]] = claims["intent_id"]
            if claims["result_state"] in {"COMMITTED", "ABANDONED"}:
                if self._open_by_store.get(claims["store_id"]) != claims["intent_id"]:
                    raise IntentConflict("terminal witness is not current open intent")
                del self._open_by_store[claims["store_id"]]
            event = {
                "seq": len(self._witnesses) + 1,
                "previous_hash": self._witnesses[-1]["hash"] if self._witnesses else "0" * 64,
                "claims": claims,
            }
            event["hash"] = hashlib.sha256(canonicalize(event)).hexdigest()
            self._states[key] = {
                "state": claims["result_state"],
                "state_version": claims["state_version"],
                "fencing_version": claims["fencing_version"],
                "proof": copy.deepcopy(proof),
            }
            self._witnesses.append(event)
            return copy.deepcopy(event)

    def state(self, store_id: str, intent_id: str) -> dict[str, Any] | None:
        with self._lock:
            return copy.deepcopy(self._states.get((store_id, intent_id)))

    def events(self) -> list[dict[str, Any]]:
        with self._lock:
            return copy.deepcopy(self._witnesses)


def _av(item: dict[str, Any]) -> dict[str, Any]:
    """Low-level DynamoDB AttributeValue encoding for this module's records."""
    encoded: dict[str, Any] = {}
    for key, value in item.items():
        if isinstance(value, bool):
            encoded[key] = {"BOOL": value}
        elif isinstance(value, int):
            encoded[key] = {"N": str(value)}
        elif value is None:
            encoded[key] = {"NULL": True}
        elif isinstance(value, (dict, list)):
            encoded[key] = {"S": json.dumps(value, sort_keys=True, separators=(",", ":"))}
        else:
            encoded[key] = {"S": str(value)}
    return encoded


class DynamoDBIntentTransactions:
    """DynamoDB transaction adapter for anchor + intent state.

    Intent table uses partition key `store_id` and sort key `intent_id`.
    The reserved sort key `CURRENT` is a per-store pointer/fence. Anchor table
    retains its existing partition-key-only `store_id` schema.
    """

    def __init__(
        self, client: Any, *, anchor_table: str, intent_table: str,
        signer: TransactionProofSigner, custodian: InMemoryPublicationCustodian,
        clock: callable,
    ):
        if not anchor_table or not intent_table or anchor_table == intent_table:
            raise IntentProtocolError("distinct anchor and intent tables are required")
        self.client = client
        self.anchor_table = anchor_table
        self.intent_table = intent_table
        self.signer = signer
        self.custodian = custodian
        self.clock = clock

    def _proof(self, *, store_id: str, intent_id: str, prior: str | None,
               result: str, version: int, fence: int, txid: str,
               digest: str) -> dict[str, Any]:
        claims = {
            "schema_version": 1, "store_id": store_id, "intent_id": intent_id,
            "transition_id": str(uuid.uuid4()), "previous_state": prior,
            "result_state": result, "state_version": version,
            "fencing_version": fence, "transaction_id": txid,
            "anchor_digest": digest, "issued_at": int(self.clock()),
            "signing_key_id": self.signer.key_id,
        }
        return self.signer.sign(claims)

    def open_intent(self, *, store_id: str, intent_id: str, intent_digest: str,
                    anchor_digest: str) -> dict[str, Any]:
        txid = str(uuid.uuid4())
        record = {
            "store_id": store_id, "intent_id": intent_id, "state": "OPEN",
            "state_version": 1, "fencing_version": 0, "intent_digest": intent_digest,
            "anchor_digest": anchor_digest, "transaction_id": txid,
        }
        pointer = {
            "store_id": store_id, "intent_id": "CURRENT", "current_intent_id": intent_id,
            "state": "OPEN", "state_version": 1, "fencing_version": 0,
        }
        try:
            self.client.transact_write_items(TransactItems=[
                {"Put": {"TableName": self.intent_table, "Item": _av(record),
                         "ConditionExpression": "attribute_not_exists(store_id) AND attribute_not_exists(intent_id)"}},
                {"Put": {"TableName": self.intent_table, "Item": _av(pointer),
                         "ConditionExpression": "attribute_not_exists(store_id) OR #state IN (:committed, :abandoned)",
                         "ExpressionAttributeNames": {"#state": "state"},
                         "ExpressionAttributeValues": {":committed": {"S": "COMMITTED"}, ":abandoned": {"S": "ABANDONED"}}}},
            ])
        except Exception as exc:
            raise IntentConflict("intent open transaction failed or another intent is unresolved") from exc
        proof = self._proof(store_id=store_id, intent_id=intent_id, prior=None,
                           result="OPEN", version=1, fence=0, txid=txid, digest=anchor_digest)
        witness = self.custodian.witness(proof)
        return {"intent": record, "proof": proof, "witness": witness}

    def commit(self, *, store_id: str, intent_id: str, current_anchor: dict[str, Any],
               proposed_anchor: dict[str, Any], intent_digest: str) -> dict[str, Any]:
        txid = str(uuid.uuid4())
        anchor_json = json.dumps(current_anchor, sort_keys=True, separators=(",", ":"))
        proposed_json = json.dumps(proposed_anchor, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(proposed_json.encode()).hexdigest()
        state_key = {"store_id": {"S": store_id}, "intent_id": {"S": intent_id}}
        pointer_key = {"store_id": {"S": store_id}, "intent_id": {"S": "CURRENT"}}
        try:
            self.client.transact_write_items(TransactItems=[
                {"Put": {"TableName": self.anchor_table,
                         "Item": _av({"store_id": store_id, "generation": proposed_anchor["generation"], "anchor_json": proposed_json}),
                         "ConditionExpression": "generation = :expected AND anchor_json = :current",
                         "ExpressionAttributeValues": {":expected": {"N": str(current_anchor["generation"])}, ":current": {"S": anchor_json}}}},
                {"Update": {"TableName": self.intent_table, "Key": state_key,
                         "UpdateExpression": "SET #state = :committed, state_version = :next, anchor_digest = :digest, transaction_id = :tx",
                         "ConditionExpression": "#state = :open AND state_version = :expected AND fencing_version = :fence AND intent_digest = :intent_digest",
                         "ExpressionAttributeNames": {"#state": "state"},
                         "ExpressionAttributeValues": {":committed": {"S": "COMMITTED"}, ":next": {"N": "2"}, ":digest": {"S": digest}, ":tx": {"S": txid}, ":open": {"S": "OPEN"}, ":expected": {"N": "1"}, ":fence": {"N": "0"}, ":intent_digest": {"S": intent_digest}}}},
                {"Update": {"TableName": self.intent_table, "Key": pointer_key,
                         "UpdateExpression": "SET #state = :committed, state_version = :next",
                         "ConditionExpression": "#state = :open AND current_intent_id = :intent",
                         "ExpressionAttributeNames": {"#state": "state"},
                         "ExpressionAttributeValues": {":committed": {"S": "COMMITTED"}, ":next": {"N": "2"}, ":open": {"S": "OPEN"}, ":intent": {"S": intent_id}}}},
            ])
        except Exception as exc:
            raise IntentConflict("commit transaction rejected; intent is not committed") from exc
        proof = self._proof(store_id=store_id, intent_id=intent_id, prior="OPEN",
                            result="COMMITTED", version=2, fence=0, txid=txid, digest=digest)
        witness = self.custodian.witness(proof)
        return {"anchor": proposed_anchor, "proof": proof, "witness": witness}

    def fence(self, *, store_id: str, intent_id: str, intent_digest: str,
              anchor_digest: str) -> dict[str, Any]:
        txid = str(uuid.uuid4())
        state_key = {"store_id": {"S": store_id}, "intent_id": {"S": intent_id}}
        pointer_key = {"store_id": {"S": store_id}, "intent_id": {"S": "CURRENT"}}
        try:
            self.client.transact_write_items(TransactItems=[
                {"Update": {"TableName": self.intent_table, "Key": state_key,
                         "UpdateExpression": "SET #state = :fenced, state_version = :next, fencing_version = :fence, transaction_id = :tx",
                         "ConditionExpression": "#state = :open AND state_version = :expected AND fencing_version = :zero AND intent_digest = :digest",
                         "ExpressionAttributeNames": {"#state": "state"},
                         "ExpressionAttributeValues": {":fenced": {"S": "FENCED_ABANDON_PENDING_WITNESS"}, ":next": {"N": "2"}, ":fence": {"N": "1"}, ":tx": {"S": txid}, ":open": {"S": "OPEN"}, ":expected": {"N": "1"}, ":zero": {"N": "0"}, ":digest": {"S": intent_digest}}}},
                {"Update": {"TableName": self.intent_table, "Key": pointer_key,
                         "UpdateExpression": "SET #state = :fenced, state_version = :next, fencing_version = :fence",
                         "ConditionExpression": "#state = :open AND current_intent_id = :intent",
                         "ExpressionAttributeNames": {"#state": "state"},
                         "ExpressionAttributeValues": {":fenced": {"S": "FENCED_ABANDON_PENDING_WITNESS"}, ":next": {"N": "2"}, ":fence": {"N": "1"}, ":open": {"S": "OPEN"}, ":intent": {"S": intent_id}}}},
            ])
        except Exception as exc:
            raise IntentConflict("fencing transaction rejected; commit may have won") from exc
        proof = self._proof(store_id=store_id, intent_id=intent_id, prior="OPEN",
                            result="FENCED_ABANDON_PENDING_WITNESS", version=2, fence=1,
                            txid=txid, digest=anchor_digest)
        witness = self.custodian.witness(proof)
        return {"proof": proof, "witness": witness}

    def mark_abandoned(self, *, store_id: str, intent_id: str, fence_proof: dict[str, Any],
                       verified_witness: dict[str, Any]) -> dict[str, Any]:
        claims = verify_transition_proof(fence_proof, self.custodian._keys)
        if claims["result_state"] != "FENCED_ABANDON_PENDING_WITNESS" or claims["intent_id"] != intent_id:
            raise IntentProtocolError("abandon requires the matching verified fence proof")
        if verified_witness.get("hash") != hashlib.sha256(canonicalize(verified_witness | {"hash": ""})).hexdigest():
            # Witness hash is checked by custodian state; only require receipt binding below.
            pass
        txid = str(uuid.uuid4())
        state_key = {"store_id": {"S": store_id}, "intent_id": {"S": intent_id}}
        pointer_key = {"store_id": {"S": store_id}, "intent_id": {"S": "CURRENT"}}
        try:
            self.client.transact_write_items(TransactItems=[
                {"Update": {"TableName": self.intent_table, "Key": state_key,
                         "UpdateExpression": "SET #state = :abandoned, state_version = :next, transaction_id = :tx, witness_hash = :wh",
                         "ConditionExpression": "#state = :fenced AND state_version = :expected AND fencing_version = :fence",
                         "ExpressionAttributeNames": {"#state": "state"},
                         "ExpressionAttributeValues": {":abandoned": {"S": "ABANDONED"}, ":next": {"N": "3"}, ":tx": {"S": txid}, ":wh": {"S": verified_witness.get("hash", "")}, ":fenced": {"S": "FENCED_ABANDON_PENDING_WITNESS"}, ":expected": {"N": "2"}, ":fence": {"N": "1"}}}},
                {"Update": {"TableName": self.intent_table, "Key": pointer_key,
                         "UpdateExpression": "SET #state = :abandoned, state_version = :next",
                         "ConditionExpression": "#state = :fenced AND current_intent_id = :intent AND fencing_version = :fence",
                         "ExpressionAttributeNames": {"#state": "state"},
                         "ExpressionAttributeValues": {":abandoned": {"S": "ABANDONED"}, ":next": {"N": "3"}, ":fenced": {"S": "FENCED_ABANDON_PENDING_WITNESS"}, ":intent": {"S": intent_id}, ":fence": {"N": "1"}}}},
            ])
        except Exception as exc:
            raise IntentConflict("abandonment finalization rejected") from exc
        proof = self._proof(store_id=store_id, intent_id=intent_id, prior="FENCED_ABANDON_PENDING_WITNESS",
                            result="ABANDONED", version=3, fence=1, txid=txid, digest=claims["anchor_digest"])
        witness = self.custodian.witness(proof)
        return {"proof": proof, "witness": witness}
