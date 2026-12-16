"""Broker-owned Ed25519 verification and strict public-key trust registries.

Private signing keys are deliberately not supported by this module. Registry
documents contain public keys only and are loaded from broker-controlled paths.
"""
from __future__ import annotations

import base64
import binascii
import json
import math
import os
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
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
    "action", "authority", "store_id", "intent_id", "expected_generation",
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


def _is_schema_v1(value: Any) -> bool:
    """Accept only the JSON integer 1, never bool, float, or string aliases."""
    return type(value) is int and value == 1


def _is_schema_v2(value: Any) -> bool:
    """Accept only the JSON integer 2 for the authority-bound proof envelope."""
    return type(value) is int and value == 2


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


def _check_claim_types(claims: dict[str, Any]) -> None:
    if (
        not isinstance(claims["action"], str)
        or claims["action"] not in {"commit", "fence", "abandon"}
    ):
        raise TrustConfigurationError("transition action is invalid")
    for field in ("authority", "store_id", "intent_id", "nonce"):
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
    keys: Mapping[str, TrustedEd25519Key]

    def __post_init__(self) -> None:
        # Freeze even direct constructor inputs; a frozen dataclass alone does
        # not make a caller-supplied dict immutable.
        object.__setattr__(self, "keys", MappingProxyType(dict(self.keys)))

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
            or not _is_schema_v1(parsed["schema_version"])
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
        return cls(expected_role, MappingProxyType(keys))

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
            not _is_schema_v2(proof["schema_version"])
        ):
            raise TrustConfigurationError("transition proof schema version is unsupported")
        claims = proof.get("claims")
        if not isinstance(claims, dict) or set(claims) != _CLAIM_FIELDS:
            raise TrustConfigurationError("transition proof claims schema is invalid")
        _check_claim_types(claims)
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
            not _is_schema_v2(proof["schema_version"])
            or not isinstance(proof["claims"], dict)
            or set(proof["claims"]) != _CLAIM_FIELDS
        ):
            raise TrustConfigurationError("transition proof claims schema is invalid")
        claims = proof["claims"]
        _check_claim_types(claims)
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


@dataclass(frozen=True)
class CertificateScopeRegistry:
    """Client certificate SHA-256 fingerprint to explicit (authority, store_id) pairs."""

    scopes: dict[str, frozenset[tuple[str, str]]]

    @property
    def fingerprints(self) -> frozenset[str]:
        return frozenset(self.scopes)

    @classmethod
    def from_json(cls, document: str | bytes) -> CertificateScopeRegistry:
        try:
            parsed = json.loads(document, object_pairs_hook=_unique_object)
        except (json.JSONDecodeError, UnicodeDecodeError, TypeError) as exc:
            raise TrustConfigurationError("scope registry is not valid strict JSON") from exc
        if (
            not isinstance(parsed, dict)
            or set(parsed) != {"schema_version", "certificates"}
            or not _is_schema_v1(parsed["schema_version"])
            or not isinstance(parsed["certificates"], list)
            or not parsed["certificates"]
        ):
            raise TrustConfigurationError("scope registry schema is invalid")
        result: dict[str, frozenset[tuple[str, str]]] = {}
        for entry in parsed["certificates"]:
            if (
                not isinstance(entry, dict)
                or set(entry) != {"sha256", "scopes"}
                or not isinstance(entry["sha256"], str)
                or not isinstance(entry["scopes"], list)
                or not entry["scopes"]
            ):
                raise TrustConfigurationError("scope registry certificate entry is invalid")
            fingerprint = entry["sha256"].replace(":", "").lower()
            if not _SHA256.fullmatch(fingerprint) or fingerprint in result:
                raise TrustConfigurationError("invalid or duplicate certificate fingerprint")
            pairs: set[tuple[str, str]] = set()
            for scope in entry["scopes"]:
                if (
                    not isinstance(scope, dict)
                    or set(scope) != {"authority", "store_id"}
                    or not all(
                        isinstance(value, str) and _ID.fullmatch(value)
                        for value in scope.values()
                    )
                ):
                    raise TrustConfigurationError("certificate scope is invalid")
                pair = (scope["authority"], scope["store_id"])
                if pair in pairs:
                    raise TrustConfigurationError("duplicate certificate scope")
                pairs.add(pair)
            result[fingerprint] = frozenset(pairs)
        return cls(result)

    @classmethod
    def from_file(cls, path: str | Path) -> CertificateScopeRegistry:
        try:
            document = Path(path).read_bytes()
        except (OSError, TypeError) as exc:
            raise TrustConfigurationError("scope registry cannot be read") from exc
        return cls.from_json(document)

    def authorize(self, *, cert_sha256: str, authority: str, store_id: str) -> bool:
        if (authority, store_id) not in self.scopes.get(cert_sha256, frozenset()):
            raise PermissionError("certificate is not authorized for this scope")
        return True


_STRING_SETTINGS = frozenset({
    "host", "server_cert_file", "server_key_file", "client_ca_file",
    "publisher_registry_file", "custodian_registry_file", "scope_registry_file",
    "aws_region", "anchor_table", "intent_table", "checkpoint_bucket",
    "checkpoint_key", "trusted_floor_key", "store_id",
    "audit_verifier_role_arn", "audit_verifier_external_id",
})
_PRODUCTION_SETTINGS = _STRING_SETTINGS | {
    "port", "max_future_skew_seconds", "audit_max_age_seconds",
    "audit_max_unanchored_suffix",
}


def _decode_mountinfo_field(value: str) -> str:
    """Decode the octal escapes used for paths in Linux mountinfo."""
    return re.sub(
        r"\\([0-7]{3})",
        lambda match: chr(int(match.group(1), 8)),
        value,
    )


def _is_read_only_mount(
    path: str | Path, *, mountinfo_path: str | Path = "/proc/self/mountinfo"
) -> bool:
    """Fail closed unless the most-specific Linux mount containing path is ro.

    This checks the current mount namespace's per-mount options. It is a
    startup guard, not proof of host isolation or protection from a privileged
    process that can change mount state.
    """
    try:
        target = Path(path).resolve(strict=True)
        mountinfo = Path(mountinfo_path).read_text(encoding="utf-8")
        matches: list[tuple[int, bool]] = []
        for line in mountinfo.splitlines():
            before_separator, separator, _after_separator = line.partition(" - ")
            fields = before_separator.split()
            if not separator or len(fields) < 6:
                continue
            mountpoint = Path(_decode_mountinfo_field(fields[4])).resolve()
            mountpoint_text = str(mountpoint)
            target_text = str(target)
            try:
                if os.path.commonpath((mountpoint_text, target_text)) != mountpoint_text:
                    continue
            except ValueError:
                continue
            matches.append((len(mountpoint_text), "ro" in fields[5].split(",")))
        if not matches:
            return False
        most_specific_length = max(length for length, _read_only in matches)
        # Stacked/over-mounted entries at the same path are ambiguous here.
        # Fail closed if any equally-specific entry is writable.
        return all(
            read_only
            for length, read_only in matches
            if length == most_specific_length
        )
    except (OSError, RuntimeError, ValueError):
        return False


def create_production_broker_server_from_config(*, config: dict[str, Any]) -> Any:
    """The single production composition path; returns a bound, not yet serving, server.

    Takes settings only: verifiers, AWS clients, adapter and validator are all
    constructed here. Any missing or malformed setting fails before binding.
    """
    if not isinstance(config, dict) or set(config) != _PRODUCTION_SETTINGS:
        raise TrustConfigurationError("production broker settings are missing or unknown")
    for name in _STRING_SETTINGS:
        value = config[name]
        if not isinstance(value, str) or not value or value != value.strip():
            raise TrustConfigurationError(f"invalid production setting: {name}")
    port = config["port"]
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise TrustConfigurationError("invalid production setting: port")
    skew = config["max_future_skew_seconds"]
    if (
        isinstance(skew, bool) or not isinstance(skew, (int, float))
        or not math.isfinite(skew) or not 0 <= skew <= 60
    ):
        raise TrustConfigurationError("invalid production setting: max_future_skew_seconds")
    audit_max_age = config["audit_max_age_seconds"]
    if (
        isinstance(audit_max_age, bool)
        or not isinstance(audit_max_age, (int, float))
        or not math.isfinite(audit_max_age)
        or audit_max_age <= 0
    ):
        raise TrustConfigurationError("invalid production setting: audit_max_age_seconds")
    audit_max_suffix = config["audit_max_unanchored_suffix"]
    if (
        isinstance(audit_max_suffix, bool)
        or not isinstance(audit_max_suffix, int)
        or audit_max_suffix < 0
    ):
        raise TrustConfigurationError(
            "invalid production setting: audit_max_unanchored_suffix"
        )
    role_arn = config["audit_verifier_role_arn"]
    if not role_arn.startswith("arn:") or ":role/" not in role_arn:
        raise TrustConfigurationError("invalid audit verifier role ARN")
    external_id = config["audit_verifier_external_id"]
    if not 2 <= len(external_id) <= 1224:
        raise TrustConfigurationError("invalid audit verifier external ID")
    audit_dir = os.environ.get("SANDBOX_APPROVALS_DIR", "").strip()
    audit_path = Path(audit_dir) / "audit.jsonl" if audit_dir else Path()
    lock_path = Path(audit_dir) / ".audit.lock" if audit_dir else Path()
    if (
        not audit_dir or not Path(audit_dir).is_absolute()
        or not Path(audit_dir).is_dir()
        or not audit_path.is_file() or audit_path.is_symlink()
        or not lock_path.is_file() or lock_path.is_symlink()
        or not _is_read_only_mount(audit_dir)
        or not _is_read_only_mount(audit_path)
        or not _is_read_only_mount(lock_path)
    ):
        raise TrustConfigurationError(
            "a read-only mounted SANDBOX_APPROVALS_DIR with audit.jsonl is required"
        )

    publisher, custodian = load_transition_trust_registries(
        publisher_path=config["publisher_registry_file"],
        custodian_path=config["custodian_registry_file"],
    )
    scope_registry = CertificateScopeRegistry.from_file(config["scope_registry_file"])
    verifier = Ed25519TransitionProofVerifier(
        publisher_registry=publisher,
        custodian_registry=custodian,
        clock=lambda: int(time.time()),
    )

    # Imported here because the broker module imports this one.
    from .publication_intent_broker import (
        create_broker_server,
        make_anchor_advancement_validator,
    )
    from .publication_intent_transactions import IntentTransactionAdapter

    try:
        import boto3

        dynamodb = boto3.client("dynamodb", region_name=config["aws_region"])
        s3 = boto3.client("s3", region_name=config["aws_region"])
    except Exception as exc:
        raise TrustConfigurationError("broker AWS clients cannot be created") from exc
    adapter = IntentTransactionAdapter(
        dynamodb,
        anchor_table=config["anchor_table"],
        intent_table=config["intent_table"],
        proof_verifier=verifier.verify_publisher,
        custodian_verifier=verifier.verify_custodian,
    )

    # Assume a separately governed, read-only identity for audit-history
    # verification. The broker's transaction-writer credentials are never
    # passed to the audit verifier.
    try:
        sts = boto3.client("sts", region_name=config["aws_region"])
    except Exception as exc:
        raise TrustConfigurationError("audit verifier role assumption is unavailable") from exc

    try:
        preflight = sts.assume_role(
            RoleArn=config["audit_verifier_role_arn"],
            RoleSessionName="f03-n3-audit-verifier-preflight",
            ExternalId=config["audit_verifier_external_id"],
        )
        preflight_credentials = preflight["Credentials"]
        if not all(
            isinstance(preflight_credentials.get(name), str)
            and preflight_credentials[name]
            for name in ("AccessKeyId", "SecretAccessKey", "SessionToken")
        ):
            raise ValueError("assumed verifier credentials are incomplete")
    except Exception as exc:
        raise TrustConfigurationError(
            "audit verifier role cannot be assumed before broker startup"
        ) from exc

    def verify_audit_history(
        *, proposed_anchor: dict[str, Any], reserve_unanchored_events: int
    ) -> dict[str, Any]:
        try:
            assumed = sts.assume_role(
                RoleArn=config["audit_verifier_role_arn"],
                RoleSessionName="f03-n3-audit-verifier",
                ExternalId=config["audit_verifier_external_id"],
            )
            credentials = assumed["Credentials"]
            credential_args = {
                "aws_access_key_id": credentials["AccessKeyId"],
                "aws_secret_access_key": credentials["SecretAccessKey"],
                "aws_session_token": credentials["SessionToken"],
            }
            verifier_s3 = boto3.client(
                "s3", region_name=config["aws_region"], **credential_args
            )
            verifier_dynamodb = boto3.client(
                "dynamodb", region_name=config["aws_region"], **credential_args
            )
            from .audit_checkpoint_store import verify_sandbox_audit_log_from_s3
            from .dynamodb_monotonic_anchor import DynamoDBAnchorStore

            read_only_anchor = DynamoDBAnchorStore(
                verifier_dynamodb, table_name=config["anchor_table"]
            )
            return verify_sandbox_audit_log_from_s3(
                s3_client=verifier_s3,
                bucket=config["checkpoint_bucket"],
                checkpoint_key=config["checkpoint_key"],
                trusted_floor_key=config["trusted_floor_key"],
                store_id=config["store_id"],
                max_age_seconds=audit_max_age,
                max_future_skew_seconds=skew,
                max_unanchored_suffix=audit_max_suffix,
                reserve_unanchored_events=reserve_unanchored_events,
                anchor_store=read_only_anchor,
                proposed_anchor=proposed_anchor,
            )
        except Exception as exc:
            raise TrustConfigurationError(
                "independent audit-history verification failed"
            ) from exc

    validator = make_anchor_advancement_validator(
        adapter,
        s3_client=s3,
        bucket=config["checkpoint_bucket"],
        checkpoint_key=config["checkpoint_key"],
        trusted_floor_key=config["trusted_floor_key"],
        store_id=config["store_id"],
        max_future_skew_seconds=skew,
        audit_history_verifier=verify_audit_history,
    )
    try:
        return create_broker_server(
            adapter,
            host=config["host"],
            port=port,
            server_cert_file=config["server_cert_file"],
            server_key_file=config["server_key_file"],
            client_ca_file=config["client_ca_file"],
            scope_registry=scope_registry,
            open_intent_validator=validator,
        )
    except OSError as exc:
        raise TrustConfigurationError("broker TLS identity or listener is unavailable") from exc


__all__ = [
    "CertificateScopeRegistry",
    "Ed25519TransitionProofVerifier",
    "TrustConfigurationError",
    "TrustRegistry",
    "TrustedEd25519Key",
    "create_production_broker_server_from_config",
    "load_transition_trust_registries",
]
