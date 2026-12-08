"""P2-3 production composition and P2-4 certificate scope enforcement."""
from __future__ import annotations

import json
import socket
import sys
import types

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from stage2_sdk_ai import publication_intent_broker as broker
from stage2_sdk_ai import publication_intent_security as security
from stage2_sdk_ai.publication_intent_transactions import IntentConflict
from tests.test_publication_intent_broker import _pki
from tests.test_publication_intent_security_contract import (
    _claims,
    _proof,
    _public_key,
    _registry,
)
from tests.test_publication_intent_transactions import initial_anchor, make_adapter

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


def _production_config(tmp_path, monkeypatch):
    pki = _pki(tmp_path)
    publisher_key, custodian_key = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    documents = {
        "publisher": _registry("publisher", "publisher-1", _public_key(publisher_key)),
        "custodian": _registry("custodian", "custodian-1", _public_key(custodian_key)),
        "scope": json.dumps({"schema_version": 1, "certificates": [{
            "sha256": pki["client_pin"],
            "scopes": [{"authority": "sandbox", "store_id": "s1"}],
        }]}),
    }
    for name, document in documents.items():
        (tmp_path / f"{name}.json").write_text(document)
    fake = types.SimpleNamespace(client=lambda service, region_name: object())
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
        "trusted_floor_key": "floor.json", "store_id": "s1",
        "max_future_skew_seconds": 0,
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
