# WP3 — Barrier, Snapshot and Status-Index Protocol Contract

**Status:** Design contract and adversarial test plan; implementation not started.  
**Parent:** F-03-R2 publication authority contract §§5, 8.1.  
**Depends on:** WP1 canonical schema; WP2 append reference protocol.  
**Scope:** Isolated reference protocol and tests only. No lifecycle integration, production backend, AWS/IAM, deployment, migration, or trust-root changes.

## 1. Objective and security boundary

WP3 establishes how a verifier obtains a request-bound view of the custodian's accepted event history, how immutable snapshots prove chain completeness and prefix continuity, and how a signed status index represents current-use state derived from that history.

A signature establishes who signed a claim and that it has not changed; it does not establish that the claim is latest, complete, consistent, or fresh. WP3 must separately establish:
- Request binding: evidence is issued for this exact request/action, store and authority, challenge nonce, and operation.
- Completeness: snapshot/index covers the accepted high-water bound and contains no omitted or unverified sequence range.
- Continuity: newly accepted evidence extends the verifier's previously accepted prefix, without rollback or fork.
- Freshness: issuance, barrier and use satisfy explicit clock-health and age policy.
- Derived status: status entries are deterministic views of authenticated lifecycle events; they are not standalone authorization.

The modules are reference/test implementations. They do not qualify network transport, service availability, durable state, independent administration, signing-key custody, trusted time, or multi-process linearizability.

## 2. WP3 components and interfaces (proposed)

Keep interfaces narrow and data-only; injected ports supply signing, trusted-key lookup, time-health, persistence and custodian operations.

### 2.1 Barrier protocol

A barrier request contains schema version, store ID, authority ID, exact request/action ID, a fresh 256-bit nonce, operation class, and authenticated caller/custodian context.

A custodian-issued signed barrier claim binds:
- Schema/version, barrier ID, custodian ID, store and authority.
- Request/action ID, operation class and nonce.
- Accepted high-water sequence/hash and receipt lower-bound when applicable.
- Challenge-received/issued timestamps and expiry.
- Signer key ID/algorithm, clock-health reference and canonical digest/signature wrapper.

Issuer semantics:
1. Authenticate/authorize caller, configured store, authority and operation class.
2. Reject malformed or previously consumed nonce/request binding; challenge is single-use and unpredictable.
3. Linearize against append acceptance and capture the accepted contiguous high-water sequence/hash. Every acknowledged append before the barrier must be included.
4. Sign using the barrier domain label and return only after barrier state is committed/recorded.
5. Same request/nonce retry may return the identical result only under explicit idempotency; it must not mint a new expiry or silently refresh age. A fresh barrier uses a new nonce.
6. Expiry and age are policy-bounded; publication barrier lifetime is at most 300 seconds, action barrier age at most 60 seconds, clock-skew ceiling 5 seconds (risk owner may tighten). Clock uncertainty is added conservatively. Restart, monotonic discontinuity, rollback, source loss or unhealthy time invalidates outstanding barriers.

### 2.2 Snapshot and manifest

A snapshot is immutable and identified by a never-reused snapshot ID. Its signed manifest binds schema/version, store/authority, custodian/key ID, snapshot ID, first/high-water sequence, high-water hash, event count, canonical content digest, exact segment/range descriptors, creation time, retention policy, barrier ID/nonce/request ID and barrier sequence/hash, event and producer-binding schema versions, signature algorithm/digest/signature.

The snapshot carries full ordered history from genesis through high-water, or immutable segment references plus proofs reconstructing the exact prefix. Every range is contiguous; each segment digest, start/end sequence, boundary hashes and links are verified. Full-history mode is the reference baseline; segment proofs are test vectors only, not a production storage implementation.

Snapshot generation occurs after the barrier. Manifest high-water must be at least barrier high-water and all required append-receipt sequences. If unable to reach this bound within the deadline, return retryable lag; never serve older snapshot as fallback.

### 2.3 Snapshot verifier and accepted-prefix pin

Verifier inputs: configured store/authority, trusted custodian keys and key status, barrier, manifest, records, trusted-clock policy, prior accepted pin and freshness/suffix policy.

Verification sequence:
1. Validate exact schemas and bounded parsing; reject duplicate JSON keys, invalid types, floats/unsafe integers, unknown fields/versions, oversized/deep content and malformed encoding.
2. Verify barrier/manifest signatures, key IDs/status, domain-separated canonical digests and request/store/authority/nonce bindings.
3. Verify barrier age/clock health, snapshot age and high-water reaches barrier and receipt lower bounds.
4. Verify complete contiguous history from configured genesis; recompute canonical event hashes, links, count and final high-water hash. Reject missing, duplicated, reordered, cross-store/authority events.
5. Verify snapshot is bound to this barrier and has no unproven omission.
6. Compare with last accepted pin. Bootstrap requires configured trusted-genesis ceremony; never infer trust from the presented snapshot. Same sequence requires exact high-water hash and compatible manifest/content identity. Higher sequence must prove the exact pinned sequence/hash is included. Lower sequence, same-sequence hash mismatch, non-prefix extension or incompatible identity is regression/fork.
7. Durably accept/advance pin with compare-and-swap before publication decision. Pin acceptance is independent of publication success. Crash/retry cannot lower/reset it.
8. Return a verified snapshot and auditable result; production callers must not bypass verification by constructing this object.

The reference pin store models atomic CAS and fault injection; it does not prove production persistence or rollback resistance.

### 2.4 Status index

The status index is a deterministic, signed derived view of authenticated lifecycle events through a verified high-water. It is not an authorization source and may not omit, override or invent source events.

Envelope and entries bind schema/version, store/authority, request/action ID and barrier nonce, lifecycle high-water sequence/hash, roster/policy versions, subject/decision ID and exact scope digest, historical acceptance and current-use states (active, revoked, suspended, withdrawn, expired, unknown), accepted_at/expiry, index generation, issue/expiry times, source event IDs/sequences, signer key ID/algorithm and canonical digest/signature.

Construction:
1. Consume only the exact WP3-verified snapshot and deterministic policy/schema version.
2. Reconcile all relevant transitions in sequence order; invalid/conflicting transitions, ambiguous states or missing source events yield unknown/denial and a verification error, never optimistic active.
3. Preserve historical acceptance separately from current-use eligibility; revocation/suspension/withdrawal/expiry affect current use without erasing history.
4. Bind to snapshot store/authority, high-water/hash, barrier/request/action nonce.
5. Sign deterministic canonical envelope; same input and policy version produce stable digest independent of map insertion order.
6. For action use, index high-water must cover barrier. If later, it must be a verified prefix extension. Read is linearizable to barrier or recomputed from verified chain through barrier. Cache cannot bypass freshness.
7. At effect time, executor independently validates signature/key status, bindings, scope, source refs, freshness, time health, transitions and expiry. Revoked, suspended, withdrawn, expired, unknown, stale, incomplete or conflicting means deny. WP3 does not implement executor.

### 2.5 Proposed reference files and API

- stage2_sdk_ai/barrier_snapshot_protocol.py: barrier claim creation/verification, manifest validation, prefix proof and verifier/pin interfaces.
- stage2_sdk_ai/status_index_protocol.py: deterministic derived-index builder, envelope signer/verifier and high-water consistency checks.
- tests/test_barrier_snapshot_protocol.py
- tests/test_status_index_protocol.py

Use injected signer, trusted-key resolver, clock-health/monotonic-age provider, custodian port and atomic pin store. No live network, AWS, filesystem or external credentials in reference implementation.

## 3. Failure semantics

Fail closed with stable categories: authentication/authorization failure; invalid nonce/request binding; barrier expired/clock unhealthy; stale snapshot; snapshot below barrier/receipt bound; invalid manifest/signature/key; malformed/incomplete chain; digest mismatch; pin regression/fork/non-prefix; pin CAS conflict; index stale/unbound/forked; missing/conflicting status source; unknown state; invalid policy/key; and time-health failure.

Retryable lag must not change freshness bounds or reuse an expired barrier. Retry snapshot materialization may reuse the same still-valid barrier only when custodian operation is idempotent and request remains bound; otherwise obtain a fresh challenge. No stale fallback, rebaseline, silent pin reset or optimistic status.

## 4. Adversarial test-first acceptance matrix

Use generated keys and deterministic/fault-injected clocks. No live keys or service credentials.

### Barrier tests
- Missing/incorrect signature, unknown/revoked key, wrong domain label, malformed schema and unsafe timestamp/sequence.
- Wrong store, authority, request/action, operation class, nonce and receipt lower-bound.
- Nonce reuse across requests; retry cannot renew expiry.
- High-water linearizes after acknowledged appends; racing append is either included or ordered after barrier, never ambiguously acknowledged before it.
- Below required receipt sequence; expired/over-age; excessive skew/uncertainty; rollback; monotonic discontinuity; reboot; source loss; unhealthy clock.
- Nonce must be cryptographically random 256-bit; reject weak/repeated caller-controlled nonce.

### Snapshot/manifest tests
- Signature/digest/key status/schema/store/authority/snapshot/barrier binding/content digest/segment descriptor tampering.
- Empty/truncated history; missing range; duplicate/reordered records; gap; wrong genesis; cross-store splice; wrong producer binding; count mismatch; terminal hash mismatch; malformed event hash/link; unexpected fields.
- High-water below barrier/receipt; snapshot predates barrier; stale snapshot; age boundary.
- Segment overlap/gap/boundary mismatch/invalid proof/unlinked segment; full-prefix required absent proof.
- Pin lower sequence; same sequence changed hash; incompatible identity; newer snapshot missing pinned prefix; exact extension succeeds.
- Pin CAS conflict; crash before/after pin; retry; rollback attempt; unavailable pin; publication failure cannot undo accepted pin.
- Bootstrap without trusted-genesis evidence; store ID reuse; key rotation/retirement/revoked manifest key.

### Status-index tests
- Determinism across map/order variations; stable digest/signature for same snapshot and policy.
- Missing/duplicate/conflicting/invalid-order/contradictory source transitions; unknown state; invalid scope/subject; missing decision/roster/policy source.
- Historical acceptance not equivalent to current-use eligibility; revoke/suspend/withdraw/expire; expiry boundary and expiry while queued.
- Index below barrier; same-sequence hash mismatch; unproven extension; fork/rollback; wrong action/request/nonce/scope; stale cache; future issue; expired index.
- Signature/digest/key/algorithm/source refs/schema/store/authority/policy/roster tampering.
- Revocation before barrier must be reflected; after barrier ordered after barrier, but action effect still re-checks freshness; missing propagation bound blocks.
- Unknown/incomplete/stale/custodian disagreement denies; index signer compromise doesn't confer authority; executor verifies independently (unit boundary only).

### Cross-protocol and resilience tests
- Snapshot/index cannot be mixed across barriers, requests, stores or authorities.
- Barrier/snapshot replay from another request fails; fresh challenge does not reuse prior result.
- Concurrent barrier/snapshot and append races yield unambiguous high-water.
- Faults at signer, custodian, pin, verifier and index-builder boundaries fail closed without partial trusted state.
- Clock/key policy versions explicit; no default that relaxes bounds.
- Fuzz/property tests for parsing bounds, sequence arithmetic, range continuity and status reducer.

## 5. WP3 exit criteria

- Contract and matrix reviewed before implementation.
- Focused tests written before code; exact CI green.
- Reference implementation isolated with injected dependencies.
- No production durability, independent administration, trusted time, network, immutable retention or action enforcement claims.
- Independent security review; findings corrected or risk-accepted by accountable human.
- WP2 skip audit remains open release gate: identify both exact test IDs/reasons/security relevance/disposition; required tests execute in suitable CI or have approved replacement. WP3 does not close this gate.

## 6. WP2 skip audit carried forward (release gate)

CI summary reports 2 skipped tests; identities and reasons are not verified. Do not guess.

Tracked actions:
1. Extract both exact test node IDs and reasons from CI or source/runner output.
2. Determine whether each is explicit marker, environment condition, optional integration or dynamic skip.
3. Classify as security-relevant, environment-required, optional/non-security or obsolete.
4. Required coverage executes in CI or approved replacement; verify exact-head result.
5. Justified conditional skip documents trigger and safety rationale; reason visible in CI.
6. Re-run with skip reasons enabled (pytest -rs) and retain run/SHA evidence.

Gate: no final F-03 security acceptance while either skip is unexplained or required security coverage remains unexecuted. Owner: implementation maintainer; independent reviewer verifies disposition. Status remains open until plan and CI evidence record it.

## 7. Explicit non-goals

No lifecycle integration/approval flow; no AWS/DynamoDB/S3 resources or permissions; no network endpoint; no production custodian; no real key custody/rotation; no production clock or pin storage/rollback resistance; no migration; no action executor/target adapter; no release or merge.
