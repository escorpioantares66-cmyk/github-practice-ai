"""Test-first WP3 barrier protocol: request binding, linearizability and freshness."""
import copy
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from stage2_sdk_ai import barrier_snapshot_protocol as protocol

STORE = "store-wp3"
AUTHORITY = "publication"
REQUEST = "publish-request-001"
CREDENTIAL = "custodian-client"
MAX_BARRIER_AGE = 300
MAX_CLOCK_SKEW = 5


def nonce_text(value: bytes) -> str:
    import base64

    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def key_pair():
    private = Ed25519PrivateKey.generate()
    return private, private.public_key()


class LinearizableBarrierStore:
    """Test double: append acknowledgements and barrier capture share one lock."""

    def __init__(self):
        self._lock = threading.RLock()
        self.events = []

    def append_acknowledged(self, event_hash):
        with self._lock:
            seq = len(self.events) + 1
            self.events.append({"seq": seq, "hash": event_hash})
            return seq

    def capture_barrier(self, store_id, authority):
        with self._lock:
            high = len(self.events)
            return high, self.events[-1]["hash"] if high else "0" * 64


@pytest.fixture
def barrier_env():
    private, public = key_pair()
    store = LinearizableBarrierStore()
    now = [1_700_000_000]

    def authenticate(credential):
        if credential != CREDENTIAL:
            raise protocol.AuthenticationError("invalid credential")
        return protocol.Principal("custodian-client")

    def authorize(principal, store_id, authority, operation):
        if (
            store_id != STORE
            or authority != AUTHORITY
            or operation not in {"publication", "action_execution"}
        ):
            raise protocol.AuthorizationError("scope denied")

    service = protocol.BarrierProtocol(
        store=store,
        authenticate=authenticate,
        authorize=authorize,
        signer=protocol.Ed25519BarrierSigner("barrier-key-1", private),
        clock=lambda: now[0],
        clock_health=lambda: True,
        max_lifetime_seconds=MAX_BARRIER_AGE,
    )
    return service, store, {"barrier-key-1": public}, now


def make_request(nonce=b"n" * 32, request_id=REQUEST, operation="publication", receipt_floor=0):
    return protocol.BarrierRequest(
        schema_version=1,
        store_id=STORE,
        authority=AUTHORITY,
        request_id=request_id,
        operation=operation,
        nonce=nonce_text(nonce),
        receipt_lower_bound=receipt_floor,
    )


def issue(service, req, credential=CREDENTIAL):
    return service.issue(req, credential=credential)


def test_claim_binds_request_and_accepted_high_water(barrier_env):
    service, store, keys, now = barrier_env
    store.append_acknowledged("a" * 64)
    store.append_acknowledged("b" * 64)
    claim = issue(service, make_request())
    claims = claim["claims"]
    assert claims["store_id"] == STORE
    assert claims["authority"] == AUTHORITY
    assert claims["request_id"] == REQUEST
    assert claims["operation"] == "publication"
    assert claims["nonce"] == nonce_text(b"n" * 32)
    assert claims["high_water_seq"] == 2
    assert claims["high_water_hash"] == "b" * 64
    assert claims["issued_at"] == now[0]
    assert protocol.verify_barrier(
        claim, keys, expected_request=make_request(), now=now[0],
        clock_uncertainty_seconds=0,
    )


def test_append_acknowledged_before_barrier_is_included(barrier_env):
    service, store, _, _ = barrier_env
    acknowledged = store.append_acknowledged("a" * 64)
    claim = issue(service, make_request())
    assert claim["claims"]["high_water_seq"] >= acknowledged


def test_concurrent_append_and_barrier_capture_is_consistent(barrier_env):
    service, store, _, _ = barrier_env
    failures = []
    start = threading.Barrier(2)

    def appender():
        start.wait()
        for i in range(40):
            store.append_acknowledged(f"{i:064x}")

    def barrier_worker():
        start.wait()
        for i in range(12):
            claim = issue(service, make_request(bytes([i + 1]) * 32, f"race-{i}"))
            high = claim["claims"]["high_water_seq"]
            with store._lock:
                actual = store.events[high - 1]["hash"] if high else "0" * 64
                if claim["claims"]["high_water_hash"] != actual:
                    failures.append((high, claim["claims"]["high_water_hash"], actual))
                if high > len(store.events):
                    failures.append(("high-water beyond stored history", high))

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(appender), pool.submit(barrier_worker)]
        for future in futures:
            future.result()
    assert not failures
    assert [e["seq"] for e in store.events] == list(range(1, 41))


def test_same_request_nonce_retry_returns_exact_original_claim(barrier_env):
    service, _, _, now = barrier_env
    first = issue(service, make_request())
    now[0] += 10
    retry = issue(service, make_request())
    assert retry == first
    assert retry["claims"]["issued_at"] == first["claims"]["issued_at"]
    assert retry["claims"]["expires_at"] == first["claims"]["expires_at"]


def test_nonce_reuse_for_different_request_is_rejected(barrier_env):
    service, _, _, _ = barrier_env
    issue(service, make_request())
    with pytest.raises(protocol.ReplayError):
        issue(service, make_request(request_id="different-request"))


@pytest.mark.parametrize(
    "different",
    [
        make_request(nonce=b"x" * 32),
        make_request(request_id="other-request"),
        make_request(operation="action-execution"),
        make_request(receipt_floor=4),
    ],
)
def test_verifier_rejects_request_binding_mismatch(barrier_env, different):
    service, _, keys, now = barrier_env
    claim = issue(service, make_request())
    assert not protocol.verify_barrier(
        claim, keys, expected_request=different, now=now[0],
        clock_uncertainty_seconds=0,
    )


def test_signature_unknown_key_domain_and_claim_tampering_fail(barrier_env):
    service, _, keys, now = barrier_env
    claim = issue(service, make_request())
    altered = copy.deepcopy(claim)
    altered["claims"]["high_water_seq"] += 1
    assert not protocol.verify_barrier(
        altered, keys, expected_request=make_request(), now=now[0],
        clock_uncertainty_seconds=0,
    )
    assert not protocol.verify_barrier(
        claim, {}, expected_request=make_request(), now=now[0],
        clock_uncertainty_seconds=0,
    )
    wrong_domain = protocol.sign_claims(
        claim["claims"], service.signer._private_key, domain=b"wrong-domain"
    )
    assert not protocol.verify_barrier(
        wrong_domain, keys, expected_request=make_request(), now=now[0],
        clock_uncertainty_seconds=0,
    )


@pytest.mark.parametrize(
    "delta,uncertainty,skew",
    [
        (0, 0, 6),                 # excessive skew
        (0, 6, 0),                 # uncertainty exceeds policy
        (-1, 0, 0),                # future-issued evidence
        (MAX_BARRIER_AGE + 1, 0, 0),# expired
        (MAX_BARRIER_AGE, 1, 0),    # age plus uncertainty exceeds lifetime
        (0, float("nan"), 0),        # NaN uncertainty must not bypass checks
        (0, float("inf"), 0),        # infinite uncertainty must be rejected
        (0, 0, float("nan")),        # NaN skew must not bypass checks
    ],
)
def test_freshness_skew_and_uncertainty_fail_closed(barrier_env, delta, uncertainty, skew):
    service, _, keys, now = barrier_env
    claim = issue(service, make_request())
    assert not protocol.verify_barrier(
        claim, keys, expected_request=make_request(), now=now[0] + delta,
        clock_uncertainty_seconds=uncertainty, clock_skew_seconds=skew,
        max_clock_skew_seconds=MAX_CLOCK_SKEW, max_age_seconds=MAX_BARRIER_AGE,
    )


def test_expiry_deadline_is_strict(barrier_env):
    service, _, keys, now = barrier_env
    claim = issue(service, make_request())
    assert protocol.verify_barrier(
        claim, keys, expected_request=make_request(),
        now=now[0] + MAX_BARRIER_AGE - 1, clock_uncertainty_seconds=0,
    )
    assert not protocol.verify_barrier(
        claim, keys, expected_request=make_request(),
        now=now[0] + MAX_BARRIER_AGE, clock_uncertainty_seconds=0,
    )


def test_receipt_floor_must_not_exceed_barrier_high_water(barrier_env):
    service, store, _, _ = barrier_env
    store.append_acknowledged("a" * 64)
    with pytest.raises(protocol.BarrierError):
        issue(service, make_request(receipt_floor=2))


def test_bad_nonce_shape_and_scope_rejected(barrier_env):
    service, _, _, _ = barrier_env
    malformed = protocol.BarrierRequest(
        schema_version=1, store_id=STORE, authority=AUTHORITY,
        request_id=REQUEST, operation="publication", nonce="short",
        receipt_lower_bound=0,
    )
    with pytest.raises(protocol.BarrierError):
        issue(service, malformed)
    with pytest.raises(protocol.AuthorizationError):
        issue(service, make_request(operation="other-operation"))


def test_clock_unhealthy_or_monotonic_epoch_mismatch_invalidates(barrier_env):
    service, _, keys, now = barrier_env
    claim = issue(service, make_request())
    assert not protocol.verify_barrier(
        claim, keys, expected_request=make_request(), now=now[0],
        clock_uncertainty_seconds=0, clock_healthy=False,
    )
    assert not protocol.verify_barrier(
        claim, keys, expected_request=make_request(), now=now[0],
        clock_uncertainty_seconds=0, monotonic_epoch_matches=False,
    )


def test_action_execution_barrier_lifetime_is_capped_at_sixty_seconds(barrier_env):
    service, _, _, _ = barrier_env
    claim = issue(service, make_request(operation="action_execution"))
    assert claim["claims"]["expires_at"] - claim["claims"]["issued_at"] <= 60


def test_unhealthy_custodian_clock_prevents_issuance(barrier_env):
    service, _, _, _ = barrier_env
    service.clock_health = lambda: False
    with pytest.raises(protocol.BarrierError):
        issue(service, make_request())


def test_request_id_reuse_with_changed_nonce_is_rejected(barrier_env):
    service, _, _, _ = barrier_env
    issue(service, make_request())
    with pytest.raises(protocol.ReplayError):
        issue(service, make_request(nonce=b"x" * 32, request_id=REQUEST))
def test_verifier_rejects_action_barrier_lifetime_over_sixty_seconds(barrier_env):
    service, _, keys, now = barrier_env
    req = make_request(operation="action_execution")
    claim = issue(service, req)
    claims = copy.deepcopy(claim["claims"])
    claims["expires_at"] = claims["issued_at"] + 61
    extended = service.signer.sign(claims)
    assert not protocol.verify_barrier(
        extended, keys, expected_request=req, now=now[0],
        clock_uncertainty_seconds=0, max_age_seconds=MAX_BARRIER_AGE,
    )

