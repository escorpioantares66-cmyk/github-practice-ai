"""Broker-owned Ed25519 verification and strict public-key trust registries.

Private signing keys are deliberately not supported by this module. Registry
documents contain public keys only and are loaded from broker-controlled paths.
"""
from __future__ import annotations

import base64
import binascii
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_B64URL = re.compile(r"^[A-Za-z0-9_-]+$")
_PUBLISHER_DOMAIN = b"F03-N3-PUBLISHER-TRANSITION-PROOF-V1\n"
_CUSTODIAN_DOMAIN = b"F03-N3-CUSTODIAN-TRANSITION-WITNESS-V1\n"
_PROOF_FIELDS = {
    "schema_version", "claims", "publisher_signature", "custodian_signature"
}
_CLAIM_FIELDS = {
    "action", "store_id", "intent_id", "expected_generation",
    "transition_version", "fencing_token", "anchor_sha256",
    "proposed_anchor_sha256", "issued_at", "nonce",
}
_SIGNATURE_FIELDS = {"alg", "kid", "signature"}


class TrustConfigurationError(ValueError):
    """A trust registry or proof violates the configured security contract."""


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise TrustConfigurationError("duplicate JSON object key")
        result[key] = value
    return result


def _canonical(value: Any) -> bytes:
    try:
        return json.dumps(
            value, sort_keys=True, separators=(",", ":"),
            ensure_ascii=False, allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError) as exc:
        raise TrustConfigurationError("value cannot be canonically encoded") from exc


def _decode_b64url(value: Any, *, expected_length: int) -> bytes:
    if not isinstance(value, str) or not _B64URL.fullmatch(value):
        raise TrustConfigurationError("invalid unpadded base64url value")
    try:
        decoded = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except (ValueError, binascii.Error) as exc:
        raise TrustConfigurationError("invalid base64url encoding") from exc
    if len(decoded) != expected_length or _b64url(decoded) != value:
        raise TrustConfigurationError("base64url value has invalid length or encoding")
    return decoded


def _b64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


@dataclass(frozen=True)
class TrustedEd25519Key:
    kid: str
    public_key_bytes: bytes
    status: str

    def verify(self, signature: bytes, message: bytes) -> None:
        if self.status != "active":
            raise TrustConfigurationError("signing key is not active")
        try:
            Ed25519PublicKey.from_public_bytes(self.public_key_bytes).verify(
                signature, message
            )
        except (InvalidSignature, ValueError) as exc:
            raise TrustConfigurationError("Ed25519 signature verification failed") from exc


@dataclass(frozen=True)
class TrustRegistry:
    role: str
    keys: dict[str, TrustedEd25519Key]

    @classmethod
    def from_json(cls, document: str | bytes, *, expected_role: str) -> TrustRegistry:
        if expected_role not in {"publisher", "custodian"}:
            raise TrustConfigurationError("unsupported trust registry role")
        try:
            parsed = json.loads(document, object_pairs_hook=_unique_object)
        except (json.JSONDecodeError, UnicodeDecodeError, TypeError) as exc:
            raise TrustConfigurationError("trust registry is not valid strict JSON") from exc
        if (
            not isinstance(parsed, dict)
            or set(parsed) != {"schema_version", "role", "keys"}
            or parsed["schema_version"] != 1
            or isinstance(parsed["schema_version"], bool)
            or parsed["role"] != expected_role
            or not isinstance(parsed["keys"], list)
            or not parsed["keys"]
        ):
            raise TrustConfigurationError("trust registry schema or role is invalid")

        keys: dict[str, TrustedEd25519Key] = {}
        material_seen: set[bytes] = set()
        for entry in parsed["keys"]:
            if (
                not isinstance(entry, dict)
                or set(entry) != {"kid", "alg", "public_key", "status"}
                or entry["alg"] != "Ed25519"
                or not isinstance(entry["status"], str)
                or not isinstance(entry["kid"], str)
                or not _ID.fullmatch(entry["kid"])
                or entry["status"] not in {"active", "revoked"}
            ):
                raise TrustConfigurationError("trust registry key entry is invalid")
            kid = entry["kid"]
            if kid in keys:
                raise TrustConfigurationError("duplicate key ID in trust registry")
            raw_key = _decode_b64url(entry["public_key"], expected_length=32)
            if raw_key in material_seen:
                raise TrustConfigurationError("duplicate public key material")
            material_seen.add(raw_key)
            keys[kid] = TrustedEd25519Key(kid, raw_key, entry["status"])
        return cls(expected_role, keys)

    @classmethod
    def from_file(cls, path: str | Path, *, expected_role: str) -> TrustRegistry:
        try:
            document = Path(path).read_bytes()
        except (OSError, TypeError) as exc:
            raise TrustConfigurationError(
                f"{expected_role} trust registry cannot be read"
            ) from exc
        return cls.from_json(document, expected_role=expected_role)

    def _key(self, kid: Any) -> TrustedEd25519Key:
        if not isinstance(kid, str) or kid not in self.keys:
            raise TrustConfigurationError(f"unknown {self.role} signing key")
        key = self.keys[kid]
        if key.status != "active":
            raise TrustConfigurationError(f"{self.role} signing key is revoked")
        return key


class Ed25519TransitionProofVerifier:
    """Verify both role-separated signatures and the bounded transition claims."""

    def __init__(
        self,
        *,
        publisher_registry: TrustRegistry,
        custodian_registry: TrustRegistry,
        clock: Callable[[], int],
        max_age_seconds: int = 60,
    ) -> None:
        if (
            not isinstance(publisher_registry, TrustRegistry)
            or publisher_registry.role != "publisher"
            or not isinstance(custodian_registry, TrustRegistry)
            or custodian_registry.role != "custodian"
        ):
            raise TrustConfigurationError("separate publisher and custodian registries required")
        if publisher_registry is custodian_registry:
            raise TrustConfigurationError("trust registries must be distinct")
        publisher_material = {
            key.public_key_bytes for key in publisher_registry.keys.values()
        }
        custodian_material = {
            key.public_key_bytes for key in custodian_registry.keys.values()
        }
        if publisher_material.intersection(custodian_material):
            raise TrustConfigurationError("publisher and custodian key material overlaps")
        if not callable(clock) or (
            isinstance(max_age_seconds, bool)
            or not isinstance(max_age_seconds, int)
            or max_age_seconds <= 0
        ):
            raise TrustConfigurationError("proof clock and age bound must be valid")
        self.publisher_registry = publisher_registry
        self.custodian_registry = custodian_registry
        self.clock = clock
        self.max_age_seconds = max_age_seconds

    @staticmethod
    def _verify_envelope(
        envelope: Any,
        *,
        registry: TrustRegistry,
        domain: bytes,
        claims_bytes: bytes,
    ) -> None:
        if not isinstance(envelope, dict) or set(envelope) != _SIGNATURE_FIELDS:
            raise TrustConfigurationError("signature envelope schema is invalid")
        if envelope["alg"] != "Ed25519":
            raise TrustConfigurationError("only Ed25519 signatures are accepted")
        key = registry._key(envelope["kid"])
        signature = _decode_b64url(envelope["signature"], expected_length=64)
        key.verify(signature, domain + claims_bytes)

    def _verify_role(self, proof: Any, *, role: str) -> bool:
        if not isinstance(proof, dict) or set(proof) != _PROOF_FIELDS:
            raise TrustConfigurationError("transition proof envelope schema is invalid")
        if (
            proof["schema_version"] != 1
            or isinstance(proof["schema_version"], bool)
        ):
            raise TrustConfigurationError("transition proof schema version is unsupported")
        claims = proof.get("claims")
        if not isinstance(claims, dict) or set(claims) != _CLAIM_FIELDS:
            raise TrustConfigurationError("transition proof claims schema is invalid")
        claims_bytes = _canonical(claims)
        if role == "publisher":
            self._verify_envelope(
                proof["publisher_signature"], registry=self.publisher_registry,
                domain=_PUBLISHER_DOMAIN, claims_bytes=claims_bytes,
            )
        elif role == "custodian":
            self._verify_envelope(
                proof["custodian_signature"], registry=self.custodian_registry,
                domain=_CUSTODIAN_DOMAIN, claims_bytes=claims_bytes,
            )
        else:
            raise TrustConfigurationError("unknown proof signer role")
        return True

    def verify_publisher(self, proof: Any) -> bool:
        """Callback-compatible publisher signature verifier for the transaction adapter."""
        return self._verify_role(proof, role="publisher")

    def verify_custodian(self, proof: Any) -> bool:
        """Callback-compatible custodian signature verifier for the transaction adapter."""
        return self._verify_role(proof, role="custodian")

    def verify(
        self, proof: Any, *, expected_claims: dict[str, Any] | None = None
    ) -> bool:
        if not isinstance(proof, dict) or set(proof) != _PROOF_FIELDS:
            raise TrustConfigurationError("transition proof envelope schema is invalid")
        if (
            proof["schema_version"] != 1
            or isinstance(proof["schema_version"], bool)
            or not isinstance(proof["claims"], dict)
            or set(proof["claims"]) != _CLAIM_FIELDS
        ):
            raise TrustConfigurationError("transition proof claims schema is invalid")
        claims = proof["claims"]
        if (
            not isinstance(claims["action"], str)
            or claims["action"] not in {"commit", "fence", "abandon"}
        ):
            raise TrustConfigurationError("transition action is invalid")
        for field in ("store_id", "intent_id", "nonce"):
            if not isinstance(claims[field], str) or not _ID.fullmatch(claims[field]):
                raise TrustConfigurationError(f"invalid {field} claim")
        for field in (
            "expected_generation", "transition_version", "fencing_token", "issued_at"
        ):
            if (
                isinstance(claims[field], bool)
                or not isinstance(claims[field], int)
                or claims[field] < 0
            ):
                raise TrustConfigurationError(f"invalid integer claim: {field}")
        if claims["expected_generation"] < 1 or claims["transition_version"] < 1:
            raise TrustConfigurationError("generation and transition version must be positive")
        for field in ("anchor_sha256", "proposed_anchor_sha256"):
            if not isinstance(claims[field], str) or not _SHA256.fullmatch(claims[field]):
                raise TrustConfigurationError(f"invalid digest claim: {field}")
        if expected_claims is not None:
            if not isinstance(expected_claims, dict) or any(
                claims.get(key) != value for key, value in expected_claims.items()
            ):
                raise TrustConfigurationError("transition proof scope does not match intent")
        try:
            now = self.clock()
        except Exception as exc:
            raise TrustConfigurationError("trusted proof clock unavailable") from exc
        if (
            isinstance(now, bool)
            or not isinstance(now, int)
            or claims["issued_at"] > now
            or now - claims["issued_at"] > self.max_age_seconds
        ):
            raise TrustConfigurationError("transition proof is outside freshness window")

        claims_bytes = _canonical(claims)
        self._verify_envelope(
            proof["publisher_signature"], registry=self.publisher_registry,
            domain=_PUBLISHER_DOMAIN, claims_bytes=claims_bytes,
        )
        self._verify_envelope(
            proof["custodian_signature"], registry=self.custodian_registry,
            domain=_CUSTODIAN_DOMAIN, claims_bytes=claims_bytes,
        )
        return True


def load_transition_trust_registries(
    *, publisher_path: str | Path, custodian_path: str | Path
) -> tuple[TrustRegistry, TrustRegistry]:
    """Load the two role-separated public trust registries from broker config."""
    publisher = TrustRegistry.from_file(publisher_path, expected_role="publisher")
    custodian = TrustRegistry.from_file(custodian_path, expected_role="custodian")
    if {
        key.public_key_bytes for key in publisher.keys.values()
    }.intersection({
        key.public_key_bytes for key in custodian.keys.values()
    }):
        raise TrustConfigurationError("publisher and custodian key material overlaps")
    return publisher, custodian


__all__ = [
    "Ed25519TransitionProofVerifier",
    "TrustConfigurationError",
    "TrustRegistry",
    "TrustedEd25519Key",
    "load_transition_trust_registries",
]
