"""Fail-closed acceptance tests for the F-03 N3 runtime security contract.

These tests intentionally precede the implementation. Their initial red state
is expected until publication_intent_security.py and production composition are
implemented on this remediation branch.
"""
from __future__ import annotations

import base64
import hashlib
import importlib
import json

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

DOMAIN_PUBLISHER = b"F03-N3-PUBLISHER-TRANSITION-PROOF-V1\n"
DOMAIN_CUSTODIAN = b"F03-N3-CUSTODIAN-TRANSITION-WITNESS-V1\n"


def _security_module():
    return importlib.import_module("stage2_sdk_ai.publication_intent_security")


def _canonical(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def _b64url(raw):
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _public_key(private_key):
    return _b64url(
        private_key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    )


def _registry(role, kid, public_key, status="active"):
    return json.dumps({
        "schema_version": 1,
        "role": role,
        "keys": [{
            "kid": kid,
            "alg": "Ed25519",
            "public_key": public_key,
            "status": status,
        }],
    })


def _claims():
    return {
        "action": "commit",
        "authority": "sandbox",
        "store_id": "store-1",
        "intent_id": "intent-1",
        "expected_generation": 4,
        "transition_version": 1,
        "fencing_token": 1,
        "anchor_sha256": "a" * 64,
        "proposed_anchor_sha256": "b" * 64,
        "issued_at": 1_790_000_000,
        "nonce": "nonce-unique-1",
    }


def _proof(claims, publisher_key, custodian_key):
    return {
        "schema_version": 2,
        "claims": claims,
        "publisher_signature": {
            "alg": "Ed25519",
            "kid": "publisher-1",
            "signature": _b64url(publisher_key.sign(DOMAIN_PUBLISHER + _canonical(claims))),
        },
        "custodian_signature": {
            "alg": "Ed25519",
            "kid": "custodian-1",
            "signature": _b64url(custodian_key.sign(DOMAIN_CUSTODIAN + _canonical(claims))),
        },
    }


def _verifier(publisher_registry, custodian_registry):
    module = _security_module()
    return module.Ed25519TransitionProofVerifier(
        publisher_registry=publisher_registry,
        custodian_registry=custodian_registry,
        clock=lambda: 1_790_000_010,
        max_age_seconds=60,
    )


def test_native_verifier_accepts_two_independent_signatures_over_same_claims():
    module = _security_module()
    publisher_key = Ed25519PrivateKey.generate()
    custodian_key = Ed25519PrivateKey.generate()
    publisher = module.TrustRegistry.from_json(
        _registry("publisher", "publisher-1", _public_key(publisher_key)),
        expected_role="publisher",
    )
    custodian = module.TrustRegistry.from_json(
        _registry("custodian", "custodian-1", _public_key(custodian_key)),
        expected_role="custodian",
    )
    claims = _claims()
    proof = _proof(claims, publisher_key, custodian_key)

    verifier = _verifier(publisher, custodian)
    assert verifier.verify_publisher(proof) is True
    assert verifier.verify_custodian(proof) is True
    assert verifier.verify(
        proof,
        expected_claims={
            "action": "commit",
            "authority": "sandbox",
            "store_id": "store-1",
            "intent_id": "intent-1",
            "expected_generation": 4,
            "transition_version": 1,
            "fencing_token": 1,
            "anchor_sha256": "a" * 64,
            "proposed_anchor_sha256": "b" * 64,
        },
    ) is True


@pytest.mark.parametrize("verifier_method", ["verify_publisher", "verify_custodian"])
@pytest.mark.parametrize("schema_version", [999, True])
def test_role_specific_verifiers_reject_unsupported_schema_version(
    verifier_method, schema_version
):
    module = _security_module()
    publisher_key = Ed25519PrivateKey.generate()
    custodian_key = Ed25519PrivateKey.generate()
    publisher = module.TrustRegistry.from_json(
        _registry("publisher", "publisher-1", _public_key(publisher_key)),
        expected_role="publisher",
    )
    custodian = module.TrustRegistry.from_json(
        _registry("custodian", "custodian-1", _public_key(custodian_key)),
        expected_role="custodian",
    )
    proof = _proof(_claims(), publisher_key, custodian_key)
    proof["schema_version"] = schema_version

    verifier = _verifier(publisher, custodian)
    with pytest.raises(module.TrustConfigurationError, match="schema version"):
        getattr(verifier, verifier_method)(proof)


@pytest.mark.parametrize("mutation", [
    "altered_claims",
    "publisher_signature",
    "custodian_signature",
    "unknown_publisher_kid",
    "unknown_custodian_kid",
    "revoked_publisher",
    "revoked_custodian",
    "wrong_role_registry",
    "shared_key_material",
    "invalid_signature_encoding",
    "extra_envelope_field",
    "extra_claim_field",
])
def test_native_verifier_rejects_invalid_or_cross_role_proofs(mutation):
    module = _security_module()
    publisher_key = Ed25519PrivateKey.generate()
    custodian_key = Ed25519PrivateKey.generate()
    publisher = module.TrustRegistry.from_json(
        _registry("publisher", "publisher-1", _public_key(publisher_key)),
        expected_role="publisher",
    )
    custodian = module.TrustRegistry.from_json(
        _registry("custodian", "custodian-1", _public_key(custodian_key)),
        expected_role="custodian",
    )
    claims = _claims()
    proof = _proof(claims, publisher_key, custodian_key)

    if mutation == "altered_claims":
        proof["claims"]["store_id"] = "other-store"
    elif mutation == "publisher_signature":
        proof["publisher_signature"]["signature"] = _b64url(b"bad")
    elif mutation == "custodian_signature":
        proof["custodian_signature"]["signature"] = _b64url(b"bad")
    elif mutation == "unknown_publisher_kid":
        proof["publisher_signature"]["kid"] = "unknown"
    elif mutation == "unknown_custodian_kid":
        proof["custodian_signature"]["kid"] = "unknown"
    elif mutation == "revoked_publisher":
        publisher = module.TrustRegistry.from_json(
            _registry("publisher", "publisher-1", _public_key(publisher_key), "revoked"),
            expected_role="publisher",
        )
    elif mutation == "revoked_custodian":
        custodian = module.TrustRegistry.from_json(
            _registry("custodian", "custodian-1", _public_key(custodian_key), "revoked"),
            expected_role="custodian",
        )
    elif mutation == "wrong_role_registry":
        with pytest.raises((ValueError, RuntimeError)):
            module.TrustRegistry.from_json(
                _registry("custodian", "publisher-1", _public_key(publisher_key)),
                expected_role="publisher",
            )
        return
    elif mutation == "shared_key_material":
        custodian = module.TrustRegistry.from_json(
            _registry("custodian", "custodian-1", _public_key(publisher_key)),
            expected_role="custodian",
        )
    elif mutation == "invalid_signature_encoding":
        proof["publisher_signature"]["signature"] = "%%%not-base64url%%%"
    elif mutation == "extra_envelope_field":
        proof["unexpected"] = True
    elif mutation == "extra_claim_field":
        proof["claims"]["authority"] = "caller-controlled"

    with pytest.raises((ValueError, RuntimeError)):
        _verifier(publisher, custodian).verify(proof, expected_claims=claims)


@pytest.mark.parametrize("document", [
    '{"schema_version":1,"role":"publisher","keys":[],"keys":[]}',
    '{"schema_version":2,"role":"publisher","keys":[]}',
    '{"schema_version":1,"role":"custodian","keys":[]}',
    '{"schema_version":1,"role":"publisher","keys":[{"kid":"x","alg":"RSA","public_key":"x","status":"active"}]}',
    '{"schema_version":1,"role":"publisher","keys":[{"kid":"x","alg":"Ed25519","public_key":"bad","status":"active"}]}',
    '{"schema_version":1,"role":"publisher","keys":[{"kid":"x","alg":"Ed25519","public_key":"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA","status":"unknown"}]}',
])
def test_trust_registry_rejects_malformed_or_wrong_role_documents(document):
    module = _security_module()
    with pytest.raises((ValueError, RuntimeError)):
        module.TrustRegistry.from_json(document, expected_role="publisher")


def test_trust_registry_rejects_duplicate_key_ids_and_material():
    module = _security_module()
    key = _public_key(Ed25519PrivateKey.generate())
    document = json.dumps({
        "schema_version": 1,
        "role": "publisher",
        "keys": [
            {"kid": "same", "alg": "Ed25519", "public_key": key, "status": "active"},
            {"kid": "same", "alg": "Ed25519", "public_key": key, "status": "active"},
        ],
    })
    with pytest.raises((ValueError, RuntimeError)):
        module.TrustRegistry.from_json(document, expected_role="publisher")


def test_certificate_scope_registry_requires_exact_authority_store_pair():
    module = _security_module()
    fingerprint = hashlib.sha256(b"client certificate DER").hexdigest()
    registry = module.CertificateScopeRegistry.from_json(json.dumps({
        "schema_version": 1,
        "certificates": [{
            "sha256": fingerprint,
            "scopes": [{"authority": "sandbox", "store_id": "store-1"}],
        }],
    }))
    assert registry.authorize(
        cert_sha256=fingerprint, authority="sandbox", store_id="store-1"
    ) is True
    with pytest.raises((ValueError, PermissionError)):
        registry.authorize(
            cert_sha256=fingerprint, authority="sandbox", store_id="store-2"
        )
    with pytest.raises((ValueError, PermissionError)):
        registry.authorize(
            cert_sha256=fingerprint, authority="other", store_id="store-1"
        )


def test_audit_mount_read_only_detection_uses_most_specific_mount(tmp_path):
    module = _security_module()
    audit_dir = tmp_path / "audit dir"
    audit_dir.mkdir()
    mountinfo = tmp_path / "mountinfo"
    parent = str(tmp_path.resolve()).replace(" ", "\\040")
    child = str(audit_dir.resolve()).replace(" ", "\\040")
    audit_file = audit_dir / "audit.jsonl"
    audit_file.write_text("", encoding="utf-8")
    mountinfo.write_text(
        f"36 25 0:32 / {parent} ro,nosuid,nodev - ext4 /dev/root rw" + chr(10)
        + f"37 36 0:33 / {child} rw,nosuid,nodev - ext4 /dev/bind rw" + chr(10),
        encoding="utf-8",
    )
    assert module._is_read_only_mount(tmp_path, mountinfo_path=mountinfo) is True
    assert module._is_read_only_mount(audit_dir, mountinfo_path=mountinfo) is False

    # A read-only directory does not protect a nested file mount that is
    # independently remounted read-write.
    audit_file_mount = str(audit_file.resolve()).replace(" ", "\\040")
    mountinfo.write_text(
        f"36 25 0:32 / {parent} ro,nosuid,nodev - ext4 /dev/root rw" + chr(10)
        + f"37 36 0:33 / {child} ro,nosuid,nodev - ext4 /dev/bind rw" + chr(10)
        + f"38 37 0:34 / {audit_file_mount} rw,nosuid,nodev - ext4 /dev/file rw" + chr(10),
        encoding="utf-8",
    )
    assert module._is_read_only_mount(audit_dir, mountinfo_path=mountinfo) is True
    assert module._is_read_only_mount(audit_file, mountinfo_path=mountinfo) is False

    # Conflicting stacked mounts at the same path are ambiguous; reject them.
    mountinfo.write_text(
        f"39 37 0:35 / {child} ro,nosuid,nodev - ext4 /dev/first rw" + chr(10)
        + f"40 39 0:36 / {child} rw,nosuid,nodev - ext4 /dev/second rw" + chr(10),
        encoding="utf-8",
    )
    assert module._is_read_only_mount(audit_dir, mountinfo_path=mountinfo) is False


def test_audit_mount_read_only_detection_fails_closed_when_mountinfo_unavailable(tmp_path):
    module = _security_module()
    audit_dir = tmp_path / "audit"
    audit_dir.mkdir()
    assert module._is_read_only_mount(
        audit_dir, mountinfo_path=tmp_path / "missing-mountinfo"
    ) is False


def test_protected_table_policies_explicitly_deny_bulk_put_items():
    from pathlib import Path

    root = Path(__file__).parents[1]
    runtime = (
        root / "infra/monotonic-anchor/publication-intent-runtime-policy.yaml"
    ).read_text(encoding="utf-8")
    publisher = (
        root / "infra/monotonic-anchor/publication-intent-publisher-read-policy.yaml"
    ).read_text(encoding="utf-8")
    runtime_deny = runtime.split(
        "Sid: DenyBatchBulkAndPartiQLMutation", 1
    )[1].split("Outputs:", 1)[0]
    publisher_deny = publisher.split(
        "Sid: DenyPublisherProtectedTableWrites", 1
    )[1].split("# The publisher must not", 1)[0]
    assert "Effect: Deny" in runtime_deny
    assert "dynamodb:BulkPutItems" in runtime_deny
    assert "Effect: Deny" in publisher_deny
    assert "dynamodb:BulkPutItems" in publisher_deny


def test_production_factory_rejects_missing_trust_or_scope_configuration_before_bind():
    module = _security_module()
    with pytest.raises((ValueError, RuntimeError)):
        module.create_production_broker_server_from_config(
            config={},
        )

@pytest.mark.parametrize("schema_version", [1.0, True, "1", 2])
def test_trust_registry_and_scope_schema_require_exact_integer_one(schema_version):
    module = _security_module()
    publisher_key = Ed25519PrivateKey.generate()
    publisher_public = _public_key(publisher_key)

    registry = json.loads(_registry("publisher", "publisher-1", publisher_public))
    registry["schema_version"] = schema_version
    with pytest.raises((ValueError, RuntimeError)):
        module.TrustRegistry.from_json(
            json.dumps(registry), expected_role="publisher"
        )

    scope_registry = {
        "schema_version": schema_version,
        "certificates": [{
            "sha256": hashlib.sha256(b"client certificate DER").hexdigest(),
            "scopes": [{"authority": "sandbox", "store_id": "store-1"}],
        }],
    }
    with pytest.raises((ValueError, RuntimeError)):
        module.CertificateScopeRegistry.from_json(json.dumps(scope_registry))


@pytest.mark.parametrize("schema_version", [1, 2.0, True, "2", 3])
def test_transition_proof_schema_requires_exact_integer_two(schema_version):
    module = _security_module()
    publisher_key = Ed25519PrivateKey.generate()
    custodian_key = Ed25519PrivateKey.generate()
    publisher = module.TrustRegistry.from_json(
        _registry("publisher", "publisher-1", _public_key(publisher_key)),
        expected_role="publisher",
    )
    custodian = module.TrustRegistry.from_json(
        _registry("custodian", "custodian-1", _public_key(custodian_key)),
        expected_role="custodian",
    )
    verifier = _verifier(publisher, custodian)
    proof = _proof(_claims(), publisher_key, custodian_key)
    proof["schema_version"] = schema_version
    for verify in (
        verifier.verify,
        verifier.verify_publisher,
        verifier.verify_custodian,
    ):
        with pytest.raises((ValueError, RuntimeError)):
            verify(proof)



def test_trust_registry_key_mapping_is_immutable():
    module = _security_module()
    public_key = _public_key(Ed25519PrivateKey.generate())
    registry = module.TrustRegistry.from_json(
        _registry("publisher", "publisher-1", public_key),
        expected_role="publisher",
    )
    replacement = module.TrustRegistry.from_json(
        _registry(
            "publisher", "replacement",
            _public_key(Ed25519PrivateKey.generate()),
        ),
        expected_role="publisher",
    ).keys["replacement"]
    with pytest.raises(TypeError):
        registry.keys["publisher-1"] = replacement


def test_file_loader_rejects_shared_publisher_and_custodian_key_material(tmp_path):
    module = _security_module()
    shared_public_key = _public_key(Ed25519PrivateKey.generate())
    publisher_path = tmp_path / "publisher.json"
    custodian_path = tmp_path / "custodian.json"
    publisher_path.write_text(
        _registry("publisher", "publisher-1", shared_public_key),
        encoding="utf-8",
    )
    custodian_path.write_text(
        _registry("custodian", "custodian-1", shared_public_key),
        encoding="utf-8",
    )
    with pytest.raises(module.TrustConfigurationError, match="overlaps"):
        module.load_transition_trust_registries(
            publisher_path=publisher_path,
            custodian_path=custodian_path,
        )


@pytest.mark.parametrize(
    ("role", "domain"),
    [
        ("publisher", DOMAIN_CUSTODIAN),
        ("custodian", DOMAIN_PUBLISHER),
    ],
)
def test_role_signature_rejects_the_other_roles_domain_separation(role, domain):
    module = _security_module()
    publisher_key = Ed25519PrivateKey.generate()
    custodian_key = Ed25519PrivateKey.generate()
    publisher = module.TrustRegistry.from_json(
        _registry("publisher", "publisher-1", _public_key(publisher_key)),
        expected_role="publisher",
    )
    custodian = module.TrustRegistry.from_json(
        _registry("custodian", "custodian-1", _public_key(custodian_key)),
        expected_role="custodian",
    )
    claims = _claims()
    proof = _proof(claims, publisher_key, custodian_key)
    if role == "publisher":
        proof["publisher_signature"]["signature"] = _b64url(
            publisher_key.sign(domain + _canonical(claims))
        )
        verify = _verifier(publisher, custodian).verify_publisher
    else:
        proof["custodian_signature"]["signature"] = _b64url(
            custodian_key.sign(domain + _canonical(claims))
        )
        verify = _verifier(publisher, custodian).verify_custodian
    with pytest.raises(module.TrustConfigurationError, match="signature verification failed"):
        verify(proof)


def test_trust_registry_direct_constructor_copies_and_freezes_mapping():
    module = _security_module()
    loaded = module.TrustRegistry.from_json(
        _registry(
            "publisher", "publisher-1",
            _public_key(Ed25519PrivateKey.generate()),
        ),
        expected_role="publisher",
    )
    supplied = dict(loaded.keys)
    registry = module.TrustRegistry("publisher", supplied)
    supplied.clear()
    assert "publisher-1" in registry.keys
    with pytest.raises(TypeError):
        registry.keys["replacement"] = loaded.keys["publisher-1"]


@pytest.mark.parametrize("authority", [True, "", "invalid authority", None])
def test_native_verifier_rejects_malformed_authority_claim(authority):
    module = _security_module()
    publisher_key = Ed25519PrivateKey.generate()
    custodian_key = Ed25519PrivateKey.generate()
    publisher = module.TrustRegistry.from_json(
        _registry("publisher", "publisher-1", _public_key(publisher_key)),
        expected_role="publisher",
    )
    custodian = module.TrustRegistry.from_json(
        _registry("custodian", "custodian-1", _public_key(custodian_key)),
        expected_role="custodian",
    )
    claims = {**_claims(), "authority": authority}
    proof = _proof(claims, publisher_key, custodian_key)
    verifier = _verifier(publisher, custodian)
    with pytest.raises(module.TrustConfigurationError, match="invalid authority claim"):
        verifier.verify_publisher(proof)


def test_authority_claim_is_covered_by_both_role_signatures():
    module = _security_module()
    publisher_key = Ed25519PrivateKey.generate()
    custodian_key = Ed25519PrivateKey.generate()
    publisher = module.TrustRegistry.from_json(
        _registry("publisher", "publisher-1", _public_key(publisher_key)),
        expected_role="publisher",
    )
    custodian = module.TrustRegistry.from_json(
        _registry("custodian", "custodian-1", _public_key(custodian_key)),
        expected_role="custodian",
    )
    proof = _proof(_claims(), publisher_key, custodian_key)
    proof["claims"]["authority"] = "other-authority"
    verifier = _verifier(publisher, custodian)
    for verify in (verifier.verify_publisher, verifier.verify_custodian):
        with pytest.raises(
            module.TrustConfigurationError, match="signature verification failed"
        ):
            verify(proof)
