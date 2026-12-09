"""Adversarial tests for the publication-intent broker boundary."""
from __future__ import annotations

from io import BytesIO
import hashlib
import socket
import ssl
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from stage2_sdk_ai.publication_intent_broker import (
    BrokerRequestError,
    PublicationIntentBrokerClient,
    _read_exact_body,
    create_broker_server,
    dispatch_broker_request,
    make_anchor_advancement_validator,
)
from stage2_sdk_ai.publication_intent_security import CertificateScopeRegistry
from stage2_sdk_ai.publication_intent_transactions import IntentConflict, IntentUnavailable


def _scopes(fingerprint="c" * 64):
    pairs = frozenset({("sandbox", "store-1"), ("sandbox", "s1")})
    return CertificateScopeRegistry({fingerprint: pairs})


_AUTHZ = {"scope_registry": _scopes(), "client_cert_sha256": "c" * 64}


class FakeAdapter:
    def __init__(self):
        self.calls = []

    def read_intent_authority(self, **kwargs):
        return "sandbox"

    def open_intent(self, **kwargs):
        self.calls.append(("open_intent", kwargs))
        return {"status": "OPEN", "intent_id": kwargs["intent_id"]}

    def commit_intent(self, **kwargs):
        self.calls.append(("commit_intent", kwargs))
        return {"status": "COMMITTED", "intent_id": kwargs["intent_id"]}

    def fence_intent(self, **kwargs):
        self.calls.append(("fence_intent", kwargs))
        return {"status": "FENCED", "intent_id": kwargs["intent_id"]}

    def abandon_intent(self, **kwargs):
        self.calls.append(("abandon_intent", kwargs))
        return {"status": "ABANDONED", "intent_id": kwargs["intent_id"]}


def _issue_certificate(common_name, issuer, issuer_key, *, is_ca=False, san=None):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    builder = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer.subject if issuer else subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=2))
        .add_extension(
            x509.BasicConstraints(ca=is_ca, path_length=1 if is_ca else None),
            critical=True,
        )
        .add_extension(
            x509.KeyUsage(
                digital_signature=True, content_commitment=False, key_encipherment=True,
                data_encipherment=False, key_agreement=False, key_cert_sign=is_ca,
                crl_sign=is_ca, encipher_only=None, decipher_only=None,
            ),
            critical=True,
        )
    )
    if san:
        builder = builder.add_extension(
            x509.SubjectAlternativeName([x509.DNSName(san)]), critical=False
        )
    # Include the standard key identifiers required by modern OpenSSL
    # verification (notably Python 3.13's stricter TLS certificate checks).
    # The CA is self-issued; leaf certificates identify their issuing CA.
    signing_key = issuer_key if issuer_key else key
    builder = builder.add_extension(
        x509.SubjectKeyIdentifier.from_public_key(key.public_key()),
        critical=False,
    ).add_extension(
        x509.AuthorityKeyIdentifier.from_issuer_public_key(signing_key.public_key()),
        critical=False,
    )
    cert = builder.sign(signing_key, hashes.SHA256())
    return cert, key


def _write_identity(tmp_path, stem, cert, key):
    cert_path = tmp_path / f"{stem}.pem"
    key_path = tmp_path / f"{stem}.key"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )
    return cert_path, key_path


def _pki(tmp_path):
    ca, ca_key = _issue_certificate("test-ca", None, None, is_ca=True)
    server, server_key = _issue_certificate(
        "localhost", ca, ca_key, san="localhost"
    )
    client, client_key = _issue_certificate("publisher-client", ca, ca_key)
    other, other_key = _issue_certificate("other-client", ca, ca_key)
    ca_path = tmp_path / "ca.pem"
    ca_path.write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    server_cert, server_key_path = _write_identity(tmp_path, "server", server, server_key)
    client_cert, client_key_path = _write_identity(tmp_path, "client", client, client_key)
    other_cert, other_key_path = _write_identity(tmp_path, "other", other, other_key)
    return {
        "ca": ca_path,
        "server_cert": server_cert,
        "server_key": server_key_path,
        "client_cert": client_cert,
        "client_key": client_key_path,
        "other_cert": other_cert,
        "other_key": other_key_path,
        "client_pin": hashlib.sha256(client.public_bytes(serialization.Encoding.DER)).hexdigest(),
    }


def test_broker_dispatch_exposes_only_fixed_lifecycle_operations():
    adapter = FakeAdapter()
    payload = {
        "store_id": "store-1",
        "intent_id": "intent-1",
        "expected_generation": 4,
        "expected_anchor_json": '{"generation":4}',
        "proposed_anchor": {"generation": 5},
        "authority": "sandbox",
        "candidate_checkpoint": {"sequence": 5},
    }
    result = dispatch_broker_request(
        adapter, "/v1/intents/open", payload, open_intent_validator=lambda _: True, **_AUTHZ
    )
    assert result == {"status": "OPEN", "intent_id": "intent-1"}
    assert adapter.calls == [(
        "open_intent",
        {
            "store_id": "store-1",
            "intent_id": "intent-1",
            "expected_generation": 4,
            "expected_anchor_json": '{"generation":4}',
            "proposed_anchor": {"generation": 5},
            "authority": "sandbox",
        },
    )]

    with pytest.raises(BrokerRequestError):
        dispatch_broker_request(
            adapter, "/v1/transact",
            {"TransactItems": [{"Put": {"TableName": "attacker-table"}}]},
            **_AUTHZ,
        )


def test_broker_open_validation_uses_live_anchor_before_reservation():
    class StaleAnchorAdapter(FakeAdapter):
        anchor_table = "anchor"

        @staticmethod
        def _anchor_key(store_id):
            return {"store_id": {"S": store_id}}

        def _read(self, table, key):
            assert table == "anchor"
            return {
                "generation": {"N": "3"},
                "anchor_json": {"S": '{"generation":3}'},
            }

    adapter = StaleAnchorAdapter()
    payload = {
        "store_id": "store-1",
        "intent_id": "intent-1",
        "expected_generation": 4,
        "expected_anchor_json": '{"generation":4}',
        "proposed_anchor": {"generation": 5},
        "authority": "sandbox",
        "candidate_checkpoint": {"sequence": 5},
    }
    validator = make_anchor_advancement_validator(
        adapter,
        s3_client=object(),
        bucket="broker-trust-bucket",
        checkpoint_key="candidate.json",
        trusted_floor_key="trusted-floor.json",
        store_id="store-1",
        now=lambda: 1000.0,
        max_future_skew_seconds=30.0,
        audit_history_verifier=lambda **kwargs: {
            "valid": True, "policy_accepted": True,
            "external_anchor_verified": True, "anchor_advancement_verified": True,
            "trusted_floor_verified": True,
            "candidate_version_pinned": True, "authority": "sandbox",
            "store_id": "store-1", "unanchored_suffix": 0,
        },
    )
    with pytest.raises(BrokerRequestError):
        dispatch_broker_request(
            adapter, "/v1/intents/open", payload, open_intent_validator=validator, **_AUTHZ
        )
    assert adapter.calls == []


def test_broker_dispatches_only_the_three_proof_gated_transitions():
    adapter = FakeAdapter()
    proof = {"claims": {"action": "commit"}}
    cases = [
        (
            "/v1/intents/commit",
            {"store_id": "store-1", "intent_id": "intent-1",
             "expected_generation": 4, "proof": proof},
            "COMMITTED",
        ),
        (
            "/v1/intents/fence",
            {"store_id": "store-1", "intent_id": "intent-1", "proof": proof},
            "FENCED",
        ),
        (
            "/v1/intents/abandon",
            {"store_id": "store-1", "intent_id": "intent-1", "proof": proof},
            "ABANDONED",
        ),
    ]
    for path, payload, status in cases:
        assert dispatch_broker_request(adapter, path, payload, **_AUTHZ)["status"] == status
    assert [call[0] for call in adapter.calls] == [
        "commit_intent", "fence_intent", "abandon_intent"
    ]


def test_publisher_store_has_no_local_transaction_adapter_fallback():
    from pathlib import Path

    source = (
        Path(__file__).parents[1] / "stage2_sdk_ai" / "dynamodb_monotonic_anchor.py"
    ).read_text(encoding="utf-8")
    assert "IntentTransactionAdapter" not in source
    assert "separately authenticated publication-intent broker is required" in source


def test_broker_rejects_extra_fields_and_invalid_generation():
    adapter = FakeAdapter()
    payload = {
        "store_id": "store-1",
        "intent_id": "intent-1",
        "expected_generation": 4,
        "expected_anchor_json": '{"generation":4}',
        "proposed_anchor": {"generation": 5},
        "authority": "sandbox",
        "candidate_checkpoint": {"sequence": 5},
        "table_name": "attacker-controlled",
    }
    with pytest.raises(BrokerRequestError):
        dispatch_broker_request(adapter, "/v1/intents/open", payload, **_AUTHZ)
    payload.pop("table_name")
    payload["expected_generation"] = True
    with pytest.raises(BrokerRequestError):
        dispatch_broker_request(
            adapter, "/v1/intents/open", payload, open_intent_validator=lambda _: True, **_AUTHZ
        )
    assert adapter.calls == []


def test_broker_client_requires_https_origin(tmp_path):
    pki = _pki(tmp_path)
    with pytest.raises(BrokerRequestError):
        PublicationIntentBrokerClient(
            "http://localhost:9443",
            ca_file=str(pki["ca"]),
            client_cert_file=str(pki["client_cert"]),
            client_key_file=str(pki["client_key"]),
        )


def test_mtls_broker_accepts_pinned_client_and_rejects_other_valid_client(tmp_path):
    pki = _pki(tmp_path)
    adapter = FakeAdapter()
    server = create_broker_server(
        adapter,
        host="127.0.0.1",
        port=0,
        server_cert_file=str(pki["server_cert"]),
        server_key_file=str(pki["server_key"]),
        client_ca_file=str(pki["ca"]),
        scope_registry=_scopes(pki["client_pin"]),
        open_intent_validator=lambda _: True,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    _, port = server.server_address
    try:
        client = PublicationIntentBrokerClient(
            f"https://localhost:{port}",
            ca_file=str(pki["ca"]),
            client_cert_file=str(pki["client_cert"]),
            client_key_file=str(pki["client_key"]),
        )
        result = client.open_intent(
            store_id="store-1",
            intent_id="intent-1",
            expected_generation=4,
            expected_anchor_json='{"generation":4}',
            proposed_anchor={"generation": 5},
            authority="sandbox",
            candidate_checkpoint={"sequence": 5},
        )
        assert result["status"] == "OPEN"

        other = PublicationIntentBrokerClient(
            f"https://localhost:{port}",
            ca_file=str(pki["ca"]),
            client_cert_file=str(pki["other_cert"]),
            client_key_file=str(pki["other_key"]),
        )
        with pytest.raises(IntentUnavailable):
            other.open_intent(
                store_id="store-1",
                intent_id="intent-2",
                expected_generation=4,
                expected_anchor_json='{"generation":4}',
                proposed_anchor={"generation": 5},
                authority="sandbox",
                candidate_checkpoint={"sequence": 5},
            )
        assert len(adapter.calls) == 1
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.mark.parametrize("framing_headers", [
    b"Transfer-Encoding: chunked\r\n",
    b"Transfer-Encoding: chunked\r\nContent-Length: 2\r\n",
    b"Content-Length: 2\r\nContent-Length: 2\r\n",
    b"Content-Length: 2\r\nContent-Length: 3\r\n",
])
def test_mtls_broker_rejects_ambiguous_http_framing(tmp_path, framing_headers):
    pki = _pki(tmp_path)
    adapter = FakeAdapter()
    server = create_broker_server(
        adapter, host="127.0.0.1", port=0,
        server_cert_file=str(pki["server_cert"]),
        server_key_file=str(pki["server_key"]),
        client_ca_file=str(pki["ca"]),
        scope_registry=_scopes(pki["client_pin"]),
        open_intent_validator=lambda _: True,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    _, port = server.server_address
    context = ssl.create_default_context(ssl.Purpose.SERVER_AUTH, cafile=str(pki["ca"]))
    context.load_cert_chain(
        certfile=str(pki["client_cert"]), keyfile=str(pki["client_key"])
    )
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=2) as raw:
            with context.wrap_socket(raw, server_hostname="localhost") as connection:
                request = (
                    b"POST /v1/intents/commit HTTP/1.1\r\n"
                    b"Host: localhost\r\n"
                    b"Content-Type: application/json\r\n"
                    + framing_headers
                    + b"Connection: close\r\n\r\n"
                )
                connection.sendall(request)
                response_line = connection.makefile("rb").readline()
        assert response_line.startswith(b"HTTP/1.0 400")
        assert adapter.calls == []
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_broker_rejects_truncated_body_before_dispatch():
    with pytest.raises(BrokerRequestError, match="ended before Content-Length"):
        _read_exact_body(BytesIO(b"{}"), 4)


def test_broker_server_requires_client_cert_and_tls_12(tmp_path):
    pki = _pki(tmp_path)
    server = create_broker_server(
        FakeAdapter(),
        host="127.0.0.1",
        port=0,
        server_cert_file=str(pki["server_cert"]),
        server_key_file=str(pki["server_key"]),
        client_ca_file=str(pki["ca"]),
        scope_registry=_scopes(pki["client_pin"]),
        open_intent_validator=lambda _: True,
    )
    try:
        assert not isinstance(server.socket, ssl.SSLSocket)
        assert server.ssl_context.verify_mode == ssl.CERT_REQUIRED
        assert server.ssl_context.minimum_version == ssl.TLSVersion.TLSv1_2
    finally:
        server.server_close()


def test_broker_conflict_is_not_translated_to_success():
    class ConflictAdapter(FakeAdapter):
        def open_intent(self, **kwargs):
            raise IntentConflict("conditional race")

    with pytest.raises(IntentConflict):
        dispatch_broker_request(
            ConflictAdapter(),
            "/v1/intents/open",
            {
                "store_id": "store-1",
                "intent_id": "intent-1",
                "expected_generation": 4,
                "expected_anchor_json": '{"generation":4}',
                "proposed_anchor": {"generation": 5},
                "authority": "sandbox",
                "candidate_checkpoint": {"sequence": 5},
            },
            open_intent_validator=lambda _: True,
            **_AUTHZ,
        )


def test_silent_tls_handshake_does_not_block_valid_client(tmp_path):
    pki = _pki(tmp_path)
    adapter = FakeAdapter()
    server = create_broker_server(
        adapter,
        host="127.0.0.1",
        port=0,
        server_cert_file=str(pki["server_cert"]),
        server_key_file=str(pki["server_key"]),
        client_ca_file=str(pki["ca"]),
        scope_registry=_scopes(pki["client_pin"]),
        open_intent_validator=lambda _: True,
        connection_timeout_seconds=0.4,
        max_connections=4,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    _, port = server.server_address
    silent = socket.create_connection(("127.0.0.1", port), timeout=2)
    silent.settimeout(2)
    try:
        # This peer sends no TLS ClientHello. Its handshake must consume only
        # its own worker, not the accept loop or another request's worker.
        time.sleep(0.05)
        client = PublicationIntentBrokerClient(
            f"https://localhost:{port}",
            ca_file=str(pki["ca"]),
            client_cert_file=str(pki["client_cert"]),
            client_key_file=str(pki["client_key"]),
            timeout_seconds=2,
        )
        started = time.monotonic()
        result = client.commit_intent(
            store_id="store-1", intent_id="intent-1", expected_generation=4,
            proof={"claims": {"action": "commit"}},
        )
        assert result["status"] == "COMMITTED"
        assert time.monotonic() - started < 1.5

        # The handshake deadline starts at accept; the silent peer is closed.
        assert silent.recv(1) == b""
        assert len(adapter.calls) == 1
    finally:
        silent.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_broker_rejects_connections_above_configured_cap(tmp_path):
    pki = _pki(tmp_path)
    server = create_broker_server(
        FakeAdapter(), host="127.0.0.1", port=0,
        server_cert_file=str(pki["server_cert"]),
        server_key_file=str(pki["server_key"]),
        client_ca_file=str(pki["ca"]),
        scope_registry=_scopes(pki["client_pin"]),
        open_intent_validator=lambda _: True,
        connection_timeout_seconds=1.0,
        max_connections=1,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    _, port = server.server_address
    first = socket.create_connection(("127.0.0.1", port), timeout=2)
    second = socket.create_connection(("127.0.0.1", port), timeout=2)
    second.settimeout(2)
    try:
        # One silent connection occupies the sole slot; the next accepted
        # connection is closed without creating another worker.
        assert second.recv(1) == b""
        assert server.connection_slots._value == 0
    finally:
        first.close()
        second.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
