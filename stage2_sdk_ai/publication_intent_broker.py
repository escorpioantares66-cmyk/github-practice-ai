"""Mutual-TLS publication-intent broker.

This service is the only component intended to hold DynamoDB write authority.
It exposes typed lifecycle operations; it never accepts arbitrary DynamoDB
requests, table names, expressions, or transaction item lists.

Run this service in a separately governed workload with its own short-lived
AWS role. The publisher receives only a broker client certificate and the
read-only DynamoDB policy. Network, host, IAM trust, and secret-store isolation
must be enforced by deployment configuration and independently qualified.
"""
from __future__ import annotations

import hashlib
import json
import re
import ssl
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

from .external_monotonic_anchor import validate_advancement
from .publication_intent_transactions import IntentConflict, IntentUnavailable

_MAX_BODY_BYTES = 1_048_576
_SOCKET_TIMEOUT_SECONDS = 10.0
_MAX_CONNECTIONS = 32
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_ROUTES = {
    "/v1/intents/open": "open_intent",
    "/v1/intents/commit": "commit_intent",
    "/v1/intents/fence": "fence_intent",
    "/v1/intents/abandon": "abandon_intent",
}


class BrokerRequestError(ValueError):
    """The request is outside the broker's fixed lifecycle protocol."""


def _require_id(value: Any, name: str) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise BrokerRequestError(f"invalid {name}")
    return value


def _validate_payload(path: str, payload: Any) -> dict[str, Any]:
    if path not in _ROUTES or not isinstance(payload, dict):
        raise BrokerRequestError("unsupported broker operation")
    if path.endswith("/open"):
        required = {
            "store_id", "intent_id", "expected_generation",
            "expected_anchor_json", "proposed_anchor", "authority",
            "candidate_checkpoint",
        }
        if set(payload) != required:
            raise BrokerRequestError("open request schema mismatch")
        _require_id(payload["store_id"], "store_id")
        _require_id(payload["intent_id"], "intent_id")
        generation = payload["expected_generation"]
        if isinstance(generation, bool) or not isinstance(generation, int) or generation < 1:
            raise BrokerRequestError("invalid expected_generation")
        if not isinstance(payload["expected_anchor_json"], str):
            raise BrokerRequestError("invalid expected_anchor_json")
        if not isinstance(payload["proposed_anchor"], dict):
            raise BrokerRequestError("invalid proposed_anchor")
        _require_id(payload["authority"], "authority")
        if not isinstance(payload["candidate_checkpoint"], dict):
            raise BrokerRequestError("invalid candidate_checkpoint")
        if payload["proposed_anchor"].get("generation") != generation + 1:
            raise BrokerRequestError("proposed generation must be exactly next")
    elif path.endswith("/commit"):
        required = {"store_id", "intent_id", "expected_generation", "proof"}
        if set(payload) != required:
            raise BrokerRequestError("commit request schema mismatch")
        _require_id(payload["store_id"], "store_id")
        _require_id(payload["intent_id"], "intent_id")
        generation = payload["expected_generation"]
        if isinstance(generation, bool) or not isinstance(generation, int) or generation < 1:
            raise BrokerRequestError("invalid expected_generation")
        if not isinstance(payload["proof"], dict):
            raise BrokerRequestError("invalid proof")
    else:
        required = {"store_id", "intent_id", "proof"}
        if set(payload) != required:
            raise BrokerRequestError("transition request schema mismatch")
        _require_id(payload["store_id"], "store_id")
        _require_id(payload["intent_id"], "intent_id")
        if not isinstance(payload["proof"], dict):
            raise BrokerRequestError("invalid proof")
    return payload


def make_anchor_advancement_validator(adapter: Any) -> Callable[[dict[str, Any]], bool]:
    """Create broker-side validation against the strongly consistent live anchor.

    The broker workload must also have read-only access to the trusted audit
    history required by validate_advancement. The publisher's local validation
    result is never accepted as a substitute.
    """

    def validate(payload: dict[str, Any]) -> bool:
        store_id = payload["store_id"]
        item = adapter._read(adapter.anchor_table, adapter._anchor_key(store_id))
        if not item:
            return False
        expected_generation = str(payload["expected_generation"])
        expected_json = payload["expected_anchor_json"]
        stored_json = item.get("anchor_json", {}).get("S")
        if (
            item.get("generation", {}).get("N") != expected_generation
            or stored_json != expected_json
        ):
            return False
        current = json.loads(stored_json)
        checked = validate_advancement(
            current,
            payload["proposed_anchor"],
            authority=payload["authority"],
            store_id=store_id,
            candidate_checkpoint=payload["candidate_checkpoint"],
        )
        return json.dumps(
            checked, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ) == json.dumps(
            payload["proposed_anchor"], sort_keys=True, separators=(",", ":"),
            ensure_ascii=False, allow_nan=False,
        )

    return validate


def dispatch_broker_request(
    adapter: Any,
    path: str,
    payload: Any,
    *,
    open_intent_validator: Callable[[dict[str, Any]], bool] | None = None,
) -> dict[str, Any]:
    """Dispatch a schema-checked lifecycle operation; never accepts raw writes.

    Opening a reservation requires an independently configured broker-side
    validator. Publisher-side validation is not trusted as authorization.
    """
    data = _validate_payload(path, payload)
    if path.endswith("/open"):
        if not callable(open_intent_validator):
            raise BrokerRequestError("independent open-intent validator is required")
        try:
            if open_intent_validator(data) is not True:
                raise BrokerRequestError("open-intent authorization rejected")
        except BrokerRequestError:
            raise
        except Exception as exc:
            raise IntentUnavailable("open-intent validation unavailable") from exc
        data = {
            key: data[key]
            for key in (
                "store_id", "intent_id", "expected_generation",
                "expected_anchor_json", "proposed_anchor",
            )
        }
    method = getattr(adapter, _ROUTES[path], None)
    if not callable(method):
        raise IntentUnavailable("broker lifecycle operation is unavailable")
    return method(**data)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


class PublicationIntentBrokerClient:
    """Publisher-side client authenticated with a dedicated mTLS certificate."""

    def __init__(
        self,
        base_url: str,
        *,
        ca_file: str,
        client_cert_file: str,
        client_key_file: str,
        timeout_seconds: float = 5.0,
    ):
        parsed = urllib.parse.urlsplit(base_url)
        if (
            parsed.scheme != "https" or not parsed.hostname or parsed.username
            or parsed.password or parsed.query or parsed.fragment or parsed.path not in {"", "/"}
        ):
            raise BrokerRequestError("broker URL must be an HTTPS origin without credentials")
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or timeout_seconds <= 0
        ):
            raise BrokerRequestError("invalid broker timeout")
        context = ssl.create_default_context(ssl.Purpose.SERVER_AUTH, cafile=ca_file)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(client_cert_file, client_key_file)
        self.base_url = f"https://{parsed.netloc}"
        self.timeout_seconds = float(timeout_seconds)
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=context), _NoRedirect()
        )

    def _call(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        _validate_payload(path, payload)
        body = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        request = urllib.request.Request(
            self.base_url + path,
            data=body,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        try:
            with self._opener.open(request, timeout=self.timeout_seconds) as response:
                raw = response.read(_MAX_BODY_BYTES + 1)
                if len(raw) > _MAX_BODY_BYTES:
                    raise IntentUnavailable("broker response exceeds the configured size limit")
                result = json.loads(raw)
        except urllib.error.HTTPError as exc:
            if exc.code == 409:
                raise IntentConflict("broker rejected a conflicting lifecycle transition") from exc
            raise IntentUnavailable("broker rejected or could not process the request") from exc
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            raise IntentUnavailable(
                "publication-intent broker unavailable or outcome uncertain"
            ) from exc
        if not isinstance(result, dict):
            raise IntentUnavailable("broker response schema invalid")
        return result

    def open_intent(self, **payload: Any) -> dict[str, Any]:
        return self._call("/v1/intents/open", payload)

    def commit_intent(self, **payload: Any) -> dict[str, Any]:
        return self._call("/v1/intents/commit", payload)

    def fence_intent(self, **payload: Any) -> dict[str, Any]:
        return self._call("/v1/intents/fence", payload)

    def abandon_intent(self, **payload: Any) -> dict[str, Any]:
        return self._call("/v1/intents/abandon", payload)


def create_server_ssl_context(
    *, server_cert_file: str, server_key_file: str, client_ca_file: str
) -> ssl.SSLContext:
    """Build a server context that requires a CA-validated client certificate."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(server_cert_file, server_key_file)
    context.load_verify_locations(cafile=client_ca_file)
    context.verify_mode = ssl.CERT_REQUIRED
    context.options |= getattr(ssl, "OP_NO_COMPRESSION", 0)
    return context


def create_broker_server(
    adapter: Any,
    *,
    host: str,
    port: int,
    server_cert_file: str,
    server_key_file: str,
    client_ca_file: str,
    allowed_client_cert_sha256: set[str],
    open_intent_validator: Callable[[dict[str, Any]], bool],
    connection_timeout_seconds: float = _SOCKET_TIMEOUT_SECONDS,
    max_connections: int = _MAX_CONNECTIONS,
) -> ThreadingHTTPServer:
    """Create an mTLS-only server with a pinned client-certificate allow-list."""
    if not callable(open_intent_validator):
        raise BrokerRequestError("independent open-intent validator is required")
    if (isinstance(connection_timeout_seconds, bool)
            or not isinstance(connection_timeout_seconds, (int, float))
            or connection_timeout_seconds <= 0):
        raise BrokerRequestError("connection timeout must be positive")
    if (
        isinstance(max_connections, bool)
        or not isinstance(max_connections, int)
        or max_connections < 1
    ):
        raise BrokerRequestError("maximum connections must be a positive integer")
    fingerprints = {
        value.replace(":", "").lower() for value in allowed_client_cert_sha256
    }
    if not fingerprints or any(not re.fullmatch(r"[0-9a-f]{64}", item) for item in fingerprints):
        raise BrokerRequestError("at least one valid SHA-256 client certificate pin is required")
    ssl_context = create_server_ssl_context(
        server_cert_file=server_cert_file,
        server_key_file=server_key_file,
        client_ca_file=client_ca_file,
    )

    class BoundedThreadingHTTPServer(ThreadingHTTPServer):
        daemon_threads = True
        block_on_close = False

        def __init__(self, server_address, handler_class):
            self.ssl_context = ssl_context
            self.connection_timeout_seconds = float(connection_timeout_seconds)
            self.connection_slots = threading.BoundedSemaphore(max_connections)
            super().__init__(server_address, handler_class)

        def process_request(self, request, client_address):
            if not self.connection_slots.acquire(blocking=False):
                self.shutdown_request(request)
                return
            try:
                super().process_request(request, client_address)
            except Exception:
                self.connection_slots.release()
                raise

        def process_request_thread(self, request, client_address):
            wrapped = None
            try:
                request.settimeout(self.connection_timeout_seconds)
                wrapped = self.ssl_context.wrap_socket(
                    request, server_side=True, do_handshake_on_connect=False
                )
                wrapped.settimeout(self.connection_timeout_seconds)
                wrapped.do_handshake()
                super().process_request_thread(wrapped, client_address)
            except (ssl.SSLError, OSError, TimeoutError):
                if wrapped is not None:
                    wrapped.close()
                else:
                    request.close()
            finally:
                self.connection_slots.release()

    class Handler(BaseHTTPRequestHandler):
        server_version = "PublicationIntentBroker"
        sys_version = ""

        def setup(self) -> None:
            super().setup()
            self.connection.settimeout(connection_timeout_seconds)

        def log_message(self, fmt: str, *args: Any) -> None:
            # Never log request bodies, proofs, or certificate material.
            return

        def _respond(self, status: int, value: dict[str, Any]) -> None:
            body = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:  # noqa: N802
            peer = self.connection.getpeercert(binary_form=True)
            if not peer or hashlib.sha256(peer).hexdigest() not in fingerprints:
                self._respond(403, {"error": "client certificate not authorized"})
                return
            if self.path not in _ROUTES:
                self._respond(404, {"error": "unsupported broker operation"})
                return
            if self.headers.get_content_type() != "application/json":
                self._respond(415, {"error": "application/json required"})
                return
            raw_length = self.headers.get("Content-Length", "")
            if not raw_length.isdigit() or int(raw_length) < 1 or int(raw_length) > _MAX_BODY_BYTES:
                self._respond(413, {"error": "request body size invalid"})
                return
            try:
                payload = json.loads(self.rfile.read(int(raw_length)))
                result = dispatch_broker_request(
                    adapter, self.path, payload,
                    open_intent_validator=open_intent_validator,
                )
            except BrokerRequestError:
                self._respond(400, {"error": "invalid lifecycle request"})
                return
            except IntentConflict:
                self._respond(409, {"error": "lifecycle conflict"})
                return
            except IntentUnavailable:
                self._respond(503, {"error": "lifecycle authority unavailable"})
                return
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._respond(400, {"error": "invalid JSON"})
                return
            except Exception:
                self._respond(500, {"error": "internal broker error"})
                return
            self._respond(200, result)

        def do_GET(self) -> None:  # noqa: N802
            self._respond(405, {"error": "method not allowed"})

        def do_PUT(self) -> None:  # noqa: N802
            self._respond(405, {"error": "method not allowed"})

        def do_DELETE(self) -> None:  # noqa: N802
            self._respond(405, {"error": "method not allowed"})

    return BoundedThreadingHTTPServer((host, port), Handler)
