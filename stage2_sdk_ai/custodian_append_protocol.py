"""Isolated reference protocol for authenticated, atomic custodian event appends.

This in-memory backend is for tests and protocol qualification only; it is not a
production durable store.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import re
import threading
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Callable, Optional

from . import publication_audit_schema as schema

ZERO_HASH = "0" * 64
MAX_BATCH_SIZE = 100
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_BODY_FIELDS = {
    "schema_version",
    "store_id",
    "authority",
    "action",
    "approval_id",
    "actor",
    "scope_sha256",
    "details",
}
_SINK_FIELDS = {
    "producer_identity",
    "producer_key_id",
    "seq",
    "previous_hash",
    "event_time",
    "hash",
}


class AppendProtocolError(ValueError):
    """Request violates the append protocol contract."""


class AuthenticationError(PermissionError):
    """Credential could not be authenticated."""


class AuthorizationError(PermissionError):
    """Authenticated producer is not authorized for this append."""


class IdempotencyConflict(AppendProtocolError):
    """Idempotency key or transition identity was reused inconsistently."""


class StorageCommitError(RuntimeError):
    """Backend could not atomically commit the append batch."""


@dataclass(frozen=True)
class Principal:
    producer_identity: str
    producer_key_id: str


@dataclass(frozen=True)
class EventSubmission:
    transition_id: str
    idempotency_key: str
    body: dict[str, Any]


@dataclass(frozen=True)
class _Prepared:
    transition_id: str
    idempotency_key: str
    fingerprint: str
    event: dict[str, Any]


class Ed25519ReceiptSigner:
    """Ed25519 signer for receipt claims; private-key custody is external."""

    def __init__(self, key_id: str, private_key: Any):
        if not isinstance(key_id, str) or not _ID.fullmatch(key_id):
            raise AppendProtocolError("invalid receipt signing key ID")
        try:
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        except ImportError as exc:  # pragma: no cover - dependency is required by package
            raise AppendProtocolError("Ed25519 support is unavailable") from exc
        if not isinstance(private_key, Ed25519PrivateKey):
            raise AppendProtocolError("receipt signer must use Ed25519")
        self.key_id = key_id
        self._private_key = private_key

    def sign(self, claims: dict[str, Any]) -> dict[str, Any]:
        signature = self._private_key.sign(
            schema.RECEIPT_HASH_DOMAIN + schema.canonicalize(claims)
        )
        import base64

        return {
            "alg": "Ed25519",
            "kid": self.key_id,
            "claims": claims,
            "signature": base64.urlsafe_b64encode(signature).decode("ascii").rstrip("="),
        }


class InMemoryCustodianStore:
    """Lock-protected reference backend; state is process-memory only."""

    def __init__(self):
        self._lock = threading.RLock()
        self._events: dict[tuple[str, str], list[dict[str, Any]]] = {}
        self._idempotency: dict[tuple[str, str, str], tuple[str, str, dict[str, Any]]] = {}
        self._transitions: dict[tuple[str, str, str], tuple[str, dict[str, Any]]] = {}

    def read_events(self, store_id: str, authority: str) -> list[dict[str, Any]]:
        with self._lock:
            return copy.deepcopy(self._events.get((store_id, authority), []))

    def atomic_append(
        self,
        store_id: str,
        authority: str,
        producer_identity: str,
        prepared: list[_Prepared],
        receipt_factory: Callable[[list[dict[str, Any]], str], dict[str, Any]],
    ) -> dict[str, Any]:
        """Run replay checks, build, and commit while holding the store lock."""
        with self._lock:
            idem_keys = [
                (store_id, producer_identity, item.idempotency_key)
                for item in prepared
            ]
            transition_keys = [
                (store_id, producer_identity, item.transition_id)
                for item in prepared
            ]
            old_idem = [self._idempotency.get(key) for key in idem_keys]
            old_transitions = [self._transitions.get(key) for key in transition_keys]
            if any(old_idem) or any(old_transitions):
                # Exact full-batch replay only. Partial replay is deliberately
                # rejected so a retry cannot accidentally append a suffix.
                if not all(old_idem) or not all(old_transitions):
                    raise IdempotencyConflict("mixed replay/new append is not allowed")
                if any(
                    entry[0] != item.fingerprint
                    or entry[1] != item.transition_id
                    for entry, item in zip(old_idem, prepared)
                ):
                    raise IdempotencyConflict("idempotency key content conflict")
                if any(
                    entry[0] != item.fingerprint
                    for entry, item in zip(old_transitions, prepared)
                ):
                    raise IdempotencyConflict("transition identity content conflict")
                receipts = [entry[2] for entry in old_idem]
                first = receipts[0]
                if any(receipt != first for receipt in receipts):
                    raise IdempotencyConflict("replay keys do not belong to one original batch")
                claims = first.get("claims") if isinstance(first, dict) else None
                expected_keys = [item.idempotency_key for item in prepared]
                expected_transitions = [item.transition_id for item in prepared]
                if (
                    not isinstance(claims, dict)
                    or claims.get("event_count") != len(prepared)
                    or claims.get("idempotency_keys") != expected_keys
                    or claims.get("transition_ids") != expected_transitions
                ):
                    raise IdempotencyConflict("replay does not match the original complete batch")
                return copy.deepcopy(first)

            events, receipt = receipt_factory(
                self._events.get((store_id, authority), []), ZERO_HASH
            )
            # All mutation is performed together, after event and receipt
            # construction succeeds. Production backend must guarantee durable
            # transaction semantics equivalent to this atomic operation.
            self.commit_batch(
                store_id,
                authority,
                producer_identity,
                prepared,
                events,
                copy.deepcopy(receipt),
            )
            return copy.deepcopy(receipt)

    def commit_batch(
        self,
        store_id: str,
        authority: str,
        producer_identity: str,
        prepared: list[_Prepared],
        events: list[dict[str, Any]],
        receipt: dict[str, Any],
    ) -> None:
        """Atomic reference commit; can be fault-injected in tests."""
        key = (store_id, authority)
        current = self._events.get(key, [])
        updated = current + copy.deepcopy(events)
        idem_updates = {
            (store_id, producer_identity, item.idempotency_key): (
                item.fingerprint,
                item.transition_id,
                receipt,
            )
            for item in prepared
        }
        transition_updates = {
            (store_id, producer_identity, item.transition_id): (
                item.fingerprint,
                receipt,
            )
            for item in prepared
        }
        self._events[key] = updated
        self._idempotency.update(idem_updates)
        self._transitions.update(transition_updates)


class CustodianAppendProtocol:
    """Authenticated append protocol with sink-owned chain fields and receipts."""

    def __init__(
        self,
        *,
        store: InMemoryCustodianStore,
        authenticate: Callable[[Any], Principal],
        authorize: Callable[[Principal, str, str, tuple[EventSubmission, ...]], None],
        signer: Ed25519ReceiptSigner,
        clock: Callable[[], int],
        max_batch_size: int = MAX_BATCH_SIZE,
    ):
        if isinstance(max_batch_size, bool) or not isinstance(max_batch_size, int):
            raise AppendProtocolError("max batch size must be an integer")
        if not 1 <= max_batch_size <= MAX_BATCH_SIZE:
            raise AppendProtocolError("max batch size outside configured bounds")
        self.store = store
        self.authenticate = authenticate
        self.authorize = authorize
        self.signer = signer
        self.clock = clock
        self.max_batch_size = max_batch_size

    def append(
        self,
        store_id: str,
        authority: str,
        submissions: Iterable[EventSubmission],
        *,
        credential: Any,
    ) -> dict[str, Any]:
        try:
            principal = self.authenticate(credential)
        except AuthenticationError:
            raise
        except Exception as exc:
            raise AuthenticationError("producer authentication failed") from exc
        if not isinstance(principal, Principal):
            raise AuthenticationError("authenticator returned invalid principal")
        try:
            submissions = tuple(submissions)
        except TypeError as exc:
            raise AppendProtocolError("submissions must be an iterable batch") from exc
        if not isinstance(store_id, str) or not _ID.fullmatch(store_id):
            raise AppendProtocolError("invalid store ID")
        if not isinstance(authority, str) or authority not in {"main", "sandbox"}:
            raise AppendProtocolError("invalid authority")
        if not submissions or len(submissions) > self.max_batch_size:
            raise AppendProtocolError("batch size is empty or exceeds configured limit")
        _validate_principal(principal)
        self.authorize(principal, store_id, authority, submissions)

        seen_keys: set[str] = set()
        seen_transitions: set[str] = set()
        prepared_bodies: list[tuple[str, str, dict[str, Any], str]] = []
        for submission in submissions:
            if not isinstance(submission, EventSubmission):
                raise AppendProtocolError("submission must use EventSubmission")
            transition = _validate_id(submission.transition_id, "transition ID")
            idem = _validate_id(submission.idempotency_key, "idempotency key")
            if idem in seen_keys or transition in seen_transitions:
                raise AppendProtocolError("duplicate idempotency key or transition in batch")
            seen_keys.add(idem)
            seen_transitions.add(transition)
            if not isinstance(submission.body, dict):
                raise AppendProtocolError("event body must be an object")
            if set(submission.body) & _SINK_FIELDS:
                raise AppendProtocolError("caller supplied sink-owned event fields")
            if set(submission.body) != _BODY_FIELDS:
                raise AppendProtocolError("event body has missing or unknown fields")
            if (
                submission.body["store_id"] != store_id
                or submission.body["authority"] != authority
            ):
                raise AppendProtocolError("event body store/authority mismatch")
            # Canonicalization validates bounded JSON values before fingerprinting.
            try:
                body_bytes = schema.canonicalize(submission.body)
                body_snapshot = schema.parse_json(body_bytes)
            except schema.AuditSchemaError as exc:
                raise AppendProtocolError("event body fails canonical schema validation") from exc
            fingerprint_claims = {
                "producer_identity": principal.producer_identity,
                "producer_key_id": principal.producer_key_id,
                "store_id": store_id,
                "authority": authority,
                "transition_id": transition,
                "idempotency_key": idem,
                "body": body_snapshot,
            }
            fingerprint = hashlib.sha256(
                schema.RECEIPT_HASH_DOMAIN + schema.canonicalize(fingerprint_claims)
            ).hexdigest()
            prepared_bodies.append((transition, idem, body_snapshot, fingerprint))

        # Replay identity metadata must be available to the backend before it
        # enters the serialized transaction; event envelopes are filled later.
        prepared = [
            _Prepared(transition, idem, fingerprint, {})
            for transition, idem, _body, fingerprint in prepared_bodies
        ]

        def build(current_events: list[dict[str, Any]], _unused: str):
            previous_hash = current_events[-1]["hash"] if current_events else ZERO_HASH
            next_seq = len(current_events) + 1
            new_events = []
            for index, (transition, idem, body, fingerprint) in enumerate(prepared_bodies):
                event = {
                    **body,
                    "seq": next_seq,
                    "previous_hash": previous_hash,
                    "producer_identity": principal.producer_identity,
                    "producer_key_id": principal.producer_key_id,
                    "event_time": _trusted_time(self.clock),
                }
                event["hash"] = schema.event_hash(event)
                try:
                    schema.validate_event(event, store_id=store_id, authority=authority)
                except schema.AuditSchemaError as exc:
                    raise AppendProtocolError("event fails canonical schema validation") from exc
                prepared[index] = _Prepared(transition, idem, fingerprint, event)
                new_events.append(event)
                previous_hash = event["hash"]
                next_seq += 1

            batch_digest = hashlib.sha256(
                schema.RECEIPT_HASH_DOMAIN + schema.canonicalize(new_events)
            ).hexdigest()
            receipt_id = str(uuid.uuid4())
            commit_time = _trusted_time(self.clock)
            claims = {
                "schema_version": 1,
                "signing_key_id": self.signer.key_id,
                "store_id": store_id,
                "authority": authority,
                "producer_identity": principal.producer_identity,
                "producer_key_id": principal.producer_key_id,
                "seq_start": new_events[0]["seq"],
                "seq_end": new_events[-1]["seq"],
                "event_count": len(new_events),
                "previous_hash": new_events[0]["previous_hash"],
                "head_hash": new_events[-1]["hash"],
                "batch_digest": batch_digest,
                "idempotency_keys": [item[1] for item in prepared_bodies],
                "transition_ids": [item[0] for item in prepared_bodies],
                "commit_time": commit_time,
                "commit_outcome": "atomic_commit_reference",
                "receipt_id": receipt_id,
            }
            receipt = self.signer.sign(claims)
            return new_events, receipt

        # Backend calls factory and commits under its per-store serialization.
        return self.store.atomic_append(
            store_id, authority, principal.producer_identity, prepared, build
        )


def verify_receipt(
    receipt: Any,
    trusted_public_keys: dict[str, Any],
    *,
    expected_store_id: Optional[str] = None,  # noqa: UP045
    expected_authority: Optional[str] = None,  # noqa: UP045
) -> bool:
    """Verify receipt envelope, exact claims, trusted signer and signature."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    wrapper_fields = {"alg", "kid", "claims", "signature"}
    claim_fields = {
        "schema_version",
        "signing_key_id",
        "store_id",
        "authority",
        "producer_identity",
        "producer_key_id",
        "seq_start",
        "seq_end",
        "event_count",
        "previous_hash",
        "head_hash",
        "batch_digest",
        "idempotency_keys",
        "transition_ids",
        "commit_time",
        "commit_outcome",
        "receipt_id",
    }
    try:
        if not isinstance(receipt, dict) or set(receipt) != wrapper_fields:
            return False
        claims = receipt["claims"]
        kid = receipt["kid"]
        if (
            receipt["alg"] != "Ed25519"
            or not isinstance(claims, dict)
            or set(claims) != claim_fields
            or kid != claims["signing_key_id"]
            or kid not in trusted_public_keys
            or claims["schema_version"] != 1
            or isinstance(claims["schema_version"], bool)
            or not _ID.fullmatch(claims["store_id"])
            or not _ID.fullmatch(claims["signing_key_id"])
            or not _ID.fullmatch(claims["producer_identity"])
            or not _ID.fullmatch(claims["producer_key_id"])
            or claims["authority"] not in {"main", "sandbox"}
            or claims["commit_outcome"] != "atomic_commit_reference"
            or isinstance(claims["event_count"], bool)
            or not isinstance(claims["event_count"], int)
            or claims["event_count"] <= 0
            or not isinstance(claims["idempotency_keys"], list)
            or not isinstance(claims["transition_ids"], list)
            or not isinstance(claims["seq_start"], int)
            or isinstance(claims["seq_start"], bool)
            or not isinstance(claims["seq_end"], int)
            or isinstance(claims["seq_end"], bool)
            or claims["seq_start"] < 1
            or claims["seq_end"] > schema.MAX_SAFE_INTEGER
            or claims["seq_start"] > schema.MAX_SAFE_INTEGER
            or claims["event_count"] > schema.MAX_SAFE_INTEGER
            or claims["seq_end"] < claims["seq_start"]
            or claims["event_count"] != len(claims["idempotency_keys"])
            or claims["event_count"] != len(claims["transition_ids"])
            or claims["seq_end"] - claims["seq_start"] + 1 != claims["event_count"]
            or not all(_ID.fullmatch(value) for value in claims["idempotency_keys"])
            or not all(_ID.fullmatch(value) for value in claims["transition_ids"])
            or len(set(claims["idempotency_keys"])) != len(claims["idempotency_keys"])
            or len(set(claims["transition_ids"])) != len(claims["transition_ids"])
            or not all(
                _HASH.fullmatch(claims[field])
                for field in ("previous_hash", "head_hash", "batch_digest")
            )
            or not _ID.fullmatch(claims["receipt_id"])
            or not isinstance(claims["commit_time"], int)
            or isinstance(claims["commit_time"], bool)
            or claims["commit_time"] < 0
            or not isinstance(claims["commit_time"], int)
            or claims["commit_time"] > schema.MAX_SAFE_INTEGER
        ):
            return False
        if expected_store_id is not None and claims["store_id"] != expected_store_id:
            return False
        if expected_authority is not None and claims["authority"] != expected_authority:
            return False
        key = trusted_public_keys[kid]
        if not isinstance(key, Ed25519PublicKey):
            return False
        encoded = receipt["signature"]
        if not isinstance(encoded, str):
            return False
        if not re.fullmatch(r"[A-Za-z0-9_-]{86}", encoded):
            return False
        signature = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
        key.verify(signature, schema.RECEIPT_HASH_DOMAIN + schema.canonicalize(claims))
        return True
    except (
        KeyError,
        TypeError,
        ValueError,
        OverflowError,
        InvalidSignature,
        AppendProtocolError,
        schema.AuditSchemaError,
    ):
        return False


def _validate_principal(principal: Principal) -> None:
    _validate_id(principal.producer_identity, "producer identity")
    _validate_id(principal.producer_key_id, "producer key ID")


def _validate_id(value: Any, label: str) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise AppendProtocolError(f"invalid {label}")
    return value


def _trusted_time(clock: Callable[[], int]) -> int:
    value = clock()
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or value < 0
        or value > schema.MAX_SAFE_INTEGER
    ):
        raise AppendProtocolError("trusted clock returned invalid time")
    return value


_HASH = re.compile(r"^[0-9a-f]{64}$")
