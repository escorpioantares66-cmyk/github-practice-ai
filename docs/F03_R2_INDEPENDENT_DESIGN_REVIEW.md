# F-03-R2 Independent Design Review (AI reviewer)

**Reviewer:** Claude (Anthropic, model Sonnet 5.5), acting as an independent AI design reviewer at the repository owner's request
**Date:** 2026-11-29
**Subject:** `docs/F03_R2_PUBLICATION_AUTHORITY_CONTRACT.md`
**PR:** #58 (draft, base `security/approval-f01-f02-remediation`, head `f03-anchor-advancement-hardening`)
**Commit reviewed:** `7cfcc72d296329c2990d7cb27f68e93444f774d7` (matches the PR head at review time)

## Disposition: REQUEST CHANGES

The architecture is sound: a separately administered authority, a sink-assigned hash chain, signed receipts and manifests, and a mandatory conditional write. Seven gaps (B1-B7) should be closed before the architecture is approved. None requires abandoning the design.

## Scope and limits of this review

- This is a document review of the contract at the commit above. I did **not** review the implementation, tests, IAM policies, CI results or the PR diff. Findings about the contract's claims are not findings about the code.
- I was not given the v3 validation rules, the checkpoint envelope format, or the existing runtime fail-closed policy that §6.4 defers to. Where those matter I say so.
- This is an AI review. It does not satisfy the "independent security review accepts the evidence" criterion in §13, and it does not replace human review of IAM, retention and key management.

## Answers to the ten review questions (§15)

### Q1. Is the audit custodian sufficiently independent?  *Partial*

The three roles (application, authority, custodian) are separated in §3. But §3.4 assigns one "independent administrator" control of publication-service deployment, role trust, authorization policy **and** audit-custodian administration. One party can therefore change the pinned verification keys and the retained evidence together, which weakens the separation the design depends on. See **B4**.

### Q2. Is synchronous durable append correctly integrated with every lifecycle transition?  *Mostly*

The ordering in §4.4 is correct, including the lost-response and local-mirror-failure cases. Gaps:

- The "reconciliation-required" state does not say whether approval-sensitive use is blocked while in it. It must be explicitly fail-closed.
- "The implementation must audit every lifecycle event writer" is a review instruction, not an enforcement mechanism. Require a single append choke point and a test that fails if any writer reaches completion without a sink receipt.

### Q3. Do receipts, idempotency and sink-assigned sequences prevent gaps, forks and ambiguous duplicates?  *Mostly*

Contiguous sequencing, idempotency-key conflict rejection and signed receipts are well specified. Gaps:

- §4.2 permits a non-atomic batch fallback ("per-event durable outcomes"). Require atomic batches, or single-event appends.
- Sink restore, failover or backup-recovery is not covered. A sink restored to an earlier state could reissue sequence numbers with different events, producing a fork that previously issued receipts would contradict. See **B1**.
- "Stable transition identity" (the idempotency-key input) is not defined.

### Q4. Do the signed manifest and full-chain verification establish completeness through the high-water mark?  *Internally yes; relative to "latest", no*

Full-chain verification plus a signed manifest proves the snapshot is self-consistent and signed by the custodian. It cannot prove the snapshot is the most recent one. See **B1**. Also:

- Producer identity may live in a "signed ingestion envelope or immutable ingestion metadata" (§4.1), outside the event hash. Bind producer identity, store ID and authority into the hash or the signed manifest, and drop the "or". See **B7**.
- Confirm the hashed canonical object includes `seq`, `store_id` and `authority`, so events cannot be spliced across stores.

### Q5. Are snapshot/suffix semantics safe under concurrent appends?  *No, as written*

The unanchored suffix is computed from the snapshot's high-water mark (§5.2 step 8, §5.3). A stale snapshot reports a lower high-water mark, so it **understates** the suffix and makes a stale anchor look fresh. The contract has no monotonic high-water pinning, no prefix-consistency check between successive snapshots, no requirement that `snapshots/latest` be linearizable with respect to acknowledged appends, and no freshness bound. See **B1**. Numeric suffix and freshness values are also unspecified.

### Q6. Is suppression by a compromised application accurately bounded and controlled?  *Accurately stated, weakly controlled*

§8 is candid and correctly separates integrity, completeness of accepted events, authenticity and completeness of business actions. The weakness is that "gate transitions on sink acknowledgement" is enforced by the application, which is the party assumed compromised. Against the stated threat it guards against bugs, not an adversary. The real control is signed approver evidence, but the contract does not list which event classes require it, who the approvers are, or how receipts bind to scope and decision. Suppression of **denial or revocation** events is not addressed and is worse than suppression of approvals. See **B6**.

### Q7. Can the authority verify all checkpoint and approval evidence without reading application-writable files?  *Yes for audit evidence; unclear for checkpoints*

§5.2 is explicit that the authority uses a pure verifier over the fetched snapshot. But the contract does not say who writes the S3 floor/candidate objects or the optional "prepared publication bundle" in staging (§7). If the application writes them, the application is effectively selecting the candidate, contradicting §3.1. The snapshot check limits this to genuine chain checkpoints, but an application could still choose a valid-but-old candidate to keep advancement lagging within the suffix limit. See **B2**. The contract also does not state who signs the checkpoint envelope.

### Q8. Are IAM separation, retention, key rotation, monitoring and recovery enforceable and testable?  *Partly*

- Key rotation is one sentence (§4.3). There is no custodian-key compromise or revocation procedure and no rotation drill. See **B5**.
- Break-glass is named but not defined.
- Alert destinations are not required to be independent of the application and authority control planes.
- Deleting the anchor row or restoring the table to an earlier point in time is not addressed (§7.2 forbids overwriting existing rows but not re-bootstrapping after deletion). See **B3**.
- Section 12 tests direct PutItem denial but not these paths.

### Q9. Does any race, replay, rollback, confused-deputy or fail-open path remain?  *Yes*

- **Snapshot rollback or staleness** (B1).
- **Anchor rollback**: delete-and-bootstrap, or point-in-time restore of the anchor table (B3).
- **Confused deputy** via the optional bundle reference: the authority holds broader S3 read access than the caller, so the reference must be constrained to an allowlisted prefix or removed (B2).
- **Request-ID scope**: idempotency is keyed on `request_id` alone; scope it to store and caller identity.
- **Fail-open dependency**: §6.4 defers approval-sensitive behavior to "existing runtime policy", which this contract does not restate and which I did not review.
- **Free-text `reason`**: bound and sanitize it before it enters evidence logs.

### Q10. Are the acceptance criteria sufficient to close F-03-R2?  *No*

§13 is strong on implementation and qualification but omits the criteria listed under "Additions to §12/§13" below, including explicit risk-owner acceptance of the residual "fully compromised application can suppress events" limitation.

## Blocking changes

| ID | Change |
|----|--------|
| **B1** | Authority persists the last accepted snapshot ID, high-water sequence and hash; rejects regression; requires each new snapshot to be a prefix-consistent extension of the last; requires `latest` to include every acknowledged append; enforces a snapshot-age bound. Optionally accept a caller-supplied receipt sequence as a lower bound the snapshot must meet (it can only make the check stricter). Cover sink restore/failover so sequence numbers cannot be reissued. |
| **B2** | Define who writes the floor, candidate and any staging bundle, and how the candidate is selected. Preferably the authority derives or discovers the candidate itself; otherwise constrain the reference to an allowlisted location written only by an authorized identity. State who signs the checkpoint envelope. |
| **B3** | Detect anchor rollback: the authority compares the live anchor against its independent publication-evidence log before every advancement (alert and fail closed on mismatch). Add deletion protection and restore controls for the anchor table, and state that deleted-row re-bootstrap is not permitted outside break-glass. |
| **B4** | Separate administration of the publication authority from administration of the audit custodian, or require two-person approval across the two for key, trust-policy and retention changes. |
| **B5** | Specify the trust root for the pinned custodian keys, rotation, compromise and revocation procedures, and how verification keys are retained for the evidence period. Include a drill. |
| **B6** | List the event classes that require independently verifiable signed approver evidence; address suppression of denial/revocation events; state plainly that application-side sink gating is not a control against a fully compromised application; require signed risk-owner acceptance of that residual. |
| **B7** | Bind producer identity, store ID and authority into the event hash or the signed manifest. Remove the "envelope or metadata" alternative. |

## Non-blocking recommendations

- Require atomic batch acceptance (or single-event append) and remove the per-event reconciliation fallback.
- Define "reconciliation-required" as fail-closed for approval-sensitive use.
- Specify numeric values for maximum unanchored suffix and snapshot freshness, and the clock source used.
- Define "stable transition identity" for idempotency keys.
- Scope `request_id` to store and caller identity; bound and sanitize `reason`.
- Require alert destinations independent of the application and authority control planes.
- Restate the "existing runtime policy" that §6.4 relies on, or link to its reviewed version.
- Add an enforced inventory of lifecycle event writers (single choke point plus a guard test).

## Additions to §12 (tests) and §13 (acceptance)

Tests:

- Older-but-validly-signed snapshot is rejected after a newer one was accepted; non-prefix-consistent snapshots rejected.
- Stale snapshot cannot be used to understate the unanchored suffix.
- Sink restore/failover cannot reissue an existing sequence number with different content.
- Anchor row deleted or table restored to an earlier point is detected before any advancement.
- Custodian key compromise, rotation and revocation drill; break-glass drill.
- Concurrent appends with linearizability checks against acknowledged receipts.
- Candidate/staging write by the application identity is denied (or proven irrelevant).
- Guard test failing if a lifecycle writer bypasses the sink.

Acceptance criteria:

- Evidence of separate administration for authority and custodian.
- Numeric suffix/freshness policy approved and recorded.
- Retention periods for receipts, manifests and publication evidence defined.
- Signed risk-owner acceptance of the residual application-suppression limitation (or adoption of the stronger design in §8).
- Independent security reviewer is identified and independent of the authors of this contract.

## Summary

Approve the shape, not yet the contract. Resolve B1-B7, add the tests above, and resubmit. The highest-priority item is B1: as written, a stale or rolled-back snapshot can make the suffix policy pass when it should not.
