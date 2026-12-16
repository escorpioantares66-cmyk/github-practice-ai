"""Atomic publication-intent lifecycle transactions.

This adapter uses DynamoDB TransactWriteItems for anchor advancement and intent
state transitions. The deterministic backend used in tests is not a durability
or AWS-qualification claim.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from typing import Any, Callable

from .external_monotonic_anchor import MonotonicAnchorUnavailable

_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_CURRENT = "CURRENT"


class IntentUnavailable(MonotonicAnchorUnavailable):
    """Intent authority is unavailable or a transition proof is invalid."""


class IntentConflict(IntentUnavailable):
    """A conditional transaction lost a race or state precondition."""


def _valid_id(value: Any, label: str) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise IntentUnavailable(f"invalid {label}")
    return value


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)  # noqa: E501


def _proof_id(proof: Any) -> str:
    if not isinstance(proof, dict):
        raise IntentUnavailable("transition proof must be an object")
    return hashlib.sha256(_canonical(proof).encode("utf-8")).hexdigest()


class IntentTransactionAdapter:
    """DynamoDB transaction boundary for the intent fence and anchor row.

    Both tables must reside in the same AWS account and Region. A separate
    custodian must independently verify signed transition proofs. This adapter
    does not itself establish that key custody is independent.
    """

    def __init__(
        self,
        client: Any,
        *,
        anchor_table: str,
        intent_table: str,
        proof_verifier: Callable[[dict[str, Any]], bool],
        custodian_verifier: Callable[[dict[str, Any]], bool],
        clock: Callable[[], int] = lambda: int(time.time()),
        max_proof_age_seconds: int = 60,
    ):
        if not anchor_table or not intent_table or anchor_table == intent_table:
            raise IntentUnavailable("distinct anchor and intent tables are required")
        if (
            isinstance(max_proof_age_seconds, bool)
            or not isinstance(max_proof_age_seconds, int)
            or max_proof_age_seconds <= 0
            or not callable(clock)
        ):
            raise IntentUnavailable("proof clock and age bound must be valid")
        self.client = client
        self.anchor_table = anchor_table
        self.intent_table = intent_table
        if proof_verifier is custodian_verifier:
            raise IntentUnavailable("publisher and custodian verifiers must be distinct")
        self.proof_verifier = proof_verifier
        self.custodian_verifier = custodian_verifier
        self.clock = clock
        self.max_proof_age_seconds = max_proof_age_seconds

    @staticmethod
    def _anchor_key(store_id: str) -> dict[str, Any]:
        return {"store_id": {"S": store_id}}

    @staticmethod
    def _intent_key(store_id: str, intent_id: str) -> dict[str, Any]:
        return {"store_id": {"S": store_id}, "intent_id": {"S": intent_id}}

    def _read(self, table: str, key: dict[str, Any]) -> dict[str, Any] | None:
        try:
            result = self.client.get_item(TableName=table, Key=key, ConsistentRead=True)
            return result.get("Item")
        except Exception as exc:
            raise IntentUnavailable("consistent intent/anchor read failed") from exc

    @staticmethod
    def _require_proof_schema_v2(proof: Any) -> None:
        if (
            not isinstance(proof, dict)
            or type(proof.get("schema_version")) is not int
            or proof["schema_version"] != 2
        ):
            raise IntentUnavailable("transition proof schema version is unsupported")

    def _verify_proof(self, proof: dict[str, Any], expected_claims: dict[str, Any]) -> str:
        self._require_proof_schema_v2(proof)
        claims = proof.get("claims")
        required = {
            "action", "authority", "store_id", "intent_id", "expected_generation",
            "transition_version", "fencing_token", "anchor_sha256", "proposed_anchor_sha256",
            "issued_at", "nonce",
        }
        if not isinstance(claims, dict) or set(claims) != required:
            raise IntentUnavailable("transition proof claims schema invalid")
        if any(claims.get(key) != value for key, value in expected_claims.items()):
            raise IntentUnavailable("transition proof scope or fencing token mismatch")
        try:
            now = self.clock()
        except Exception as exc:
            raise IntentUnavailable("trusted proof clock unavailable") from exc
        if (
            isinstance(now, bool)
            or not isinstance(now, int)
            or isinstance(claims["issued_at"], bool)
            or not isinstance(claims["issued_at"], int)
            or claims["issued_at"] < 0
            or claims["issued_at"] > now
            or now - claims["issued_at"] > self.max_proof_age_seconds
            or not isinstance(claims["nonce"], str)
            or not _ID.fullmatch(claims["nonce"])
        ):
            raise IntentUnavailable("transition proof freshness fields invalid")
        try:
            signature_ok = self.proof_verifier(proof)
            custodian_ok = self.custodian_verifier(proof)
        except Exception as exc:
            raise IntentUnavailable("transition proof verification unavailable") from exc
        if signature_ok is not True or custodian_ok is not True:
            raise IntentUnavailable("signed transition proof or custodian witness invalid")
        return _proof_id(proof)

    def _verify_replay(
        self, proof: dict[str, Any], *, stored_proof_json: str | None,
        stored_proof_id: str | None,
    ) -> bool:
        self._require_proof_schema_v2(proof)
        if not stored_proof_json or not stored_proof_id:
            return False
        if _canonical(proof) != stored_proof_json or _proof_id(proof) != stored_proof_id:
            return False
        try:
            return (
                self.proof_verifier(proof) is True
                and self.custodian_verifier(proof) is True
            )
        except Exception as exc:
            raise IntentUnavailable("transition proof replay verification unavailable") from exc

    @staticmethod
    def _proof_claims(intent: dict[str, Any], *, action: str, token: int) -> dict[str, Any]:
        authority = intent.get("authority", {}).get("S")
        if not isinstance(authority, str) or not _ID.fullmatch(authority):
            raise IntentUnavailable("durable intent authority is missing or invalid")
        return {
            "action": action,
            "authority": authority,
            "store_id": intent["store_id"]["S"],
            "intent_id": intent["intent_id"]["S"],
            "expected_generation": int(intent["expected_generation"]["N"]),
            "transition_version": int(intent["transition_version"]["N"]),
            "fencing_token": token,
            "anchor_sha256": hashlib.sha256(intent["expected_anchor_json"]["S"].encode()).hexdigest(),  # noqa: E501
            "proposed_anchor_sha256": hashlib.sha256(intent["proposed_anchor_json"]["S"].encode()).hexdigest(),  # noqa: E501
        }

    def _transact(self, items: list[dict[str, Any]], *, token: str) -> None:
        # ClientRequestToken is only DynamoDB's short-lived (10-minute)
        # duplicate-request guard. It is not durable idempotency. This method
        # never retries a transaction: callers reconcile authoritative state
        # with strongly consistent reads before any subsequent attempt.
        try:
            self.client.transact_write_items(
                TransactItems=items,
                ClientRequestToken=hashlib.sha256(token.encode()).hexdigest()[:32],
            )
        except IntentConflict:
            raise
        except Exception as exc:
            response = getattr(exc, "response", {}) or {}
            error = response.get("Error", {}) if isinstance(response, dict) else {}
            code = error.get("Code", "")
            reasons = response.get("CancellationReasons", []) if isinstance(response, dict) else []
            reason_codes = {r.get("Code") for r in reasons if isinstance(r, dict)}
            if (
                code in {"ConditionalCheckFailedException", "TransactionCanceledException"}
                and reason_codes.intersection({"ConditionalCheckFailed", "TransactionConflict"})
            ) or "conditional" in str(exc).lower() or "conflict" in str(exc).lower():
                raise IntentConflict("intent transaction condition rejected") from exc
            raise IntentUnavailable("atomic intent transaction outcome is uncertain") from exc

    def open_intent(
        self, *, store_id: str, intent_id: str, expected_generation: int,
        expected_anchor_json: str,
        proposed_anchor: dict[str, Any],
        authority: str,
    ) -> dict[str, Any]:
        store_id = _valid_id(store_id, "store ID")
        intent_id = _valid_id(intent_id, "intent ID")
        authority = _valid_id(authority, "authority")
        if intent_id == _CURRENT or isinstance(expected_generation, bool) or not isinstance(expected_generation, int) or expected_generation < 1:  # noqa: E501
            raise IntentUnavailable("invalid intent or expected generation")
        if not isinstance(expected_anchor_json, str) or not isinstance(proposed_anchor, dict) or proposed_anchor.get("generation") != expected_generation + 1:  # noqa: E501
            raise IntentUnavailable("proposed anchor generation must be exactly next")
        pointer_key = self._intent_key(store_id, _CURRENT)
        proposed_anchor_json = _canonical(proposed_anchor)

        # A repeated caller must reconcile the durable intent before issuing
        # another transaction. This remains safe beyond DynamoDB's
        # ClientRequestToken idempotency window because the intent row is the
        # durable operation identity, not the request token.
        existing = self._read(self.intent_table, self._intent_key(store_id, intent_id))
        if existing is not None:
            same_request = (
                existing.get("authority", {}).get("S") == authority
                and existing.get("expected_generation", {}).get("N") == str(expected_generation)
                and existing.get("expected_anchor_json", {}).get("S") == expected_anchor_json
                and existing.get("proposed_anchor_json", {}).get("S") == proposed_anchor_json
            )
            current = self._read(self.intent_table, pointer_key)
            if (
                same_request
                and existing.get("status", {}).get("S") == "OPEN"
                and current
                and current.get("status", {}).get("S") == "OPEN"
                and current.get("current_intent_id", {}).get("S") == intent_id
                and current.get("fence_counter", {}).get("N")
                == existing.get("fencing_token", {}).get("N")
            ):
                return {
                    "store_id": store_id,
                    "intent_id": intent_id,
                    "status": "OPEN",
                    "expected_generation": expected_generation,
                    "fencing_token": int(existing["fencing_token"]["N"]),
                    "transition_version": int(existing["transition_version"]["N"]),
                    "anchor_sha256": hashlib.sha256(expected_anchor_json.encode()).hexdigest(),
                    "proposed_anchor_sha256": hashlib.sha256(
                        proposed_anchor_json.encode()
                    ).hexdigest(),
                }
            raise IntentConflict("intent ID already exists or its reservation is no longer open")

        pointer = self._read(self.intent_table, pointer_key)
        if pointer and pointer.get("status", {}).get("S") not in {"ABANDONED", "COMMITTED"}:
            raise IntentConflict("another intent is active or fenced")
        anchor = self._read(self.anchor_table, self._anchor_key(store_id))
        if not anchor or anchor.get("generation", {}).get("N") != str(expected_generation):
            raise IntentConflict("anchor generation is not the expected generation")
        item = {
            **self._intent_key(store_id, intent_id),
            "status": {"S": "OPEN"},
            "authority": {"S": authority},
            "expected_generation": {"N": str(expected_generation)},
            "expected_anchor_json": {"S": expected_anchor_json},
            "proposed_anchor_json": {"S": proposed_anchor_json},
            "transition_version": {"N": "1"},
            "fencing_token": {"N": str(int(pointer.get("fence_counter", {}).get("N", "0")) + 1 if pointer else "1")},  # noqa: E501
        }
        pointer_item = {
            **pointer_key,
            "status": {"S": "OPEN"},
            "current_intent_id": {"S": intent_id},
            "fence_counter": {"N": str(int(pointer.get("fence_counter", {}).get("N", "0")) + 1 if pointer else "1")},  # noqa: E501
            "transition_version": {"N": str(int(pointer.get("transition_version", {}).get("N", "0")) + 1 if pointer else "1")},  # noqa: E501
        }
        intent_put = {"Put": {"TableName": self.intent_table, "Item": item, "ConditionExpression": "attribute_not_exists(store_id)"}}  # noqa: E501
        if pointer is None:
            pointer_put = {
                "Put": {
                    "TableName": self.intent_table,
                    "Item": pointer_item,
                    "ConditionExpression": "attribute_not_exists(store_id)",
                }
            }
        else:
            pointer_put = {
                "Put": {
                    "TableName": self.intent_table,
                    "Item": pointer_item,
                    "ConditionExpression": (
                        "#status = :terminal AND #version = :version AND #counter = :counter"
                    ),
                    "ExpressionAttributeNames": {
                        "#status": "status",
                        "#version": "transition_version",
                        "#counter": "fence_counter",
                    },
                    "ExpressionAttributeValues": {
                        ":terminal": pointer["status"],
                        ":version": pointer["transition_version"],
                        ":counter": pointer["fence_counter"],
                    },
                }
            }
        check_anchor = {"ConditionCheck": {"TableName": self.anchor_table, "Key": self._anchor_key(store_id),  # noqa: E501
            "ConditionExpression": "#generation = :expected AND #anchor = :expected_anchor",
            "ExpressionAttributeNames": {"#generation": "generation", "#anchor": "anchor_json"},
            "ExpressionAttributeValues": {":expected": {"N": str(expected_generation)}, ":expected_anchor": {"S": expected_anchor_json}}}}  # noqa: E501
        try:
            self._transact([intent_put, pointer_put, check_anchor], token=f"open:{store_id}:{intent_id}")  # noqa: E501
        except IntentUnavailable:
            recovered = self._read(self.intent_table, self._intent_key(store_id, intent_id))
            current_pointer = self._read(self.intent_table, pointer_key)
            if (
                recovered and recovered.get("expected_anchor_json") == item["expected_anchor_json"]
                and recovered.get("authority") == item["authority"]
                and recovered.get("proposed_anchor_json") == item["proposed_anchor_json"]
                and recovered.get("status", {}).get("S") == "OPEN"
                and current_pointer
                and current_pointer.get("status", {}).get("S") == "OPEN"
                and current_pointer.get("current_intent_id", {}).get("S") == intent_id
                and current_pointer.get("fence_counter", {}).get("N")
                == recovered.get("fencing_token", {}).get("N")
            ):
                return {
                    "store_id": store_id,
                    "intent_id": intent_id,
                    "status": recovered["status"]["S"],
                    "expected_generation": expected_generation,
                    "fencing_token": int(recovered["fencing_token"]["N"]),
                    "transition_version": int(recovered["transition_version"]["N"]),
                    "anchor_sha256": hashlib.sha256(expected_anchor_json.encode()).hexdigest(),
                    "proposed_anchor_sha256": hashlib.sha256(recovered["proposed_anchor_json"]["S"].encode()).hexdigest(),  # noqa: E501
                }
            raise
        return {
            "store_id": store_id,
            "intent_id": intent_id,
            "status": "OPEN",
            "expected_generation": expected_generation,
            "fencing_token": int(item["fencing_token"]["N"]),
            "transition_version": int(item["transition_version"]["N"]),
            "anchor_sha256": hashlib.sha256(expected_anchor_json.encode()).hexdigest(),
            "proposed_anchor_sha256": hashlib.sha256(item["proposed_anchor_json"]["S"].encode()).hexdigest(),  # noqa: E501
        }

    def read_intent_authority(self, *, store_id: str, intent_id: str) -> str | None:
        """Return the authority persisted at open time, or None if there is none."""
        store_id = _valid_id(store_id, "store ID")
        intent_id = _valid_id(intent_id, "intent ID")
        item = self._read(self.intent_table, self._intent_key(store_id, intent_id))
        value = (item or {}).get("authority", {}).get("S")
        return value if isinstance(value, str) and value else None

    def _get_intent(self, store_id: str, intent_id: str) -> dict[str, Any]:
        intent = self._read(self.intent_table, self._intent_key(store_id, intent_id))
        if not intent:
            raise IntentConflict("intent record does not exist")
        return intent

    def commit_intent(
        self, *, store_id: str, intent_id: str, expected_generation: int, proof: dict[str, Any],
    ) -> dict[str, Any]:
        store_id, intent_id = _valid_id(store_id, "store ID"), _valid_id(intent_id, "intent ID")
        intent = self._get_intent(store_id, intent_id)
        state = intent.get("status", {}).get("S")
        if state == "COMMITTED":
            if (
                isinstance(expected_generation, bool)
                or not isinstance(expected_generation, int)
                or intent.get("expected_generation", {}).get("N") != str(expected_generation)
            ):
                raise IntentConflict("committed intent generation does not match replay request")
            proof_id = _proof_id(proof)
            if self._verify_replay(
                proof,
                stored_proof_json=intent.get("transition_proof_json", {}).get("S"),
                stored_proof_id=intent.get("commit_proof_id", {}).get("S"),
            ):
                return {
                    "store_id": store_id, "intent_id": intent_id,
                    "status": "COMMITTED", "proof_id": proof_id,
                }
            raise IntentConflict("conflicting commit replay")
        if state != "OPEN" or intent.get("expected_generation", {}).get("N") != str(expected_generation):  # noqa: E501
            raise IntentConflict("intent is not open for this generation")
        proof_id = self._verify_proof(
            proof, self._proof_claims(
                intent, action="commit", token=int(intent["fencing_token"]["N"])
            )
        )
        proposed = json.loads(intent["proposed_anchor_json"]["S"])
        anchor_item = {
            "store_id": {"S": store_id}, "generation": {"N": str(proposed["generation"])},
            "anchor_json": {"S": _canonical(proposed)},
        }
        updated_intent = {**intent, "status": {"S": "COMMITTED"}, "commit_proof_id": {"S": proof_id}, "transition_proof_json": {"S": _canonical(proof)},  # noqa: E501
            "transition_version": {"N": str(int(intent["transition_version"]["N"]) + 1)}}
        pointer = self._read(self.intent_table, self._intent_key(store_id, _CURRENT))
        if not pointer or pointer.get("current_intent_id", {}).get("S") != intent_id:
            raise IntentConflict("intent is no longer the current reservation")
        updated_pointer = {**pointer, "status": {"S": "COMMITTED"}, "last_transition_proof_id": {"S": proof_id}, "last_transition_proof_json": {"S": _canonical(proof)},  # noqa: E501
            "transition_version": {"N": str(int(pointer["transition_version"]["N"]) + 1)}}
        items = [
            {"Put": {"TableName": self.anchor_table, "Item": anchor_item,
                "ConditionExpression": "#generation = :expected AND #anchor = :expected_anchor",
                "ExpressionAttributeNames": {"#generation": "generation", "#anchor": "anchor_json"},
                "ExpressionAttributeValues": {":expected": {"N": str(expected_generation)}, ":expected_anchor": intent["expected_anchor_json"]}}},  # noqa: E501
            {"Put": {"TableName": self.intent_table, "Item": updated_intent,
                "ConditionExpression": "#status = :open AND #version = :version",
                "ExpressionAttributeNames": {"#status": "status", "#version": "transition_version"},
                "ExpressionAttributeValues": {":open": {"S": "OPEN"}, ":version": intent["transition_version"]}}},  # noqa: E501
            {"Put": {"TableName": self.intent_table, "Item": updated_pointer,
                "ConditionExpression": "#status = :open AND #current = :intent AND #version = :version",  # noqa: E501
                "ExpressionAttributeNames": {"#status": "status", "#current": "current_intent_id", "#version": "transition_version"},  # noqa: E501
                "ExpressionAttributeValues": {":open": {"S": "OPEN"}, ":intent": {"S": intent_id}, ":version": pointer["transition_version"]}}},  # noqa: E501
        ]
        try:
            self._transact(items, token=f"commit:{store_id}:{intent_id}:{proof_id}")
        except IntentUnavailable:
            # A lost response can hide a successful transaction. Only a
            # strongly-consistent read of both records can confirm completion.
            recovered = self._read(self.intent_table, self._intent_key(store_id, intent_id))
            anchor_after = self._read(self.anchor_table, self._anchor_key(store_id))
            if (
                recovered and recovered.get("status", {}).get("S") == "COMMITTED"
                and recovered.get("commit_proof_id", {}).get("S") == proof_id
                and anchor_after and anchor_after.get("anchor_json") == anchor_item["anchor_json"]
                and anchor_after.get("generation") == anchor_item["generation"]
            ):
                return {"store_id": store_id, "intent_id": intent_id, "status": "COMMITTED", "proof_id": proof_id}  # noqa: E501
            raise
        return {"store_id": store_id, "intent_id": intent_id, "status": "COMMITTED", "proof_id": proof_id}  # noqa: E501

    def fence_intent(self, *, store_id: str, intent_id: str, proof: dict[str, Any]) -> dict[str, Any]:  # noqa: E501
        store_id, intent_id = _valid_id(store_id, "store ID"), _valid_id(intent_id, "intent ID")
        intent = self._get_intent(store_id, intent_id)
        state = intent.get("status", {}).get("S")
        if state == "FENCED":
            proof_id = _proof_id(proof)
            if self._verify_replay(
                proof,
                stored_proof_json=intent.get("transition_proof_json", {}).get("S"),
                stored_proof_id=intent.get("fence_proof_id", {}).get("S"),
            ):
                return {
                    "store_id": store_id, "intent_id": intent_id,
                    "status": "FENCED", "proof_id": proof_id,
                }
            raise IntentConflict("conflicting fence replay")
        if state != "OPEN":
            raise IntentConflict("only open intents may be fenced")
        proof_id = self._verify_proof(
            proof, self._proof_claims(
                intent, action="fence", token=int(intent["fencing_token"]["N"])
            )
        )
        pointer = self._read(self.intent_table, self._intent_key(store_id, _CURRENT))
        if not pointer or pointer.get("current_intent_id", {}).get("S") != intent_id:
            raise IntentConflict("intent is no longer current")
        updated_intent = {
            **intent,
            "status": {"S": "FENCED"},
            "fence_proof_id": {"S": proof_id},
            "transition_proof_json": {"S": _canonical(proof)},
            "fenced_token": {"N": str(int(pointer["fence_counter"]["N"]) + 1)},
            "transition_version": {"N": str(int(intent["transition_version"]["N"]) + 1)},
        }
        updated_pointer = {
            **pointer,
            "status": {"S": "FENCED"},
            "last_transition_proof_id": {"S": proof_id},
            "fence_counter": {"N": str(int(pointer["fence_counter"]["N"]) + 1)},
            "transition_version": {"N": str(int(pointer["transition_version"]["N"]) + 1)},
        }
        try:
            self._transact([
                {"Put": {"TableName": self.intent_table, "Item": updated_intent,
                    "ConditionExpression": "#status = :open AND #version = :version",
                    "ExpressionAttributeNames": {"#status": "status", "#version": "transition_version"},  # noqa: E501
                    "ExpressionAttributeValues": {":open": {"S": "OPEN"}, ":version": intent["transition_version"]}}},  # noqa: E501
                {"Put": {"TableName": self.intent_table, "Item": updated_pointer,
                    "ConditionExpression": "#status = :open AND #current = :intent AND #version = :version",  # noqa: E501
                    "ExpressionAttributeNames": {"#status": "status", "#current": "current_intent_id", "#version": "transition_version"},  # noqa: E501
                    "ExpressionAttributeValues": {":open": {"S": "OPEN"}, ":intent": {"S": intent_id}, ":version": pointer["transition_version"]}}},  # noqa: E501
            ], token=f"fence:{store_id}:{intent_id}:{proof_id}")
        except IntentUnavailable:
            recovered = self._read(self.intent_table, self._intent_key(store_id, intent_id))
            current_pointer = self._read(self.intent_table, self._intent_key(store_id, _CURRENT))
            if (
                recovered and recovered.get("status", {}).get("S") == "FENCED"
                and recovered.get("fence_proof_id", {}).get("S") == proof_id
                and current_pointer and current_pointer.get("last_transition_proof_id", {}).get("S") == proof_id  # noqa: E501
            ):
                return {"store_id": store_id, "intent_id": intent_id, "status": "FENCED", "proof_id": proof_id}  # noqa: E501
            raise
        return {"store_id": store_id, "intent_id": intent_id, "status": "FENCED", "proof_id": proof_id}  # noqa: E501

    def abandon_intent(self, *, store_id: str, intent_id: str, proof: dict[str, Any]) -> dict[str, Any]:  # noqa: E501
        store_id, intent_id = _valid_id(store_id, "store ID"), _valid_id(intent_id, "intent ID")
        intent = self._get_intent(store_id, intent_id)
        state = intent.get("status", {}).get("S")
        if state == "ABANDONED":
            proof_id = _proof_id(proof)
            if self._verify_replay(
                proof,
                stored_proof_json=intent.get("transition_proof_json", {}).get("S"),
                stored_proof_id=intent.get("abandon_proof_id", {}).get("S"),
            ):
                return {
                    "store_id": store_id, "intent_id": intent_id,
                    "status": "ABANDONED", "proof_id": proof_id,
                }
            raise IntentConflict("conflicting abandon replay")
        if state != "FENCED" or not intent.get("fence_proof_id"):
            raise IntentConflict("abandonment requires an already witnessed fence")
        proof_id = self._verify_proof(
            proof, self._proof_claims(
                intent, action="abandon", token=int(intent["fenced_token"]["N"])
            )
        )
        pointer = self._read(self.intent_table, self._intent_key(store_id, _CURRENT))
        if not pointer or pointer.get("current_intent_id", {}).get("S") != intent_id or pointer.get("status", {}).get("S") != "FENCED":  # noqa: E501
            raise IntentConflict("fenced intent is no longer current")
        updated_intent = {**intent, "status": {"S": "ABANDONED"}, "abandon_proof_id": {"S": proof_id}, "transition_proof_json": {"S": _canonical(proof)},  # noqa: E501
            "transition_version": {"N": str(int(intent["transition_version"]["N"]) + 1)}}
        updated_pointer = {**pointer, "status": {"S": "ABANDONED"}, "last_transition_proof_id": {"S": proof_id},  # noqa: E501
            "transition_version": {"N": str(int(pointer["transition_version"]["N"]) + 1)}}
        try:
            self._transact([
                {"Put": {"TableName": self.intent_table, "Item": updated_intent,
                    "ConditionExpression": "#status = :fenced AND #version = :version",
                    "ExpressionAttributeNames": {"#status": "status", "#version": "transition_version"},  # noqa: E501
                    "ExpressionAttributeValues": {":fenced": {"S": "FENCED"}, ":version": intent["transition_version"]}}},  # noqa: E501
                {"Put": {"TableName": self.intent_table, "Item": updated_pointer,
                    "ConditionExpression": "#status = :fenced AND #current = :intent AND #version = :version",  # noqa: E501
                    "ExpressionAttributeNames": {"#status": "status", "#current": "current_intent_id", "#version": "transition_version"},  # noqa: E501
                    "ExpressionAttributeValues": {":fenced": {"S": "FENCED"}, ":intent": {"S": intent_id}, ":version": pointer["transition_version"]}}},  # noqa: E501
            ], token=f"abandon:{store_id}:{intent_id}:{proof_id}")
        except IntentUnavailable:
            recovered = self._read(self.intent_table, self._intent_key(store_id, intent_id))
            current_pointer = self._read(self.intent_table, self._intent_key(store_id, _CURRENT))
            if (
                recovered and recovered.get("status", {}).get("S") == "ABANDONED"
                and recovered.get("abandon_proof_id", {}).get("S") == proof_id
                and current_pointer and current_pointer.get("last_transition_proof_id", {}).get("S") == proof_id  # noqa: E501
            ):
                return {"store_id": store_id, "intent_id": intent_id, "status": "ABANDONED", "proof_id": proof_id}  # noqa: E501
            raise
        return {"store_id": store_id, "intent_id": intent_id, "status": "ABANDONED", "proof_id": proof_id}  # noqa: E501
