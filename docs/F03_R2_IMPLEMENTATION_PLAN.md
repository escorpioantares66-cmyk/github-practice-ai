# F-03-R2 Implementation Plan — Repository-Grounded

**Status:** WP1 accepted. WP2 reference implementation is provisionally complete against its code-head CI; skip audit is open. WP3 contract and adversarial test design are recorded; implementation not started. Production qualification remains out of scope.  
**Contract:** `docs/F03_R2_PUBLICATION_AUTHORITY_CONTRACT.md`, commit `9e591b3a66a3d090c8bd5866fe94ea497c42b7d1`.  
**Baseline:** `f1aa8f39792ac98bbaaa9847b40b81113c637d12`.  
**Working PR:** #58, branch `f03-anchor-advancement-hardening`; keep draft and unmerged.

## Repository findings

The repository is Python (>=3.9), pytest, Ruff, with package `stage2_sdk_ai` and tests under `tests/`. CI uses `.github/workflows/ci-hardened.yml` for PRs targeting `main` or `security/approval-f01-f02-remediation`, tests on Python 3.11–3.14, runs Ruff, full pytest, and coverage (80% minimum).

Relevant existing components:
- `stage2_sdk_ai/approval.py`: main approval audit JSONL; legacy prefix, chained events, canonicalization, validation, append locking/fsync and checkpoint helpers. Its current canonicalizer uses Python JSON sort order; do not change local log format in WP1.
- `stage2_sdk_ai/sandbox_approval.py`: sandbox approval lifecycle, local hash-chain JSONL and Ed25519 signed claims; its canonicalization is separate and ASCII escaped. Preserve this format and behavior.
- `stage2_sdk_ai/audit_checkpoint_integrity.py`: current checkpoint envelope parser/validator and local audit verifier. This is not the independent custodian schema.
- `stage2_sdk_ai/audit_checkpoint_store.py`: optional read-only S3 checkpoint retrieval and local export; no independent append service.
- `stage2_sdk_ai/external_monotonic_anchor.py`: schema-v3 floor/candidate validation rules.
- `stage2_sdk_ai/dynamodb_monotonic_anchor.py`: DynamoDB conditional persistence wrapper; SDK condition is not a direct-write security boundary.
- Existing tests: `tests/test_audit_checkpoint_integrity.py`, `tests/test_audit_checkpoint_store.py`, `tests/test_external_monotonic_anchor.py`, `tests/test_dynamodb_monotonic_anchor.py`, `tests/test_sandbox_approval_authority.py`, plus approval lifecycle and race tests.

## Work packages

| WP | Scope / target files | Test-first acceptance | Exit / dependency |
|---|---|---|---|
| **1. Audit event schema and canonicalization** | New `stage2_sdk_ai/publication_audit_schema.py`; new `tests/test_publication_audit_schema.py`. No changes to existing audit formats. | Canonical bytes: UTF-8, compact JSON, RFC 8785 UTF-16 key order, NFC strings, duplicate-key rejection, safe integers, floats rejected, bounded size/depth. Exact v1 event schema; store/authority binding; domain-separated event digest; negative vectors. | Accepted (reference library); existing formats untouched. |
| **2. Custodian append protocol** | `stage2_sdk_ai/custodian_append_protocol.py`; `tests/test_custodian_append_protocol.py`; contract. | Authentication/authorization callbacks; sink-owned sequence/hash; bounded atomic batch; producer/key-bound idempotency; exact complete-batch replay; signed reference receipt; conflict rejection; append concurrency. | Provisional reference completion at code SHA `cc111af`; CI green; two skips remain unaudited. No external deployment. |
| **3. Barrier, snapshot and status foundations** | Contract/test design: `docs/WP3_BARRIER_SNAPSHOT_STATUS_INDEX_CONTRACT.md`. Proposed modules: `stage2_sdk_ai/barrier_snapshot_protocol.py`, `stage2_sdk_ai/status_index_protocol.py`; focused tests. | Request/action/store/authority/nonce binding; custodian barrier linearization; snapshot reaches barrier/receipt lower bound; signed manifest; complete chain; monotonic accepted-prefix pin/CAS; freshness and trusted-clock health; deterministic status derivation, source completeness and barrier/index consistency; rollback/fork/stale fail-closed. | Contract and adversarial test design committed. Test-first implementation is next. Reference-only; no production persistence/time/custody claims. |
| **4. Publication authority and intent fencing** | New authority orchestrator/ports; reuse validation from `external_monotonic_anchor.py` and adapter from `dynamodb_monotonic_anchor.py` only after verifying interface suitability. | Authority-selected sources; deterministic candidate/floor; intent guard and anchor CAS in one transaction; custodian OPEN/APPLIED/ABANDONED state; crash recovery and abandon-vs-delayed-writer races. | Depends on WP1–3. Mock tests first; AWS qualification later. |
| **5. Decision ingress, roster and revocation** | New decision/governance protocol and status index; retain existing approval APIs until a migration plan is reviewed. | Direct custodian ingress; signed decisions/roster; historical vs current-use validity; revocation through action barrier; expiry at effect; replay and delegation policy. | Depends on WP1–3; action integration depends on WP6. |
| **6. Target-side quorum and independent action executor** | New adapters and executor boundary; do not place enforcement only in application code. | Per-domain signature quorum; coordinator has no target write credentials; exact digest; action-bound ≤60s barrier; trusted clock; deny-only emergency path; fail-closed. | Depends on WP3–5. |
| **7. Qualification, recovery and evidence** | Integration tests, adversarial tests, evidence docs/runbooks; no live AWS until separate approval. | Contract tests; restore/failover, race, revocation, key lifecycle, account boundary and evidence-copy drills. CI evidence and independent human review. | Depends on prior WPs. Gate 3 required before production. |

## WP1 confirmed scope

Implement only a standalone canonical JSON and v1 event-validation library with test vectors. Do **not** wire it into existing approval lifecycle/audit files, migrate history, add signing/receipt/snapshot APIs, or touch AWS/IAM. The test contract is added before the implementation. This avoids a format migration being hidden inside foundational primitives.

### WP1 event envelope

Exact fields: `schema_version`, `store_id`, `authority`, `seq`, `previous_hash`, `producer_identity`, `producer_key_id`, `event_time`, `action`, `approval_id`, `actor`, `scope_sha256`, `details`, `hash`.

The schema restricts JSON to null/bool/string/list/object and safe integers; floating-point values are rejected to avoid cross-runtime ambiguity. Strings and keys must be NFC. Object-key ordering is UTF-16 code units. Duplicate keys, unpaired surrogates, unknown/missing event fields, non-lowercase/non-64-hex hashes, cross-store/authority events, and invalid sequence/time are rejected. Event content hash is SHA-256 over the canonical event excluding `hash`, prefixed by the event-purpose domain label.

This is a new publication-audit schema, not an upgrade to existing local JSONL schemas. Its exact event semantics and additional details payloads remain subject to the separate event-schema review gate in the contract.

## Progress / evidence

1. Test contract commit: `b6bf6bbaf45bddc4fbe891e0515f0d18ef236aa6`.
2. Initial module commit: `bd56038746f65a28918c7b7684512b0adca7a27b`.
3. Constant-time digest comparison correction: `f36c708d54fcfb25a531ee19b07dcae020b4e5c7`.
4. Test fixture correction: `1491c538b390267ec0ab0bf0bee87ad22294f66e`.
5. WP1 acceptance evidence is recorded in the prior CI qualification; this plan's earlier unverified note is superseded.

## Safety / boundaries

PR #58 remains draft/unmerged. No existing audit format was migrated or modified. No AWS resources, IAM, deployments, live data, or production state changed. No live external custodian, signatures, key custody, barriers, or anchor publication are implemented by WP1.


## WP2 progress

- Contract: `docs/WP2_CUSTODIAN_APPEND_PROTOCOL_CONTRACT.md`; test-first scope and API recorded.
- New isolated module: `stage2_sdk_ai/custodian_append_protocol.py`.
- New adversarial tests: `tests/test_custodian_append_protocol.py`.
- Reference model: authentication and authorization callbacks; producer/key identity sourced from principal; caller cannot set sink-owned fields; bounded atomic batch; contiguous sequence/hash chain; producer-key-bound idempotency; exact complete-batch replay; Ed25519 signed receipt; serialized concurrent appends.
- In-memory backend only; its receipt outcome is explicitly `atomic_commit_reference`, not a durability attestation.
- Found and corrected a replay bug during adversarial review: a retry of only one member of a previously accepted multi-event batch must not return the original batch receipt. Replay now requires the exact original ordered key/transition lists and producer credential key identity.
- No integration with existing lifecycle writers, no production storage, no AWS/IAM, no deployment, and no migration.
- CI qualification of the latest WP2 head is pending.


### WP2 verification — reference implementation

- Latest WP2 code/test head: `cc111af10aae9f3a72ab7a537fc249624068edc5`.
- Hardened CI run `46240716799`: **success** at that exact SHA. Linux independent checkpoint workflow: **success** at the same SHA.
- Full suite: **597 passed, 2 skipped**.
- Coverage: **89% total**; append-protocol module **89%**; append-protocol tests **98%**.
- Ruff strict, dependency vulnerability audit, focused approval recovery tests, wheel/sdist build, twine checks, `gh-ai --check`, and read-only storage/retention audit all passed.
- Replay finding fixed: backend now receives prepared idempotency fingerprints before entering its atomic/serialized operation; exact full-batch replay is order-bound, and producer credential/key identity is included in the fingerprint.
- WP2 exit: reference protocol tests are green; production durability, network authentication, independent key custody, external service deployment, and multi-process transaction qualification remain explicitly unqualified.


## WP3 design checkpoint

- Contract and adversarial test design: `docs/WP3_BARRIER_SNAPSHOT_STATUS_INDEX_CONTRACT.md`.
- Core separation: signed barriers/snapshots/indexes prove request binding, completeness, continuity and freshness separately; signatures alone are not freshness/completeness.
- Proposed test-first sequence: barrier issuer/verifier and high-water race tests; immutable manifest/snapshot chain and accepted-prefix pin tests; deterministic status reducer/index signing and action-barrier consistency tests.
- No WP3 code has been written yet. The next implementation step is focused tests first, followed by isolated reference modules and exact-head CI.
- WP3 reference models cannot claim production linearizability, durable pin storage, independent custodian administration, trusted time or executor enforcement.

## WP2 skipped-test audit — open release gate

CI run `46240716799` at implementation code SHA `cc111af10aae9f3a72ab7a537fc249624068edc5` reported **597 passed, 2 skipped**. The exact test node IDs and skip reasons are not yet verified; do not infer them.

Actions tracked:
1. Retrieve exact node IDs and reasons (use CI output with skip reasons enabled, such as pytest `-rs`, or source/runner inspection).
2. Identify each skip's trigger and classify security relevance / optionality.
3. For required or security-relevant coverage, make CI execute it or approve a replacement and verify the exact-head run.
4. For legitimate conditional skips, document condition and safety rationale, with reason visible in CI.
5. Attach exact run and SHA evidence for final disposition.

**Release gate:** F-03 cannot receive final security acceptance while either skip is unexplained or required security coverage is not executed. Owner: implementation maintainer; independent reviewer verifies closure. WP3 may proceed, but must not silently close or drop this item.
