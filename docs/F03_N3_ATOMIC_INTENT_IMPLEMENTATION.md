# F-03 N3 Atomic Publication Intent Fencing

## Scope

This branch implements the narrow publication-intent lifecycle adapter against DynamoDB. It does not deploy AWS resources and does not replace the independent publisher/custodian cryptographic authorities.

## Transaction invariants

- One current intent is represented by the `(store_id, CURRENT)` pointer item.
- Each intent ID is permanently unique within a store. Intent rows are not deleted.
- Reservation atomically writes the OPEN intent and CURRENT pointer, while checking the exact existing anchor generation and anchor JSON bytes.
- Commit atomically advances the anchor and changes both intent and CURRENT to COMMITTED. The transaction condition requires the exact expected generation and prior anchor bytes, OPEN status, transition version, and current intent ID.
- Fence atomically changes the intent and CURRENT from OPEN to FENCED, increments the fencing counter, and records the new fenced token.
- Abandonment is permitted only from FENCED and requires a second transition proof verified by both verifier roles. The terminal state preserves the fence counter.
- A later intent increments the retained counter. Tokens are never reset when the pointer is overwritten.
- Delayed commit attempts require the intent still be OPEN and CURRENT still name that intent. After fence/abandon/replacement, the conditional transaction cannot succeed.

## Transition proof envelope

Proof claims are checked by the adapter before transaction construction:
`action`, `store_id`, `intent_id`, `expected_generation`, `transition_version`, `fencing_token`, SHA-256 hashes of the exact expected/proposed anchor JSON, `issued_at`, and `nonce`.

The injected publisher verifier validates the publisher signature. The separate custodian verifier validates its independent signed receipt/quorum. The adapter rejects identical verifier objects, invalid claim scope, malformed freshness fields, future proofs, and proofs older than 60 seconds. Proof identity is the SHA-256 of the canonical proof object; the exact proof is retained in transition rows for recovery and idempotent replay.

**Deployment dependency:** this repository does not yet configure actual publisher/custodian public keys, custody, quorum, or receipt validation. Runtime constructors must inject those independently trusted verifiers. The configured default store intentionally cannot advance without them.

## Recovery from ambiguous transaction outcomes

DynamoDB `ClientRequestToken` is used only as a short-lived duplicate-request guard (10-minute idempotency window). It is not the durable operation identity and the adapter does not automatically retry a transaction after an uncertain response.

The durable operation identity is the store-scoped intent ID and its persisted request fields. A repeated `open_intent` call first performs strongly consistent reads of the intent and CURRENT pointer. It returns the original reservation only when the exact request fields match and both records still establish the same OPEN reservation. A terminal, fenced, superseded, or mismatched intent ID fails closed; it is never reopened or assigned a new token.

For every lifecycle operation, callers must reconcile authoritative state before initiating another attempt. If the state cannot establish the outcome, the caller must stop and fail closed rather than blindly replaying a transaction. Conditional database writes remain the final concurrency guard if an operation is retried after the request-token window.

When a transaction response is uncertain, the adapter uses strongly consistent reads to reconcile:
- OPEN reservation: intent and CURRENT must identify the exact reservation, both remain OPEN, and the pointer fencing counter must equal the intent's allocated token. A concurrently fenced reservation is not returned as a successful open result.
- COMMITTED: intent has the exact proof hash and anchor has the proposed generation and exact proposed JSON.
- FENCED/ABANDONED: both intent and CURRENT must show the expected terminal state and proof hash.

If reconciliation cannot establish the completed transition, the adapter fails closed. A still-OPEN intent remains blocking until an explicit witnessed fence/abandon process completes. No automatic abandonment or rollback is performed.

## Cryptographic trust-separation boundary

Rejecting identical publisher and custodian verifier callback objects prevents one trivial configuration error; it does **not** prove independent cryptographic authority. Production integration must establish distinct publisher and custodian key material, independently controlled trust roots or authorization paths, separate custody/rotation/revocation procedures, and validation that the configured verifier identities map to those distinct authorities. The implementation cannot infer this independence from Python object identity. Record configuration evidence without exposing private key material.

## IAM boundary

The publisher runtime must have the managed policy in `publication-intent-runtime-policy.yaml` attached. It permits reads and `TransactWriteItems`, and explicitly denies direct Put/Update/Delete/BatchWrite operations on both tables. Genesis bootstrap must use a separate, tightly controlled principal; it is not permitted by this runtime policy.

This policy is a template only; it has not been deployed or tested against an AWS account. The deployment stage must validate the effective IAM permissions, table/account/Region alignment, transaction permissions, and the bootstrap-role separation.

## Deterministic tests

`tests/test_publication_intent_transactions.py` models serialized conditional transactions, response loss before/after transaction commit, and the lifecycle race. It is a unit-level transaction model, not a substitute for DynamoDB integration qualification.

Covered adversarial cases include:
- commit-vs-fence race, exactly one terminal transition;
- delayed commit after abandon and replacement intent;
- exact anchor payload mismatch with unchanged generation;
- proof action/scope and freshness rejection;
- custodian rejection;
- response loss/reconciliation for open, commit, fence, and abandon;
- concurrent distinct-intent reservation race with exactly one winner;
- repeated open recovery using the durable intent identity without a second transaction, including after the DynamoDB request-token window;
- fail-closed repeated open when the existing intent is no longer OPEN;
- rejection of proof fencing-token and transition-version mismatches;
- static verification that the runtime policy template denies direct row mutations on both tables;
- replay idempotency and conflicting replay;
- fencing counter/token progression across fence and abandon;
- direct `DynamoDBAnchorStore.advance()` integration through the reservation proof factory.

## Remaining qualification gates

- Independent adversarial review is required, including delayed writes, transaction cancellation semantics, uncertain outcomes, token ABA, and IAM bypass.
- AWS integration qualification is required against real DynamoDB transactions and the effective runtime/bootstrap roles.
- Cryptographic verifier/custodian configuration and key-custody evidence remain external integration requirements; distinct callback objects alone do not establish cryptographic independence.
