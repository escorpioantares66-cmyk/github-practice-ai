"""Isolated reference protocol for request-bound custodian barriers.

This implementation is in-memory and test-only. It does not establish production
linearizability, durable challenge consumption, trusted time, or key custody.
"""
from __future__ import annotations

import base64
import copy
import hmac
import math
import re
import threading
import uuid
from dataclasses import dataclass
from typing import Any, Callable

from . import publication_audit_schema as schema

MAX_SAFE_INTEGER = schema.MAX_SAFE_INTEGER
MAX_BARRIER_LIFETIME_SECONDS = 300
MAX_ACTION_BARRIER_AGE_SECONDS = 60
MAX_CLOCK_SKEW_SECONDS = 5
_NONCE_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")


class BarrierError(ValueError):
    """Invalid barrier request or barrier protocol operation."""


class AuthenticationError(PermissionError):
    """Credential authentication failed."""


class AuthorizationError(PermissionError):
    """Caller is not authorized for requested barrier scope."""


class ReplayError(BarrierError):
    """Request ID or challenge nonce was reused inconsistently."""


@dataclass(frozen=True)
class Principal:
    identity: str


@dataclass(frozen=True)
class BarrierRequest:
    schema_version: int
    store_id: str
    authority: str
    request_id: str
    operation: str
    nonce: str
    receipt_lower_bound: int = 0


def _valid_id(value: Any) -> bool:
    return isinstance(value, str) and _ID_RE.fullmatch(value) is not None


def _decode_nonce(value: Any) -> bytes:
    if not isinstance(value, str) or not _NONCE_RE.fullmatch(value):
        raise BarrierError("nonce must be canonical base64url for 32 bytes")
    try:
        decoded = base64.urlsafe_b64decode(value + "=")
    except (ValueError, TypeError) as exc:
        raise BarrierError("invalid nonce encoding") from exc
    if len(decoded) != 32 or base64.urlsafe_b64encode(decoded).decode("ascii").rstrip("=") != value:
        raise BarrierError("nonce must encode exactly 256 bits")
    return decoded


def _validate_request(req: Any) -> BarrierRequest:
    if not isinstance(req, BarrierRequest):
        raise BarrierError("request must be a BarrierRequest")
    if isinstance(req.schema_version, bool) or req.schema_version != 1:
        raise BarrierError("unsupported request schema version")
    for field in ("store_id", "authority", "request_id", "operation"):
        if not _valid_id(getattr(req, field)):
            raise BarrierError(f"invalid {field}")
    _decode_nonce(req.nonce)
    floor = req.receipt_lower_bound
    if isinstance(floor, bool) or not isinstance(floor, int) or not 0 <= floor <= MAX_SAFE_INTEGER:
        raise BarrierError("receipt lower bound must be a safe non-negative integer")
    return req


def _request_fingerprint(req: BarrierRequest) -> bytes:
    return schema.canonicalize({
        "schema_version": req.schema_version,
        "store_id": req.store_id,
        "authority": req.authority,
        "request_id": req.request_id,
        "operation": req.operation,
        "nonce": req.nonce,
        "receipt_lower_bound": req.receipt_lower_bound,
    })


def sign_claims(claims: dict[str, Any], private_key: Any, *, domain: bytes) -> dict[str, Any]:
    """Sign test claims using Ed25519 and a caller-supplied domain label."""
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    except ImportError as exc:  # pragma: no cover
        raise BarrierError("Ed25519 support unavailable") from exc
    if not isinstance(private_key, Ed25519PrivateKey):
        raise BarrierError("signing key must be Ed25519")
    signature = private_key.sign(domain + schema.canonicalize(claims))
    return {
        "alg": "Ed25519",
        "kid": claims.get("key_id"),
        "claims": copy.deepcopy(claims),
        "signature": base64.urlsafe_b64encode(signature).decode("ascii").rstrip("="),
    }


class Ed25519BarrierSigner:
    """Reference signer; private-key custody must be provided externally."""

    def __init__(self, key_id: str, private_key: Any):
        if not _valid_id(key_id):
            raise BarrierError("invalid barrier signing key ID")
        self.key_id = key_id
        self._private_key = private_key

    def sign(self, claims: dict[str, Any]) -> dict[str, Any]:
        claims = copy.deepcopy(claims)
        claims["key_id"] = self.key_id
        return sign_claims(claims, self._private_key, domain=schema.BARRIER_HASH_DOMAIN)


class BarrierProtocol:
    """Issue signed barriers using a store's linearizable high-water capture port."""

    def __init__(
        self,
        *,
        store: Any,
        authenticate: Callable[[Any], Principal],
        authorize: Callable[[Principal, str, str, str], None],
        signer: Ed25519BarrierSigner,
        clock: Callable[[], int],
        clock_health: Callable[[], bool],
        max_lifetime_seconds: int = MAX_BARRIER_LIFETIME_SECONDS,
    ):
        if isinstance(max_lifetime_seconds, bool) or not isinstance(max_lifetime_seconds, int):
            raise BarrierError("barrier lifetime must be an integer")
        if not 1 <= max_lifetime_seconds <= MAX_BARRIER_LIFETIME_SECONDS:
            raise BarrierError("barrier lifetime exceeds protocol bound")
        self.store = store
        self.authenticate = authenticate
        self.authorize = authorize
        self.signer = signer
        self.clock = clock
        self.clock_health = clock_health
        self.max_lifetime_seconds = max_lifetime_seconds
        self._lock = threading.RLock()
        self._requests: dict[str, tuple[bytes, dict[str, Any]]] = {}
        self._nonces: dict[str, str] = {}

    def issue(self, request: BarrierRequest, *, credential: Any) -> dict[str, Any]:
        req = _validate_request(request)
        principal = self.authenticate(credential)
        if not isinstance(principal, Principal) or not _valid_id(principal.identity):
            raise AuthenticationError("authentication returned an invalid principal")
        self.authorize(principal, req.store_id, req.authority, req.operation)
        fingerprint = _request_fingerprint(req)
        # Serialize request/nonce consumption and barrier capture in this process.
        with self._lock:
            existing = self._requests.get(req.request_id)
            if existing is not None:
                if not hmac.compare_digest(existing[0], fingerprint):
                    raise ReplayError("request ID reused with changed binding")
                return copy.deepcopy(existing[1])
            prior_request = self._nonces.get(req.nonce)
            if prior_request is not None and prior_request != req.request_id:
                raise ReplayError("challenge nonce was already consumed")
            high, head_hash = self.store.capture_barrier(req.store_id, req.authority)
            if (
                isinstance(high, bool)
                or not isinstance(high, int)
                or not 0 <= high <= MAX_SAFE_INTEGER
            ):
                raise BarrierError("custodian returned an invalid high-water sequence")
            if not isinstance(head_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", head_hash):
                raise BarrierError("custodian returned an invalid high-water hash")
            if req.receipt_lower_bound > high:
                raise BarrierError("barrier high-water is below receipt lower bound")
            if self.clock_health() is not True:
                raise BarrierError("custodian clock health is not trusted")
            issued = self.clock()
            if (
                isinstance(issued, bool)
                or not isinstance(issued, int)
                or not 0 <= issued <= MAX_SAFE_INTEGER
            ):
                raise BarrierError("trusted clock returned an invalid timestamp")
            lifetime = (
                min(self.max_lifetime_seconds, MAX_ACTION_BARRIER_AGE_SECONDS)
                if req.operation == "action_execution" else self.max_lifetime_seconds
            )
            if issued + lifetime > MAX_SAFE_INTEGER:
                raise BarrierError("barrier expiry exceeds safe timestamp range")
            claims = {
                "schema_version": 1,
                "barrier_id": str(uuid.uuid4()),
                "custodian_id": principal.identity,
                "store_id": req.store_id,
                "authority": req.authority,
                "request_id": req.request_id,
                "operation": req.operation,
                "nonce": req.nonce,
                "high_water_seq": high,
                "high_water_hash": head_hash,
                "receipt_lower_bound": req.receipt_lower_bound,
                "issued_at": issued,
                "expires_at": issued + lifetime,
                "clock_health": "healthy",
                "key_id": self.signer.key_id,
            }
            barrier = self.signer.sign(claims)
            self._requests[req.request_id] = (fingerprint, copy.deepcopy(barrier))
            self._nonces[req.nonce] = req.request_id
            return copy.deepcopy(barrier)


def verify_barrier(
    barrier: Any,
    trusted_keys: dict[str, Any],
    *,
    expected_request: BarrierRequest,
    now: int,
    clock_uncertainty_seconds: int | float,
    clock_skew_seconds: int | float = 0,
    max_clock_skew_seconds: int = MAX_CLOCK_SKEW_SECONDS,
    max_clock_uncertainty_seconds: int = MAX_CLOCK_SKEW_SECONDS,
    max_age_seconds: int = MAX_BARRIER_LIFETIME_SECONDS,
    clock_healthy: bool = True,
    monotonic_epoch_matches: bool = True,
) -> bool:
    """Return false on any invalid signature, binding, freshness, or clock condition."""
    try:
        req = _validate_request(expected_request)
        if not isinstance(barrier, dict) or set(barrier) != {"alg", "kid", "claims", "signature"}:
            return False
        if barrier["alg"] != "Ed25519" or not isinstance(barrier["kid"], str):
            return False
        claims = barrier["claims"]
        required = {
            "schema_version", "barrier_id", "custodian_id", "store_id", "authority",
            "request_id", "operation", "nonce", "high_water_seq", "high_water_hash",
            "receipt_lower_bound", "issued_at", "expires_at", "clock_health", "key_id",
        }
        if not isinstance(claims, dict) or set(claims) != required:
            return False
        if claims["schema_version"] != 1 or isinstance(claims["schema_version"], bool):
            return False
        if claims["key_id"] != barrier["kid"] or claims["clock_health"] != "healthy":
            return False
        key = trusted_keys.get(barrier["kid"])
        if key is None:
            return False
        signature = barrier["signature"]
        if not isinstance(signature, str):
            return False
        raw_signature = base64.urlsafe_b64decode(signature + "=" * ((4 - len(signature) % 4) % 4))
        key.verify(raw_signature, schema.BARRIER_HASH_DOMAIN + schema.canonicalize(claims))
        for field in ("barrier_id", "custodian_id"):
            if not _valid_id(claims[field]):
                return False
        expected = {
            "store_id": req.store_id,
            "authority": req.authority,
            "request_id": req.request_id,
            "operation": req.operation,
            "nonce": req.nonce,
            "receipt_lower_bound": req.receipt_lower_bound,
        }
        if any(claims.get(field) != value for field, value in expected.items()):
            return False
        high = claims["high_water_seq"]
        floor = claims["receipt_lower_bound"]
        issued = claims["issued_at"]
        expires = claims["expires_at"]
        for value in (high, floor, issued, expires):
            if (
                isinstance(value, bool)
                or not isinstance(value, int)
                or not 0 <= value <= MAX_SAFE_INTEGER
            ):
                return False
        if high < floor or not isinstance(claims["high_water_hash"], str):
            return False
        if not re.fullmatch(r"[0-9a-f]{64}", claims["high_water_hash"]):
            return False
        if not isinstance(now, int) or isinstance(now, bool) or now < 0:
            return False
        if not clock_healthy or not monotonic_epoch_matches:
            return False
        if (
            isinstance(clock_uncertainty_seconds, bool)
            or not isinstance(clock_uncertainty_seconds, (int, float))
            or not math.isfinite(clock_uncertainty_seconds)
            or clock_uncertainty_seconds < 0
            or clock_uncertainty_seconds > max_clock_uncertainty_seconds
            or isinstance(clock_skew_seconds, bool)
            or not isinstance(clock_skew_seconds, (int, float))
            or not math.isfinite(clock_skew_seconds)
            or abs(clock_skew_seconds) > max_clock_skew_seconds
            or isinstance(max_clock_uncertainty_seconds, bool)
            or not isinstance(max_clock_uncertainty_seconds, (int, float))
            or not math.isfinite(max_clock_uncertainty_seconds)
            or max_clock_uncertainty_seconds < 0
            or isinstance(max_clock_skew_seconds, bool)
            or not isinstance(max_clock_skew_seconds, int)
            or max_clock_skew_seconds < 0
            or isinstance(max_age_seconds, bool)
            or not isinstance(max_age_seconds, int)
            or not 1 <= max_age_seconds <= MAX_BARRIER_LIFETIME_SECONDS
        ):
            return False
        verifier_age_limit = (
            min(max_age_seconds, MAX_ACTION_BARRIER_AGE_SECONDS)
            if req.operation == "action_execution"
            else max_age_seconds
        )
        lifetime = expires - issued
        if (
            lifetime <= 0
            or lifetime > verifier_age_limit
            or lifetime > MAX_BARRIER_LIFETIME_SECONDS
        ):
            return False
        if now + clock_skew_seconds - clock_uncertainty_seconds < issued:
            return False
        if now + clock_skew_seconds + clock_uncertainty_seconds >= expires:
            return False
        return True
    except Exception:
        return False
