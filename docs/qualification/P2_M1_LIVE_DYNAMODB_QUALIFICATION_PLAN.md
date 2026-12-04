# P2 M1 — Live DynamoDB Concurrency Qualification Plan

**Status:** Draft qualification sub-plan only — NOT AUTHORIZED TO EXECUTE
**Governing readiness record:** `F03_N3_Live_Testing_Authorization_Readiness_Dossier.pdf`, dated 2026-12-04; verdict: **NOT READY FOR AUTHORIZATION OF ANY LIVE TESTING**  
**Finding:** P2 M1, validator/transaction TOCTOU and service-side transaction semantics  
**Related implementation:** PR #67, exact head `47ed122bd70976575306f937cd2aa07d91eba84a`  
**Tracking:** Issue #63  
**Separation rule:** This plan is independent of PR #67's completed code-only N1/M2 remediation. It does not change that PR, its branch, or its publication-intent transaction design.

## Governing readiness assessment and reconciliation

The **F-03 N3 Live-Testing Authorization Readiness Dossier dated 2026-12-04 is the governing readiness assessment** for this work. Its verdict is **NOT READY FOR AUTHORIZATION OF ANY LIVE TESTING**. This P2 M1 document is a subordinate technical qualification sub-plan; it does not supersede, amend, satisfy, or waive the dossier or the governing F-03 N3 Deployment Qualification Plan.

The dossier's required pre-authorization sequence applies before this sub-plan may be authorized or executed:

1. Explicitly disposition the remaining P1 and P2 findings, or document accepted residual risk with rationale and risk-owner sign-off. This plan does not itself disposition P1 M1/M2, P2 M1/M2, or N1.
2. Obtain the genuinely independent second technical review required by the dossier for P1, P2, and the N1 remediation; record the distinct reviewer identity and verdict. The repository owner's sign-off remains owner approval and does not substitute for that independent review. Existing review records and this plan must not be represented as satisfying this requirement unless the dossier's criterion is demonstrably met.
3. Confirm exact-head CI is green for the final implementation SHAs that will be qualified. The dossier's historical references to PR #67 at `a58cfa2…` predate the later P2 M2 commits. The current PR #67 head recorded when this reconciliation was prepared is `47ed122bd70976575306f937cd2aa07d91eba84a`; re-fetch and verify the actual head and its CI immediately before any future authorization.
4. Link completed P1/P2 evidence packages (policy files, broker code, review records, CI runs, and finding dispositions) in Issue #63 and mark the dossier's prerequisite gates complete. Do not infer closure from implementation or CI alone.
5. Prepare a separate live-test authorization instrument satisfying the governing plan and dossier: disposable account and Region, exact resource inventory, permitted operations, identities, limits, operator, cleanup authority, and confirmation that production identities, data, and keys are excluded.
6. Only after the preceding conditions are satisfied may the owner consider authorizing live Q1 and subsequent qualification runs under the governing plan's evidence and fail/stop rules.

### Relationship of this P2 M1 sub-plan to the governing gates

- The nine M1 scenarios below are supplemental technical test cases for the DynamoDB concurrency/service-semantics question. They are not a substitute for P1/P2 completion, independent review, the broader Q1–Q4 readiness gates, or the separate live-test authorization instrument.
- P2 M1 remains an open finding until its disposition is explicitly recorded in the governing Issue #63 review record. A successful live run, if later authorized, supplies evidence for that disposition; it does not automatically close the finding.
- This sub-plan does not authorize starting M1 tests ahead of the dossier's prerequisite sequence. In particular, the existence of account/Region/resource details under §3 below is necessary but not sufficient.
- P2 M2 bootstrap/principal separation, P1 effective-IAM behavior, trusted-broker boundary validation, bootstrap credential disposition, and Q3/Q4 controls remain separate qualification concerns under the governing plan. They must not be treated as covered by these DynamoDB M1 tests.
- No live IAM simulation, effective-permission evaluation, bootstrap, policy attachment, deployment, or production-adjacent activity is authorized by this sub-plan.

## 1. Objective

Obtain evidence from an explicitly authorized, isolated AWS DynamoDB qualification environment that the existing publication-intent transaction conditions preserve fencing and lifecycle invariants under concurrency, stale reads, transaction conflicts, transient failures, and ambiguous client outcomes.

The broker-side validator performs a strongly consistent read before dispatch. That read is not atomic with the subsequent transaction. The intended safety property is that the transaction's own conditional checks remain authoritative: a state change between validation and transaction execution must cause the stale transaction to fail rather than advance an obsolete state.

This is a qualification of the existing implementation and DynamoDB service semantics. It is not a redesign or a code-remediation task.

## 2. Non-goals and explicit exclusions

This plan does **not** authorize or include:
- Any AWS API call, resource creation, table modification, IAM/policy change, role assumption, credential issuance, bootstrap, deployment, or production enablement.
- Running tests against production, shared, or user data.
- Merging, retargeting, or changing PR #67.
- Reworking publication-intent transaction structure or changing its ConditionCheck/ConditionExpression predicates.
- P2 M2 bootstrap/principal separation qualification, P1 effective-IAM qualification, or publisher/custodian cryptographic-independence qualification. Those remain separate gates.
- Treating DynamoDB Local or LocalStack as equivalent to live DynamoDB without a separately documented and independently supported parity basis.

## 3. Authorization required before execution

Execution is prohibited until **all governing dossier prerequisites above are evidenced as complete** and the owner then provides explicit, written authorization for this specific plan and confirms all of the following. The following environment-specific details do not waive or replace those upstream prerequisites:

1. **AWS account:** account ID and confirmation that it is a dedicated non-production qualification account.
2. **Region:** one explicitly named AWS region.
3. **Resources:** approval to create/use uniquely named, disposable qualification tables; exact table names or naming prefix; key schema and TTL/index settings if required.
4. **Principal:** named qualification role/principal, trust path, session duration, and confirmation that it is not a production publisher, broker, bootstrap, or administrator credential.
5. **Permissions:** approved minimum permissions limited to the named test resources and required DynamoDB transaction/read operations. No wildcard resource scope unless separately justified and approved.
6. **Network and execution location:** approved runner/network path and egress constraints.
7. **Budget and limits:** maximum spend, provisioned/on-demand capacity limits, concurrency ceiling, test duration, and retry ceiling.
8. **Data:** confirmation that only synthetic test records will be used.
9. **Cleanup:** approval to delete only the exact disposable resources created for this run, plus a named owner for cleanup verification.
10. **Stop authority:** explicit stop conditions and confirmation that the owner can revoke authorization at any time.

Authorization must identify the approved plan revision and exact implementation SHA. Approval of this document, PR #67, or earlier code work is not authorization to perform these operations.

## 4. Preconditions and immutable test baseline

Before any authorized run:
- Re-fetch PR #67 and verify it remains open, draft, unmerged, and at the declared head; record the exact SHA actually tested.
- Identify the exact adapter, transaction builder, broker validator, and deterministic test contracts that correspond to that SHA.
- Freeze the test artifact/configuration and record its digest.
- Confirm the isolated tables are empty and owned by this run; never reuse an unknown table.
- Verify no production endpoints, production credentials, or production table ARNs are present in runner configuration.
- Establish a unique run ID and namespace every item with it.
- Capture the table schema, billing mode, region, account, relevant service quotas, and effective test-role identity before execution.
- Confirm test-role permissions are limited to the qualification tables. This is a safety prerequisite, not the P1 effective-IAM acceptance exercise.
- Establish a hard test deadline, bounded worker count, bounded retries, and an abort path.

If any precondition cannot be demonstrated, do not start.

## 5. Test matrix

Each case must record initial state, concurrent actors, operation ordering/barriers, request identifiers, transaction parameters with secrets redacted, AWS request IDs, response/error classification, strongly consistent post-state reads, and invariant assertions.

### M1-T1 — Simultaneous open/open reservation

- Start from one known anchor generation and no current OPEN intent.
- Release two independent `open_intent` requests for different intent IDs against the same expected state at a barrier.
- Expected: exactly one reservation succeeds; the losing request fails with a classified conditional/conflict outcome.
- Verify the anchor generation is unchanged, exactly one current intent is OPEN, the CURRENT pointer identifies the winner, and the fencing counter advances exactly once.
- Repeat with bounded iterations and controlled concurrency.

### M1-T2 — Open racing with commit

- Prepare a valid OPEN intent and a commit candidate.
- Race a second open/reservation against commit of the first intent using synchronized barriers.
- Expected: only a transaction whose full set of conditions matches the current state succeeds; no stale pointer or anchor replacement is accepted.
- Verify anchor, intent, CURRENT pointer, transition version, and fencing token form one internally consistent state.

### M1-T3 — Stale broker-validator read

- Pause a request after its strongly consistent validator read but before transaction submission.
- Advance/replace the relevant state through a separate valid lifecycle operation.
- Resume the paused request with its originally validated expected state.
- Expected: the transaction's own conditions reject the stale request; no anchor or pointer state is advanced by it.
- Capture evidence that the stale read was intentionally held across the intervening state change.

### M1-T4 — Pointer replacement and stale lifecycle requests

- Create and advance a sequence of intents so that CURRENT points to a newer intent.
- Replay delayed requests/proofs tied to the prior intent, prior transition version, or prior fencing token.
- Expected: stale operations fail closed; no superseded intent can become current or advance the anchor.
- Verify all durable records with strongly consistent reads.

### M1-T5 — Conditional failures and cancellation-reason ordering

- Construct controlled transactions where one or more condition checks fail, including mixed conditional and transient failure scenarios where safely reproducible.
- Record the exact cancellation-reason array and its ordering as returned by the service.
- Expected: adapter classification is correct for the observed service response; no failure is misclassified as success or as a retry-safe transient condition when it is not.
- Do not assume cancellation-reason ordering from mocks; assert observed response structure and preserve raw redacted evidence.

### M1-T6 — Throttling, capacity, and transaction-in-progress behavior

- Under approved low capacity and bounded load, exercise throttling/capacity responses and overlapping transaction attempts.
- Exercise `TransactionInProgress` only where a deterministic, supported setup is available.
- Expected: bounded retry/backoff behavior; no unbounded retry storm; no duplicate state transition; unresolved outcomes remain recoverable and fail closed.
- Stop immediately if the approved capacity, cost, or error-rate threshold is exceeded.

### M1-T7 — ClientRequestToken idempotency and expiry boundary

- Submit the same transaction request with the same ClientRequestToken within the service idempotency window; verify duplicate handling and stable outcome.
- Separately test behavior around the 10-minute token validity boundary using a controlled clock/scheduler and explicit elapsed-time evidence.
- Expected: application recovery relies on durable intent/state reads, not on assuming ClientRequestToken remains valid after expiry. No blind replay of an uncertain transaction after expiry.
- Do not make the test's correctness depend solely on a sleep-based timing assumption; record timestamps and request IDs.

### M1-T8 — Response loss and recovery

- For reservation, commit, fence, and abandonment, inject a client-side response-loss/timeout after request submission without altering the DynamoDB service response.
- Recover using the documented durable-read protocol.
- Expected: recovery determines whether the original transition committed; it does not blindly replay a stale transaction; ambiguous or inconsistent state fails closed.
- Verify each lifecycle operation's anchor/intent/CURRENT records after recovery.

### M1-T9 — Delayed stale commits after terminal transitions

- Hold a commit request until after the intent has been fenced, abandoned, or superseded by a replacement intent.
- Release the delayed request.
- Expected: stale commit is rejected by transaction conditions and cannot overwrite the current anchor or pointer.
- Verify the terminal intent and replacement state remain unchanged.

## 6. Cross-case invariants

For every case, assert:
- Anchor generation never decreases and advances only through the expected successful commit.
- At most one intent is the current OPEN intent for the tested anchor state.
- CURRENT pointer, intent status, transition version, and fencing counter agree.
- A stale fencing token, transition version, expected generation, or exact prior anchor value cannot authorize advancement.
- Failed/aborted transactions do not leave partial writes across anchor, intent, and CURRENT records.
- No terminal or superseded intent is revived by a delayed request.
- Recovery is read-driven and fail-closed when durable state is ambiguous.
- No test writes outside its run namespace or approved disposable tables.

## 7. Execution protocol

1. Obtain and record the explicit authorization described in §3.
2. Review and approve the final test harness and least-privilege test-role policy before use.
3. Create only the specifically authorized disposable tables and capture their identifiers.
4. Verify caller identity and table ARNs immediately before each test batch.
5. Run cases in order, beginning with low-concurrency cases; increase concurrency only within the approved ceiling.
6. After each case, perform strongly consistent reads and evaluate invariants before proceeding.
7. Abort on any unexpected state, out-of-scope ARN, principal mismatch, cost/throughput limit, unbounded retry, or possible production interaction.
8. Export redacted logs and request IDs; never capture credentials, session tokens, private keys, or sensitive environment values.
9. Delete only run-created disposable resources if cleanup is authorized; verify deletion and record any cleanup failure.
10. Produce a results report with per-case PASS/FAIL/INCONCLUSIVE, exact SHA, environment identifiers, evidence, deviations, and unresolved risks.

## 8. Evidence and acceptance criteria

The qualification report must include:
- Approved plan revision and authorization record.
- Exact code SHA and test harness digest.
- AWS account/region, table identifiers/schema, and verified caller identity (account and role ARN; redact session-specific secrets).
- Per-case setup, concurrency/barrier method, request IDs, timestamps, observed errors/cancellation reasons, post-state snapshots, and invariant results.
- Cost/capacity telemetry and proof that configured limits were respected.
- Cleanup results.
- Deviations, skipped tests, inconclusive cases, and residual limitations.

**P2 M1 live qualification passes only if** all required cases pass against the authorized live service, all cross-case invariants hold, no unexplained partial state or stale advancement occurs, and the evidence is reviewed and accepted. A skipped, mocked, local-emulator, or inconclusive case is not a live-service pass.

Any unexplained invariant violation is a stop condition and a failing result. Do not modify implementation or transaction predicates in the middle of a run; preserve evidence, stop, and open a separate remediation/review cycle.

## 9. Current status

- P2 M1 finding disposition: **OPEN / not closed by this plan**; live DynamoDB concurrency qualification: **NOT AUTHORIZED**.
- This document: preparation only; **execution not authorized**.
- PR #67: independent code-only remediation; keep open, draft, and unmerged.
- No AWS operation, provisioning, IAM change, credential change, live test, merge, or deployment is authorized by this plan.
