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
import math
import os
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

from . import audit_checkpoint_integrity as checkpoint_integrity
from .external_monotonic_anchor import (
    validate_advancement_metadata,
    validate_floor_against_anchor,
)
from .publication_intent_security import CertificateScopeRegistry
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


def _request_content_length(headers: Any) -> int:
    """Return one unambiguous bounded Content-Length; reject transfer coding."""
    if headers.get_all("Transfer-Encoding", []):
        raise BrokerRequestError("Transfer-Encoding is not supported")
    lengths = headers.get_all("Content-Length", [])
    if len(lengths) != 1:
        raise BrokerRequestError("exactly one Content-Length header is required")
    raw_length = lengths[0]
    if (
        not isinstance(raw_length, str)
        or not raw_length.isascii()
        or not raw_length.isdecimal()
    ):
        raise BrokerRequestError("Content-Length must be an ASCII decimal integer")
    if len(raw_length) > len(str(_MAX_BODY_BYTES)):
        raise OverflowError("request body exceeds the broker limit")
    length = int(raw_length)
    if length < 1:
        raise BrokerRequestError("Content-Length must be positive")
    if length > _MAX_BODY_BYTES:
        raise OverflowError("request body exceeds the broker limit")
    return length


def _read_exact_body(stream: Any, content_length: int) -> bytes:
    """Read exactly the declared body length or reject the request."""
    try:
        body = stream.read(content_length)
    except (OSError, TimeoutError) as exc:
        raise BrokerRequestError("request body ended before Content-Length") from exc
    if not isinstance(body, bytes) or len(body) != content_length:
        raise BrokerRequestError("request body ended before Content-Length")
    return body


def _reject_duplicate_json_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise BrokerRequestError("request contains duplicate JSON keys")
        result[key] = value
    return result


def _read_trusted_s3_object(
    client: Any, *, bucket: str, key: str, version_id: str | None = None
) -> tuple[bytes, str | None]:
    request = {"Bucket": bucket, "Key": key}
    if version_id is not None:
        request["VersionId"] = version_id
    try:
        response = client.get_object(**request)
        body = response["Body"]
        try:
            raw = body.read(checkpoint_integrity.MAX_CHECKPOINT_BYTES + 1)
        finally:
            close = getattr(body, "close", None)
            if callable(close):
                close()
    except Exception as exc:
        raise IntentUnavailable("independent checkpoint storage is unavailable") from exc
    if not isinstance(raw, bytes) or len(raw) > checkpoint_integrity.MAX_CHECKPOINT_BYTES:
        raise BrokerRequestError("trusted checkpoint object is invalid or oversized")
    return raw, response.get("VersionId")


def make_anchor_advancement_validator(
    adapter: Any,
    *,
    s3_client: Any | None = None,
    bucket: str | None = None,
    checkpoint_key: str | None = None,
    trusted_floor_key: str | None = None,
    store_id: str | None = None,
    now: Callable[[], float] = time.time,
    max_future_skew_seconds: float | None = None,
    audit_history_verifier: Callable[..., dict[str, Any]] | None = None,
) -> Callable[[dict[str, Any]], bool]:
    """Build a broker validator backed by publisher-inaccessible S3 trust state.

    Bucket and object keys are broker-owned settings. The trusted-floor object
    binds the exact candidate VersionId and checkpoint identity; the broker
    retrieves that version and compares every envelope field before allowing
    an anchor advancement. The separately governed DynamoDB anchor remains
    the monotonic record of the previously accepted state.
    """
    bucket_name = (bucket or os.getenv("AGENT_AUDIT_CHECKPOINT_S3_BUCKET", "")).strip()
    candidate_key = (
        checkpoint_key
        or os.getenv("AGENT_SANDBOX_AUDIT_CHECKPOINT_S3_KEY", "")
    ).strip()
    floor_key = (
        trusted_floor_key
        or os.getenv("AGENT_SANDBOX_AUDIT_CHECKPOINT_FLOOR_S3_KEY", "")
    ).strip()
    trusted_store_id = (
        store_id or os.getenv("AGENT_SANDBOX_AUDIT_STORE_ID", "")
    ).strip()
    if max_future_skew_seconds is None:
        raw_skew = os.getenv(
            "AGENT_SANDBOX_AUDIT_CHECKPOINT_MAX_FUTURE_SKEW_SECONDS", ""
        ).strip()
        try:
            max_future_skew_seconds = float(raw_skew)
        except (TypeError, ValueError) as exc:
            raise BrokerRequestError(
                "broker checkpoint clock-skew policy is not configured"
            ) from exc
    if (
        not bucket_name
        or not candidate_key
        or not floor_key
        or candidate_key == floor_key
        or candidate_key.startswith("/")
        or floor_key.startswith("/")
        or not trusted_store_id
    ):
        raise BrokerRequestError("broker trusted checkpoint storage is not configured")
    if (
        isinstance(max_future_skew_seconds, bool)
        or not isinstance(max_future_skew_seconds, (int, float))
        or not math.isfinite(max_future_skew_seconds)
        or max_future_skew_seconds < 0
        or max_future_skew_seconds > 60
    ):
        raise BrokerRequestError("broker checkpoint clock skew must be between 0 and 60 seconds")
    if not callable(now):
        raise BrokerRequestError("broker checkpoint clock is invalid")
    if not callable(audit_history_verifier):
        raise BrokerRequestError("independent audit-history verifier is required")
    if s3_client is None:
        try:
            import boto3
        except ImportError as exc:
            raise IntentUnavailable("broker S3 checkpoint support requires boto3") from exc
        region = os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION")
        s3_client = boto3.client("s3", region_name=region)

    def validate(payload: dict[str, Any]) -> bool:
        authority = payload["authority"]
        requested_store_id = payload["store_id"]
        if (
            authority != checkpoint_integrity.SANDBOX_AUTHORITY
            or requested_store_id != trusted_store_id
        ):
            raise BrokerRequestError("broker checkpoint authority or store is not authorized")

        item = adapter._read(adapter.anchor_table, adapter._anchor_key(requested_store_id))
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
        try:
            current = json.loads(stored_json)
        except (TypeError, ValueError) as exc:
            raise BrokerRequestError("stored monotonic anchor is invalid") from exc

        floor_raw, _floor_version = _read_trusted_s3_object(
            s3_client, bucket=bucket_name, key=floor_key
        )
        try:
            floor_value = json.loads(
                floor_raw.decode("utf-8"),
                object_pairs_hook=_reject_duplicate_json_keys,
            )
            floor = checkpoint_integrity.validate_trusted_checkpoint_floor(
                floor_value,
                authority=authority,
                store_id=requested_store_id,
            )
            proposed = payload["proposed_anchor"]
            validate_floor_against_anchor(
                floor, proposed, authority=authority, store_id=requested_store_id
            )
        except BrokerRequestError:
            raise
        except Exception as exc:
            raise BrokerRequestError("trusted floor does not match the proposed anchor") from exc

        candidate_version_id = floor["candidate_version_id"]
        candidate_raw, actual_version_id = _read_trusted_s3_object(
            s3_client,
            bucket=bucket_name,
            key=candidate_key,
            version_id=candidate_version_id,
        )
        if actual_version_id != candidate_version_id:
            raise BrokerRequestError(
                "S3 returned a candidate version different from the trusted pin"
            )
        try:
            candidate = checkpoint_integrity.parse_checkpoint(
                candidate_raw, authority=authority, store_id=requested_store_id
            )
            requested_candidate = checkpoint_integrity.validate_checkpoint_envelope(
                payload["candidate_checkpoint"],
                authority=authority,
                store_id=requested_store_id,
            )
        except Exception as exc:
            raise BrokerRequestError("candidate checkpoint envelope is invalid") from exc
        if candidate != requested_candidate:
            raise BrokerRequestError("publisher candidate differs from the pinned S3 object")

        try:
            current_time = now()
        except Exception as exc:
            raise IntentUnavailable("broker clock is unavailable") from exc
        if (
            isinstance(current_time, bool)
            or not isinstance(current_time, (int, float))
            or not math.isfinite(current_time)
            or current_time <= 0
        ):
            raise IntentUnavailable("broker clock returned an invalid timestamp")
        latest_allowed = current_time + max_future_skew_seconds
        if floor["created_at"] > latest_allowed or candidate["created_at"] > latest_allowed:
            raise BrokerRequestError("trusted checkpoint timestamp is too far in the future")

        # The independently assumed, read-only verifier checks the actual
        # sandbox audit chain, checkpoint freshness, trusted floor, external
        # anchor, and the event budget including this pending reservation.
        try:
            audit_result = audit_history_verifier(
                proposed_anchor=proposed, reserve_unanchored_events=1
            )
        except Exception as exc:
            raise IntentUnavailable(
                "independent audit-history verification is unavailable"
            ) from exc
        if (
            not isinstance(audit_result, dict)
            or audit_result.get("valid") is not True
            or audit_result.get("policy_accepted") is not True
            or audit_result.get("external_anchor_verified") is not True
            or audit_result.get("anchor_advancement_verified") is not True
            or audit_result.get("trusted_floor_verified") is not True
            or audit_result.get("candidate_version_pinned") is not True
            or audit_result.get("authority") != authority
            or audit_result.get("store_id") != requested_store_id
            or isinstance(audit_result.get("unanchored_suffix"), bool)
            or not isinstance(audit_result.get("unanchored_suffix"), int)
            or audit_result["unanchored_suffix"] < 0
        ):
            raise BrokerRequestError("independent audit-history policy rejected advancement")

        try:
            checked = validate_advancement_metadata(
                current,
                proposed,
                authority=authority,
                store_id=requested_store_id,
                candidate_checkpoint=candidate,
            )
        except Exception as exc:
            raise BrokerRequestError("monotonic checkpoint advancement was rejected") from exc
        return json.dumps(
            checked, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ) == json.dumps(
            proposed, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        )

    return validate


def dispatch_broker_request(
    adapter: Any,
    path: str,
    payload: Any,
    *,
    scope_registry: CertificateScopeRegistry,
    client_cert_sha256: str,
    open_intent_validator: Callable[[dict[str, Any]], bool] | None = None,
) -> dict[str, Any]:
    """Dispatch a schema-checked lifecycle operation; never accepts raw writes.

    Opening a reservation requires an independently configured broker-side
    validator. Publisher-side validation is not trusted as authorization.
    """
    data = _validate_payload(path, payload)
    if not isinstance(scope_registry, CertificateScopeRegistry):
        raise PermissionError("certificate scope registry is required")
    # Authorize before validation or any mutation. For transitions the authority
    # comes only from the durable intent record, never from the request or proof.
    if path.endswith("/open"):
        authority = data["authority"]
    else:
        reader = getattr(adapter, "read_intent_authority", None)
        if not callable(reader):
            raise IntentUnavailable("stored intent scope is unavailable")
        authority = reader(store_id=data["store_id"], intent_id=data["intent_id"])
        if authority is None:
            raise PermissionError("intent has no stored authority scope")
    scope_registry.authorize(
        cert_sha256=client_cert_sha256, authority=authority, store_id=data["store_id"]
    )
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
                "expected_anchor_json", "proposed_anchor", "authority",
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
    scope_registry: CertificateScopeRegistry,
    open_intent_validator: Callable[[dict[str, Any]], bool],
    connection_timeout_seconds: float = _SOCKET_TIMEOUT_SECONDS,
    max_connections: int = _MAX_CONNECTIONS,
) -> ThreadingHTTPServer:
    """Create a low-level mTLS server for tests and controlled composition only.

    Production workloads must use
    publication_intent_security.create_production_broker_server_from_config.
    This constructor accepts an arbitrary validator callback and is not a
    supported production entry point.
    """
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
    if not isinstance(scope_registry, CertificateScopeRegistry):
        raise BrokerRequestError("certificate scope registry is required")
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
            if not peer or hashlib.sha256(peer).hexdigest() not in scope_registry.fingerprints:
                self._respond(403, {"error": "client certificate not authorized"})
                return
            if self.path not in _ROUTES:
                self._respond(404, {"error": "unsupported broker operation"})
                return
            if self.headers.get_content_type() != "application/json":
                self._respond(415, {"error": "application/json required"})
                return
            try:
                content_length = _request_content_length(self.headers)
            except OverflowError:
                self.close_connection = True
                self._respond(413, {"error": "request body size invalid"})
                return
            except BrokerRequestError:
                self.close_connection = True
                self._respond(400, {"error": "ambiguous or invalid HTTP framing"})
                return
            try:
                try:
                    raw_body = _read_exact_body(self.rfile, content_length)
                except BrokerRequestError:
                    self.close_connection = True
                    self._respond(400, {"error": "incomplete request body"})
                    return
                payload = json.loads(
                    raw_body,
                    object_pairs_hook=_reject_duplicate_json_keys,
                )
                result = dispatch_broker_request(
                    adapter, self.path, payload,
                    scope_registry=scope_registry,
                    client_cert_sha256=hashlib.sha256(peer).hexdigest(),
                    open_intent_validator=open_intent_validator,
                )
            except PermissionError:
                self._respond(403, {"error": "client certificate not authorized"})
                return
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
