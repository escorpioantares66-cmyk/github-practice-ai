# WP2 — Custodian Append Protocol Contract

**Status:** Test-first implementation contract; isolated reference implementation only.
**Parent:** F-03-R2 publication authority contract §4.1–4.4.
**Baseline:** `2c6ae76942e9e44c5ab593171d766418e31e1625`.
**Scope:** New protocol module and tests. No integration into lifecycle writers, no deployment, no AWS/IAM, no migration.

## Trust and API boundary
The custodian accepts an append request for a configured store and authority. It authenticates the supplied transport credential through an injected authenticator and obtains producer identity and credential/key ID from that authenticated principal. An injected authorizer grants access to the store, authority, and submitted event classes. Caller-provided producer identity, key ID, sequence, previous hash, event time, hash, or receipt fields are prohibited; these values are sink-controlled.

Each event submission includes a stable transition ID, idempotency key, and body limited to schema version, store ID, authority, action, approval ID, actor, scope digest, and details. Store/authority values must match the request. Event time is assigned by the custodian's trusted clock.

## Atomic append and chain rules
- Limit batch size and validate every event before any commit.
- Serialize append operations per store.
- Assign contiguous one-based sequence numbers; first event's previous hash is 64 zeroes.
- Compute event hash using WP1 canonicalization and its event-purpose domain.
- Commit the complete batch, event records, and idempotency index in one backend transaction. A backend must not report success without durable atomic commit; the in-memory backend supplied here is a reference/test backend and is not production durability.
- A failure at any point before commit leaves store head, records, and idempotency index unchanged.
- Reject duplicate transition IDs/idempotency keys within a batch, malformed keys, invalid schema/body, cross-store/authority submissions, and oversized batches.

## Idempotency
An idempotency key is scoped to store, authenticated producer identity and credential/key identity, and transition identity. Exact retry of the complete original batch (same ordered keys, transition IDs, producer/key identity, and canonical bodies) returns the original receipt and does not append again. Key reuse with changed body, transition, producer, or credential/key identity is a security conflict. Partial, reordered, or mixed replay/new batches are rejected; callers retry the original complete batch or submit a new operation. Prepared idempotency metadata must be available to the serialized backend before replay checks begin.

## Receipt
A signed Ed25519 receipt binds schema version, signing-key ID, store, authority, producer identity and credential/key ID, accepted sequence range, event count, previous/head hashes, canonical batch digest, idempotency keys, transition IDs, trusted commit timestamp, atomic commit outcome, and receipt ID. The signature is over WP1 canonical receipt claims prefixed by the receipt domain. The reference backend emits `atomic_commit_reference`, which asserts only the in-memory atomic operation and is not a durability attestation. A production backend may emit `durable_atomic_commit` only after its independently qualified durable transaction commits; this reference verifier does not accept that production claim. Receipts are returned only after backend commit. Receipt verification checks exact wrapper/claim schema, trusted key ID, signature, and optionally expected store/authority.

## Reference API
- `Principal(producer_identity, producer_key_id)`
- `EventSubmission(transition_id, idempotency_key, body)`
- `InMemoryCustodianStore` (test/reference only; atomic lock-protected transaction)
- `CustodianAppendProtocol(store, authenticate, authorize, signer, clock, max_batch_size)`
- `append(store_id, authority, submissions, credential) -> signed receipt`
- `verify_receipt(receipt, trusted_public_keys, expected_store_id?, expected_authority?)`

## Adversarial acceptance cases
Authentication failure; unauthorized store/event class; identity spoofing; reserved sink-owned field injection; malformed/duplicate keys; invalid body; invalid batch size; exact replay; conflicting replay; cross-producer replay; mixed replay/new batch; atomic injected commit failure; hash-chain continuity; first append genesis hash; concurrent writers; receipt tampering; untrusted key ID; invalid signature; wrong store/authority; receipt only after successful commit.

## Explicit limitations
This reference implementation is not a network API, production database, independently administered service, hardware-backed key custody, immutable retention, trusted clock service, or multi-process/multi-region transaction proof. Production implementation must supply a durable transactional backend and independently qualify its atomicity, identity, and signing boundary.
