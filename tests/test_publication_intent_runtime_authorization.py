"""P2-3 production composition and P2-4 certificate scope enforcement."""
from __future__ import annotations

import json
import socket
import sys
import threading
import time
import types
import urllib.error
import urllib.request

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from stage2_sdk_ai import publication_intent_broker as broker
from stage2_sdk_ai import publication_intent_security as security
from stage2_sdk_ai.publication_intent_transactions import IntentConflict, IntentUnavailable
from tests.test_broker_trusted_checkpoint import _FakeS3, _scenario
from tests.test_publication_intent_broker import _pki
from tests.test_publication_intent_security_contract import (
    _claims,
    _proof,
    _public_key,
    _registry,
)
from tests.test_publication_intent_transactions import (
    DeterministicDynamo,
    initial_anchor,
    make_adapter,
)

CERT = "c" * 64
ANCHOR_JSON = initial_anchor()["anchor_json"]["S"]


def _scopes(authority="sandbox", store_id="s1"):
    return security.CertificateScopeRegistry({CERT: frozenset({(authority, store_id)})})


def _opened():
    adapter, client = make_adapter()
    client.items[("anchor", (("store_id", "s1"),))] = initial_anchor()
    adapter.open_intent(
        store_id="s1", intent_id="i1", expected_generation=4,
        expected_anchor_json=ANCHOR_JSON, proposed_anchor={"generation": 5},
        authority="sandbox",
    )
    return adapter, client


def _transition(action):
    payload = {"store_id": "s1", "intent_id": "i1", "proof": {}}
    if action == "commit":
        payload["expected_generation"] = 4
    return payload


@pytest.mark.parametrize("action", ["commit", "fence", "abandon"])
@pytest.mark.parametrize("case", ["other_authority", "other_store", "unknown_cert", "legacy"])
def test_denied_transitions_never_mutate(action, case):
    adapter, client = _opened()
    registry, cert = _scopes(), CERT
    if case == "other_authority":
        registry = _scopes(authority="other")
    elif case == "other_store":
        registry = _scopes(store_id="s2")
    elif case == "unknown_cert":
        cert = "d" * 64
    else:
        del client.items[("intents", (("intent_id", "i1"), ("store_id", "s1")))]["authority"]
    before = len(client.transactions)
    with pytest.raises(PermissionError):
        broker.dispatch_broker_request(
            adapter, f"/v1/intents/{action}", _transition(action),
            scope_registry=registry, client_cert_sha256=cert,
        )
    assert len(client.transactions) == before


def test_denied_open_runs_no_validator_or_mutation():
    adapter, client = make_adapter()
    calls = []
    payload = {
        "store_id": "s1", "intent_id": "i1", "expected_generation": 4,
        "expected_anchor_json": ANCHOR_JSON, "proposed_anchor": {"generation": 5},
        "authority": "sandbox", "candidate_checkpoint": {},
    }
    with pytest.raises(PermissionError):
        broker.dispatch_broker_request(
            adapter, "/v1/intents/open", payload,
            scope_registry=_scopes(authority="other"), client_cert_sha256=CERT,
            open_intent_validator=lambda data: calls.append(data) or True,
        )
    assert calls == [] and client.transactions == []


def test_reopening_under_another_authority_conflicts():
    adapter, _ = _opened()
    with pytest.raises(IntentConflict):
        adapter.open_intent(
            store_id="s1", intent_id="i1", expected_generation=4,
            expected_anchor_json=ANCHOR_JSON, proposed_anchor={"generation": 5},
            authority="other",
        )


@pytest.mark.parametrize("field", ["fencing_token", "transition_version"])
def test_role_verifiers_reject_boolean_integer_claims(field):
    publisher_key, custodian_key = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    verifier = security.Ed25519TransitionProofVerifier(
        publisher_registry=security.TrustRegistry.from_json(
            _registry("publisher", "publisher-1", _public_key(publisher_key)),
            expected_role="publisher",
        ),
        custodian_registry=security.TrustRegistry.from_json(
            _registry("custodian", "custodian-1", _public_key(custodian_key)),
            expected_role="custodian",
        ),
        clock=lambda: 1_790_000_010,
    )
    proof = _proof({**_claims(), field: True}, publisher_key, custodian_key)
    for verify in (verifier.verify_publisher, verifier.verify_custodian):
        with pytest.raises(security.TrustConfigurationError):
            verify(proof)


def _production_config(
    tmp_path, monkeypatch, *, keys=None, clients=None, store_id="s1"
):
    pki = _pki(tmp_path)
    publisher_key, custodian_key = keys or (
        Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    )
    documents = {
        "publisher": _registry("publisher", "publisher-1", _public_key(publisher_key)),
        "custodian": _registry("custodian", "custodian-1", _public_key(custodian_key)),
        "scope": json.dumps({"schema_version": 1, "certificates": [{
            "sha256": pki["client_pin"],
            "scopes": [{"authority": "sandbox", "store_id": store_id}],
        }]}),
    }
    for name, document in documents.items():
        (tmp_path / f"{name}.json").write_text(document)
    audit_dir = tmp_path / "sandbox-approvals"
    audit_dir.mkdir()
    (audit_dir / "audit.jsonl").write_text("", encoding="utf-8")
    (audit_dir / ".audit.lock").write_text("", encoding="utf-8")
    (audit_dir / "audit.jsonl").chmod(0o600)
    (audit_dir / ".audit.lock").chmod(0o600)
    monkeypatch.setenv("SANDBOX_APPROVALS_DIR", str(audit_dir))
    # Other composition tests isolate AWS/TLS behavior from mount parsing;
    # dedicated tests exercise the actual mountinfo enforcement.
    monkeypatch.setattr(security, "_is_read_only_mount", lambda _path: True)

    class FakeSTS:
        def __init__(self):
            self.calls = []

        def assume_role(self, **kwargs):
            self.calls.append(kwargs)
            return {"Credentials": {
                "AccessKeyId": "ASIA_TEST",
                "SecretAccessKey": "test-secret",
                "SessionToken": "test-session",
            }}

    clients = clients or {"dynamodb": object(), "s3": object()}
    clients.setdefault("sts", FakeSTS())
    client_calls = []

    def make_client(service, region_name=None, **kwargs):
        client_calls.append({
            "service": service, "region_name": region_name, "kwargs": kwargs,
        })
        return clients[service]

    fake = types.SimpleNamespace(
        client=make_client, client_calls=client_calls, clients=clients
    )
    monkeypatch.setitem(sys.modules, "boto3", fake)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    return {
        "host": "127.0.0.1", "port": port,
        "server_cert_file": str(pki["server_cert"]),
        "server_key_file": str(pki["server_key"]),
        "client_ca_file": str(pki["ca"]),
        "publisher_registry_file": str(tmp_path / "publisher.json"),
        "custodian_registry_file": str(tmp_path / "custodian.json"),
        "scope_registry_file": str(tmp_path / "scope.json"),
        "aws_region": "test-region", "anchor_table": "anchor", "intent_table": "intents",
        "checkpoint_bucket": "bucket", "checkpoint_key": "candidate.json",
        "trusted_floor_key": "trusted-floor.json", "store_id": store_id,
        "max_future_skew_seconds": 0,
        "audit_verifier_role_arn": "arn:aws:iam::123456789012:role/AuditVerifier",
        "audit_verifier_external_id": "independent-audit-verifier-test",
        "audit_max_age_seconds": 3600,
        "audit_max_unanchored_suffix": 0,
    }


def test_production_factory_builds_server_from_settings(tmp_path, monkeypatch):
    config = _production_config(tmp_path, monkeypatch)
    server = security.create_production_broker_server_from_config(config=config)
    try:
        assert server.server_address[1] == config["port"]
    finally:
        server.server_close()


def test_production_factory_fails_before_bind(tmp_path, monkeypatch):
    config = _production_config(tmp_path, monkeypatch)
    bound = []
    monkeypatch.setattr(
        broker.ThreadingHTTPServer, "server_bind", lambda self: bound.append(self)
    )
    broken = [{k: v for k, v in config.items() if k != name} for name in config]
    broken += [{**config, name: ""} for name in config]
    broken.append({**config, "unknown": "x"})
    for name in (
        "server_cert_file", "server_key_file", "client_ca_file",
        "publisher_registry_file", "custodian_registry_file", "scope_registry_file",
    ):
        broken.append({**config, name: str(tmp_path / "absent")})
    for candidate in broken:
        with pytest.raises((ValueError, RuntimeError)):
            security.create_production_broker_server_from_config(config=candidate)
    assert bound == []


def test_production_factory_rejects_writable_audit_mount_before_bind(tmp_path, monkeypatch):
    config = _production_config(tmp_path, monkeypatch)
    monkeypatch.setattr(security, "_is_read_only_mount", lambda _path: False)
    with pytest.raises(security.TrustConfigurationError, match="read-only mounted"):
        security.create_production_broker_server_from_config(config=config)


def test_production_factory_rejects_symlinked_audit_file(tmp_path, monkeypatch):
    config = _production_config(tmp_path, monkeypatch)
    audit_file = tmp_path / "sandbox-approvals" / "audit.jsonl"
    external_file = tmp_path / "external-audit.jsonl"
    external_file.write_text("", encoding="utf-8")
    audit_file.unlink()
    audit_file.symlink_to(external_file)
    with pytest.raises(security.TrustConfigurationError, match="read-only mounted"):
        security.create_production_broker_server_from_config(config=config)


def test_production_factory_checks_mount_for_each_audit_file(tmp_path, monkeypatch):
    config = _production_config(tmp_path, monkeypatch)
    monkeypatch.setattr(
        security,
        "_is_read_only_mount",
        lambda path: not str(path).endswith("audit.jsonl"),
    )
    with pytest.raises(security.TrustConfigurationError, match="read-only mounted"):
        security.create_production_broker_server_from_config(config=config)


def test_production_factory_fails_before_bind_when_verifier_role_is_unavailable(
    tmp_path, monkeypatch
):
    config = _production_config(tmp_path, monkeypatch)
    fake = sys.modules["boto3"]

    def deny_assume_role(**kwargs):
        raise PermissionError("not authorized")

    fake.clients["sts"].assume_role = deny_assume_role
    bound = []
    monkeypatch.setattr(
        broker.ThreadingHTTPServer, "server_bind", lambda self: bound.append(self)
    )
    with pytest.raises(security.TrustConfigurationError, match="cannot be assumed"):
        security.create_production_broker_server_from_config(config=config)
    assert bound == []



def test_production_server_enforces_signed_lifecycle_transitions_over_mtls(
    tmp_path, monkeypatch
):
    """mTLS request -> scope check -> S3 validator -> adapter -> native verifiers."""
    _current, floor, candidate, payload = _scenario()
    store_id = payload["store_id"]
    dynamo = DeterministicDynamo()
    anchor_key = ("anchor", (("store_id", store_id),))
    dynamo.items[anchor_key] = {
        "store_id": {"S": store_id},
        "generation": {"N": "1"},
        "anchor_json": {"S": payload["expected_anchor_json"]},
    }
    keys = (Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate())
    fake_s3 = _FakeS3(floor, candidate)
    clients = {"dynamodb": dynamo, "s3": fake_s3}
    config = _production_config(
        tmp_path, monkeypatch, keys=keys, store_id=store_id, clients=clients,
    )
    audit_calls = []

    def verify_audit(**kwargs):
        audit_calls.append(kwargs)
        return {
            "valid": True,
            "policy_accepted": True,
            "external_anchor_verified": True,
            "anchor_advancement_verified": True,
            "trusted_floor_verified": True,
            "candidate_version_pinned": True,
            "authority": "sandbox",
            "store_id": store_id,
            "unanchored_suffix": 0,
        }

    from stage2_sdk_ai import audit_checkpoint_store
    monkeypatch.setattr(
        audit_checkpoint_store, "verify_sandbox_audit_log_from_s3", verify_audit
    )
    server = security.create_production_broker_server_from_config(config=config)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client = broker.PublicationIntentBrokerClient(
            f"https://localhost:{config['port']}",
            ca_file=config["client_ca_file"],
            client_cert_file=str(tmp_path / "client.pem"),
            client_key_file=str(tmp_path / "client.key"),
        )
        reservation = client.open_intent(**payload)
        assert len(audit_calls) == 1
        audit_call = audit_calls[0]
        assert audit_call["reserve_unanchored_events"] == 1
        assert audit_call["proposed_anchor"] == payload["proposed_anchor"]
        assert audit_call["store_id"] == store_id
        assert audit_call["max_age_seconds"] == 3600
        assert audit_call["max_unanchored_suffix"] == 0
        assert audit_call["anchor_store"].client is dynamo
        assert clients["sts"].calls == [
            {
                "RoleArn": config["audit_verifier_role_arn"],
                "RoleSessionName": "f03-n3-audit-verifier-preflight",
                "ExternalId": config["audit_verifier_external_id"],
            },
            {
                "RoleArn": config["audit_verifier_role_arn"],
                "RoleSessionName": "f03-n3-audit-verifier",
                "ExternalId": config["audit_verifier_external_id"],
            },
        ]
        verifier_client_calls = [
            call for call in sys.modules["boto3"].client_calls
            if call["kwargs"].get("aws_access_key_id") == "ASIA_TEST"
        ]
        assert {call["service"] for call in verifier_client_calls} == {
            "s3", "dynamodb"
        }
        assert all(
            call["kwargs"].get("aws_session_token") == "test-session"
            for call in verifier_client_calls
        )
        # The HTTP boundary rejects duplicate keys before dispatching any
        # lifecycle operation, even when the request has valid mTLS identity.
        duplicate_body = (
            b'{"store_id":"s1","store_id":"s1","intent_id":"intent-test",'
            b'"proof":{}}'
        )
        duplicate_request = urllib.request.Request(
            client.base_url + "/v1/intents/fence",
            data=duplicate_body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as duplicate_error:
            client._opener.open(duplicate_request, timeout=2)
        assert duplicate_error.value.code == 400
        assert len(dynamo.transactions) == 1

        # Fence: invalid custodian signature is denied over mTLS with no
        # transaction; the correctly signed proof completes the transition.
        fence_claims = {
            "action": "fence", "authority": "sandbox", "store_id": store_id,
            "intent_id": payload["intent_id"], "expected_generation": 1,
            "transition_version": reservation["transition_version"],
            "fencing_token": reservation["fencing_token"],
            "anchor_sha256": reservation["anchor_sha256"],
            "proposed_anchor_sha256": reservation["proposed_anchor_sha256"],
            "issued_at": int(time.time()), "nonce": "end-to-end-fence-1",
        }
        fence_request = {
            "store_id": store_id, "intent_id": payload["intent_id"],
        }
        forged_fence = _proof(
            fence_claims, keys[0], Ed25519PrivateKey.generate()
        )
        with pytest.raises(IntentUnavailable):
            client.fence_intent(**fence_request, proof=forged_fence)
        assert len(dynamo.transactions) == 1
        assert dynamo.items[("intents", (("intent_id", payload["intent_id"]),
                                          ("store_id", store_id)))]["status"] == {"S": "OPEN"}

        signed_fence = _proof(fence_claims, *keys)
        fence_result = client.fence_intent(
            **fence_request, proof=signed_fence
        )
        assert fence_result["status"] == "FENCED"
        assert len(dynamo.transactions) == 2

        # Abandon: a distinct proof is required after the fence. Invalid
        # signature is denied without mutation; the valid witness succeeds.
        abandon_claims = {
            **fence_claims,
            "action": "abandon",
            "transition_version": 2,
            "fencing_token": 2,
            "issued_at": int(time.time()),
            "nonce": "end-to-end-abandon-1",
        }
        forged_abandon = _proof(
            abandon_claims, keys[0], Ed25519PrivateKey.generate()
        )
        with pytest.raises(IntentUnavailable):
            client.abandon_intent(
                **fence_request, proof=forged_abandon
            )
        assert len(dynamo.transactions) == 2
        intent_key = ("intents", (("intent_id", payload["intent_id"]),
                                  ("store_id", store_id)))
        assert dynamo.items[intent_key]["status"] == {"S": "FENCED"}

        signed_abandon = _proof(abandon_claims, *keys)
        abandon_result = client.abandon_intent(
            **fence_request, proof=signed_abandon
        )
        assert abandon_result["status"] == "ABANDONED"
        assert len(dynamo.transactions) == 3
        assert dynamo.items[intent_key]["status"] == {"S": "ABANDONED"}

        # A fresh reservation remains possible after abandonment. Exercise
        # commit independently so all three production lifecycle transitions
        # are covered without reusing the fenced/abandoned intent.
        commit_payload = {**payload, "intent_id": "intent-test-commit"}
        commit_reservation = client.open_intent(**commit_payload)
        assert commit_reservation["status"] == "OPEN"
        assert len(dynamo.transactions) == 4
        claims = {
            "action": "commit", "authority": "sandbox", "store_id": store_id,
            "intent_id": commit_payload["intent_id"], "expected_generation": 1,
            "transition_version": commit_reservation["transition_version"],
            "fencing_token": commit_reservation["fencing_token"],
            "anchor_sha256": commit_reservation["anchor_sha256"],
            "proposed_anchor_sha256": commit_reservation["proposed_anchor_sha256"],
            "issued_at": int(time.time()), "nonce": "end-to-end-commit-1",
        }
        commit = {
            "store_id": store_id, "intent_id": commit_payload["intent_id"],
            "expected_generation": 1,
        }
        forged = _proof(claims, keys[0], Ed25519PrivateKey.generate())
        with pytest.raises(IntentUnavailable):
            client.commit_intent(**commit, proof=forged)
        assert dynamo.items[anchor_key]["generation"] == {"N": "1"}
        assert len(dynamo.transactions) == 4

        signed_proof = _proof(claims, *keys)
        result = client.commit_intent(**commit, proof=signed_proof)
        assert result["status"] == "COMMITTED"
        assert dynamo.items[anchor_key]["generation"] == {"N": "2"}
        transaction_count = len(dynamo.transactions)
        assert transaction_count == 5

        replay = client.commit_intent(**commit, proof=signed_proof)
        assert replay == result
        assert len(dynamo.transactions) == transaction_count
        assert dynamo.items[anchor_key]["generation"] == {"N": "2"}

        with pytest.raises(IntentConflict):
            client.commit_intent(
                **{**commit, "expected_generation": 2}, proof=signed_proof
            )
        assert len(dynamo.transactions) == transaction_count
        assert dynamo.items[anchor_key]["generation"] == {"N": "2"}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
