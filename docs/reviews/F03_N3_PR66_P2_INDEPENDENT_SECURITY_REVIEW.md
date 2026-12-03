# P2 Independent Security Review Record — PR #66 (Transaction-Shape Enforcement Boundary)

This is the repository record of the independent P2 security review dossier for PR #66. Parts 1–10 reproduce the dossier. Part 11 holds mechanical cross-checks and one additional observation made while recording it, kept separate so nothing in the dossier is silently altered.

It is the companion to the P1 record for the same commit (`F03_N3_PR66_P1_INDEPENDENT_SECURITY_REVIEW.md`, on branch `review/f03-n3-pr66-p1-independent-review`). The P1 record noted that the broker module was not covered by the P1 dossier; this dossier covers it.

**This record does not authorize AWS changes, deployment, credential modification, merge, or live Q1 testing. Deployed credential and host isolation are not established by it.**

## 1. Review identity

| Field | Value |
|---|---|
| Repository | `escorpioantares66-cmyk/github-practice-ai` |
| Review target | PR #66 — P2 broker / transaction-shape enforcement boundary |
| **Exact commit SHA reviewed** | `92191e610d152e80b2b36b5391cc18444daf3a95` |
| Reviewer (as signed) | `escorpioantares66-cmyk` |
| Review date | 2026-12-04 |
| Review type | Code review only; no AWS deploy or credential operations |
| Primary artifacts | `publication_intent_broker.py`, `dynamodb_monotonic_anchor.py`, the adapter, tests, `F03_N3_P1_P2_IMPLEMENTATION.md` |
| Source dossier | `F03_N3_P2_Independent_Security_Review_PR66.pdf`, SHA-256 `f07864c0f54456db462d71c2034c8a3e2fc6c5af2461b0ba4a5de50e610ec6be` |

**Central question (from the dossier):** can a compromised or untrusted publisher cause the broker to execute an unauthorized transaction, or gain access to the broker's privileged execution authority?

Under the reviewed code paths, the fixed lifecycle interface, strict schemas, required broker-side open validator and mTLS client-certificate pinning prevent the publisher from supplying arbitrary transaction shapes or invoking privileged adapter methods without going through the broker. Credential and host isolation remain deployment-dependent and are not proven by this code review.

## 2. Verdict

**PASS WITH NON-BLOCKING FINDINGS.**

No unresolved Critical or High finding was identified that permits transaction-shape manipulation, bypass of broker-side open validation, or code-path access from the publisher to privileged adapter execution. Medium findings concern TOCTOU residual risk (mitigated by DynamoDB conditions), bootstrap-method co-location, and test/integration limits. Deployment controls (workload isolation, secrets, network, IAM) are out of scope for a code-level PASS.

## 3. Transaction-shape enforcement (per dossier)

- Routes are fixed in `_ROUTES` (lines 30–35): open, commit, fence, abandon only. The handler returns 404 for any other path (lines 306–308).
- `_validate_payload` (48–92) enforces exact key-set equality per operation, so extra fields are rejected. IDs are regex-constrained. Generation must be a positive int. Open requires proposed generation == expected + 1.
- `dispatch_broker_request` (134–167) maps path to an adapter method name only. It never accepts table names, keys, expressions, or raw `TransactWriteItems` members from the caller.
- The open path strips `authority` and `candidate_checkpoint` after validation and before calling the adapter (157–163), so they cannot alter adapter-side transaction construction.
- Non-POST methods return 405. Content-Type must be `application/json`. Body size is bounded.

**Conclusion:** fixed transaction-shape enforcement is implemented in code. No arbitrary transaction execution route found.

## 4. Open-intent validation (per dossier)

- `create_broker_server` requires a callable `open_intent_validator` (273–274). Dispatch also requires it for open (147–149). A missing validator fails closed.
- `make_anchor_advancement_validator` (95–131):
  - performs a strongly consistent `adapter._read` of the live anchor;
  - compares generation and `anchor_json`;
  - runs `validate_advancement` against the proposed anchor, authority and candidate;
  - accepts only if the canonical JSON of the checked result equals `proposed_anchor`.
- Publisher-local validation is not accepted as authorization.
- **TOCTOU:** the validator read occurs before the adapter's open transaction. A concurrent change can cause a validator pass followed by a transaction conflict. The adapter's `ConditionExpression`s on open are the authoritative concurrency control. The residual race fails closed toward conflict, not silent success, if the conditions are correct. Live Q3 is still required.

**Conclusion:** broker-side open validation is required and uses live anchor state. TOCTOU residual noted as Medium.

## 5. Credential isolation: code versus deployment (per dossier)

**Code-enforced**

- `DynamoDBAnchorStore.advance` requires a broker with callable `open_intent`/`commit_intent` (151–158) and raises if absent. `dynamodb_monotonic_anchor.py` does not import `IntentTransactionAdapter` (a test asserts this).
- `get_configured_anchor_store`: a partial broker environment (some but not all of URL/CA/cert/key) fails closed (221–224).
- The publisher client holds only mTLS client certificate material and talks HTTPS to the broker. It does not construct the write adapter.

**Deployment-dependent (not proven by code)**

- The broker workload holds AWS write credentials; the publisher does not. Secret mounts, instance profiles, IRSA/workload identity and network path must stop the publisher process from reading broker credentials or reaching the DynamoDB write API with broker rights.
- `bootstrap()` still performs a direct `put_item` on the same class (88+). It is intended only under the bootstrap principal, and publisher IAM must deny `PutItem` (P1). The co-location is a residual operational risk if mis-invoked under the wrong credentials.

**Conclusion:** the publisher code path cannot invoke privileged adapter methods without a broker client. True credential isolation is deployment-dependent.

## 6. Mutual TLS and transport (per dossier)

- **Server:** `PROTOCOL_TLS_SERVER`, minimum TLS 1.2, `CERT_REQUIRED`, client CA loaded, `OP_NO_COMPRESSION` (248–258). An additional SHA-256 fingerprint allow-list on the DER peer certificate (275–279, 302–305); unauthorized clients get 403.
- **Client:** HTTPS origin only (no credentials, query or fragment in the URL); TLS 1.2+; client certificate chain; the redirect handler returns `None` (170–172, 188–206).
- **Size limits:** request `Content-Length` is checked; the response body is capped at 1 MiB.
- **Timeout:** configurable; default client timeout is 5 s.
- Network restrictions (private connectivity, no public exposure, firewall) are not enforced in code. They are a deployment control.

**Conclusion:** mTLS, pinning and an HTTPS-only client are implemented. No insecure transport fallback in the reviewed client or server constructors.

## 7. Adversarial bypass matrix (per dossier)

| Scenario | Dossier assessment |
|---|---|
| Direct adapter from the publisher production path | Prevented by code (no local adapter; broker required) |
| Unsupported routes / HTTP methods | Prevented by code (404/405) |
| Missing, invalid or unauthorized client certificates | Prevented by code (TLS handshake / 403 pin) |
| Extra JSON fields, bad types, bad generation | Prevented by code (schema equality and type checks) |
| Missing open validator | Prevented by code (fail closed) |
| Partial broker configuration | Prevented by code (fail closed) |
| Stale open (validator vs transaction) | Mitigated by adapter conditions; residual TOCTOU gives conflict, not silent success, if conditions hold |
| Replay / reorder / concurrency of lifecycle | Primarily adapter + DynamoDB conditions; live Q3 evidence still required |
| Publisher obtains broker AWS credentials | Deployment control (not demonstrable in unit tests) |
| Alternate privileged execution (shared host / metadata) | Deployment control |

## 8. Test quality and coverage (per dossier)

The dossier statically inspected `tests/test_publication_intent_broker.py`. Coverage includes:

- fixed routes only;
- extra-field and invalid-generation rejection;
- live-anchor open rejection via `make_anchor_advancement_validator`;
- publisher source has no `IntentTransactionAdapter`;
- HTTPS-only client URL;
- mTLS accepting a pinned client and rejecting another CA-valid client;
- server `CERT_REQUIRED` and TLS 1.2;
- conflict surfaces as `IntentConflict`, not success.

Limitations noted by the dossier:

- `FakeAdapter`, not real DynamoDB.
- In-process TLS tests, not the deployed network path.
- No automated proof that removing the fingerprint check would fail a gate beyond the existing pin test.
- Concurrency and replay against the live service are not in this file.

The dossier judges the tests meaningful boundary tests: they would fail if the fixed routes, schema equality, pin check or no-local-adapter assertions were removed.

## 9. Findings (per dossier)

**Critical / High: none.**

| ID | Severity | Finding | Dossier remediation |
|---|---|---|---|
| M1 | Medium | TOCTOU between the open-intent validator read and the adapter's open transaction (`publication_intent_broker.py`, `make_anchor_advancement_validator` + dispatch; adapter `open_intent` conditions). A concurrent anchor change after validation may race; it should surface as a conflict if the `ConditionExpression`s are correct. | Document reliance on the adapter conditions; ensure the open transaction conditions encode the same generation/anchor predicates; cover with live concurrency tests in Q3. |
| M2 | Medium | `bootstrap()` direct `put_item` remains on `DynamoDBAnchorStore` (`dynamodb_monotonic_anchor.py`, ~88–110). If invoked under publisher credentials with IAM misconfigured, it could write. | Keep bootstrap on a separate type or entrypoint; retain the P1 Deny on `PutItem`; never inject bootstrap-capable clients into publisher workloads. |
| L1 | Low | Network exposure and secret isolation are deployment-only. | — |
| L2 | Info | Unit tests do not replace live Q1/Q2/Q3 evidence bundles. | — |

## 10. Explicit conclusions and decision (per dossier)

- Fixed transaction-shape enforcement: **yes**, code-enforced.
- Broker-side open-intent validation: **yes**, required and live-anchor based; TOCTOU residual mitigated by adapter conditions.
- Publisher/broker credential isolation: the publisher code path cannot call the privileged adapter; actual credential non-access is deployment-dependent.
- Mutual TLS and certificate authorization: **yes** — CA validation, SHA-256 pin, TLS 1.2+; no insecure client URL scheme.
- Alternate privileged execution paths in the reviewed publisher path: not present in code; shared-host and credential leakage remain deployment risks.

No unresolved Critical or High finding permits transaction-shape manipulation, bypass of broker-side validation, or code-level access to broker privilege through the publisher boundary. Verdict: **PASS WITH NON-BLOCKING FINDINGS**. This is not proof of deployed workload or credential isolation. Record in Issue #63 only after findings disposition. P1 and live qualification remain separate.

*Signed (as in the source dossier): escorpioantares66-cmyk, Independent Reviewer — P2 Transaction-Shape Enforcement Boundary, 2026-12-04.*

## 11. Recording notes: mechanical cross-checks

These are not part of the dossier's findings. They were made against the code at `92191e61…` while recording it.

### Verified against the source

| Dossier claim | Result |
|---|---|
| PR #66 head is `92191e61…` | Confirmed (`refs/pull/66/head` at the time of recording). |
| Routes (30–35), 404 (306–308), `_validate_payload` (48–92), dispatch (134–167), field stripping on open (157–163) | Confirmed. Line numbers match. |
| Validator required (273–274, 147–149); validator behaviour (95–131) | Confirmed. `validate_advancement` also verifies the candidate bundle, so broker-side validation includes candidate checks. |
| Server mTLS (248–258), pin (275–279, 302–305), client constraints (170–172, 188–206), 1 MiB response cap, 5 s default timeout | Confirmed. |
| `advance()` requires a broker (151–158); partial broker configuration fails closed (221–224); `bootstrap()` direct `put_item` | Confirmed. The module imports only `PublicationIntentBrokerClient`. |
| M1 remediation: open transaction encodes the same generation/anchor predicates | **Already present in the adapter.** The open transaction includes a `ConditionCheck` on the anchor row with `generation = :expected AND anchor_json = :expected_anchor`, plus pointer conditions on status, version and fence counter. This is code-level only. Behaviour against real DynamoDB is untested (Q3). |

**Minor inaccuracy:** the dossier says non-POST methods return 405. The handler defines only `do_GET`, `do_PUT` and `do_DELETE` (405) in addition to `do_POST`. Other methods (such as HEAD, PATCH, OPTIONS) fall to the standard library's default of 501 (as I understand `BaseHTTPRequestHandler`; I did not test it). They never reach dispatch, so there is no security effect.

### Additional observation not in the dossier — N1: TLS handshake can stall the broker (availability)

- **Location:** `create_broker_server`, lines 348–353. The TLS context wraps the *listening* socket. The per-connection socket timeout (line 286) is set in `setup()`, which runs only after the handshake. By code reading, the handshake therefore runs inside `accept()` on the single accept loop, with no timeout.
- **Reproduction:** I ran the broker server from the PR #66 tree with a fake adapter, locally generated test certificates, and a pinned client.
  1. A baseline `fence_intent` call returned `OK` in 0.01 s.
  2. A raw TCP connection was opened to the broker port and nothing was sent.
  3. Two legitimate pinned-client calls then failed with `IntentUnavailable` (`The handshake operation timed out`) after 3.00 s each.
  4. After the stalled connection was closed, the next call succeeded in 0.01 s.
- **Impact:** a single peer that can reach the port, with no certificate, can block all legitimate lifecycle calls (open, commit, fence, abandon) for as long as it holds the connection open. I observed this for several seconds. This is availability only, and it fails closed: callers see `IntentUnavailable` and no unauthorized write results. It does also block fence and abandon, which are the recovery operations.
- **Severity:** left to the reviewer. I would not classify it above Medium because the transaction-shape boundary is intact. The dossier lists network exposure as deployment-only (L1); this weakness shows the code itself adds no protection against it.
- **Possible correction:** complete the handshake per connection, in the handler thread with a timeout, instead of on the listening socket. Add a regression test that holds an idle TCP connection open and asserts that a legitimate client still succeeds.
- **Caveats:** the experiment used Python 3.13 and OpenSSL 3.0.13 in a sandbox. I stubbed the `cachetools` import, which the broker code does not use. It is not a deployed-network test.

### Other observations

- **N2 (Informational):** the pin check is set membership only. Any pinned client certificate may call all four routes for any `store_id` and `intent_id`. There is no mapping from certificate to store or operation. This matters if more than one publisher or store ever shares a broker.
- **N3 (Informational):** `dynamodb_monotonic_anchor.py` imports `publication_intent_broker`, which imports `publication_intent_transactions`. The adapter module is therefore importable in the publisher process, though no code instantiates it there. The isolation relies on the publisher having no write credentials (P1), not on import structure.
- **Proof verification** (publisher/custodian independence, Q4) is not covered by this dossier. Commit, fence and abandon accept a `proof` that the adapter verifies; how its verifiers are configured on the broker side remains a Q4 matter.

### Not performed

- **Tests were not executed by me.** The test environment lacks `cachetools` and package installation is disabled, so the dossier's statements about test behaviour are unverified here.
- No live AWS, IAM or DynamoDB testing.
- No review of CI workflow changes in PR #66 (they only add branch names to trigger lists).
