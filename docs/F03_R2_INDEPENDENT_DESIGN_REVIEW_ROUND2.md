# F-03-R2 Independent Design Review, Round 2 (AI reviewer)

**Reviewer:** Claude (Anthropic, model Sonnet 5.5), acting as an independent AI design reviewer at the repository owner's request
**Date:** 2026-11-29
**Subject:** `docs/F03_R2_PUBLICATION_AUTHORITY_CONTRACT.md`, revised contract
**PR:** #58 (draft)
**Commit reviewed:** `c72a82bfa3865b8b8299bcb040109dc02876b5ec` (PR head at review time; descends from `6b73611` and `7cfcc72`)
**Prior review:** `docs/F03_R2_INDEPENDENT_DESIGN_REVIEW.md` (round 1, on this review branch), disposition REQUEST CHANGES, blockers B1-B7

## Disposition: REQUEST SPECIFIC CHANGES (narrow)

The revision is a substantial, good-faith response. Four of the seven blockers are closed or nearly closed at the contract level (B1, B3, B4, B7). B2, B5 and B6 are only partly closed. The revision also introduced one regression (the bootstrap procedure was dropped) and several internal inconsistencies. All remaining items are contract-text fixes; none requires redesign. I recommend approval for implementation planning once items C1-C7 below are resolved.

## Scope and limits

- Document review only, of the revised contract at the commit above. I did not review code, tests, IAM policies or CI.
- This is an AI review. It does not satisfy the contract's own requirement for a named human independent security reviewer (§13), and I do not claim it does.
- I verified by diff and grep (not by memory) that: the prior §7.2 "Bootstrap" section no longer exists; the contract contains no nonce/challenge mechanism and no epoch handling; the evidence-retention period is never given a value; and the round-1 review file the contract cites is not in PR #58's tree.

## Reassessment of the seven blockers

| ID | Round-1 blocker | Status | Summary |
|----|-----------------|--------|---------|
| B1 | Snapshot rollback, staleness, suffix understatement, sink restore | **Closed, with clarifications needed** | Persisted pin, prefix extension, receipt barrier, freshness bound and restore non-reuse are all specified. Barrier semantics, snapshot cadence, wording and epoch handling remain open (C6). |
| B2 | Floor/candidate/staging authority, checkpoint signing | **Partly closed** | Authority now selects candidates from an allowlist and the application cannot write or nominate. The selection rule, invalid-candidate behavior, floor writer and checkpoint-signer domain are undefined (C4). |
| B3 | Anchor deletion, rollback, re-bootstrap | **Mostly closed** | Independent publication record, comparison before every write, deletion/restore controls. Crash window between anchor write and evidence write, pin ordering conflict, and no witness outside the authority's domain (C3). **Regression:** bootstrap procedure removed (C1). |
| B4 | Shared administrative authority | **Closed at contract level** | Separate domains, cross-domain two-person approval, independent alerting. Enforcement mechanism and account topology are unspecified (N-items). |
| B5 | Key trust root, rotation, compromise, revocation | **Partly closed** | Strong lifecycle for custodian keys. It does not cover checkpoint-signer, approver or producer-credential keys, and compromise-time reasoning is exposed to backdating (C5). |
| B6 | Suppression and decision evidence | **Partly closed** | Event classes requiring signed evidence are now listed, including denial and revocation, and the residual-risk acceptance is explicit. How denial/revocation evidence reaches the authority without passing through the application is not specified (C2). |
| B7 | Producer identity binding | **Closed, one contradiction** | Producer, store and authority are in the hashed object and the signed artifacts. This is a hash-chain schema change that §4's own preamble says needs separate review (C7). |

## Blocking items for approval to proceed to implementation planning

### C1. Restore the bootstrap procedure (regression from round 1)

The prior contract had a dedicated bootstrap section: create-only, never overwriting, requiring an independently reviewed initial floor, candidate, audit snapshot, account/table identity and bootstrap authorization. The revision removed it. Bootstrap is now mentioned only as prohibited behavior (§3.2, §7.3). Yet the whole design needs a legitimate first-time path, and §7.3's rollback comparison has no defined starting record without one. Restore the section and specify how the first publication-evidence record and first snapshot pin are created.

### C2. B6 is not yet closed: how decision evidence reaches the authority

§8 requires signed approval, denial, revocation and override evidence and says suppression of cancellation records must be detectable. But a revocation or denial that a compromised application never submits is not visible to the custodian or the authority, and the contract names no path that bypasses the application. Specify:

- **Ingress:** approvers or an independent approval service submit signed decisions directly to the custodian (or the authority), not through the application. Without this, the "detectable" claim for denial/revocation suppression is unsupported.
- **Trust-root ownership:** which administrative domain controls approver trust roots and the approver eligibility/delegation roster. This is not assigned in §3.4 or §9.1.
- **Policy bootstrap:** changes to approver eligibility and policy are themselves signed event classes; define who signs the initial roster so the rule is not circular.
- **Validity as-of time:** evaluate expiry and revocation as of the custodian-recorded acceptance time, not as of "now", and say how that is checked without O(history) re-verification per publication.
- **Enforcement point:** §6.3 says approval-sensitive runtime behavior is "restated here", but it only says such operations "remain fail-closed". Enumerate which operations are approval-sensitive and which component enforces the check, and against what (sink receipt, anchor, suffix bound).

### C3. B3 hardening: write ordering and external witness

- **Crash window.** §7.2 writes the anchor (step 13) and then records evidence (step 14). A crash between them leaves the live anchor one generation ahead of the evidence, which §7.3 treats as `ANCHOR_ROLLBACK_DETECTED`, a false positive that fail-closes. Use write-ahead intent: record the proposed next-anchor digest in the independent record before the conditional write, then complete it after, so recovery can distinguish "completed intent" from a real mismatch.
- **Pin ordering conflict.** §5.2 step 6 advances the pin before the snapshot is used for a decision; §7.2 step 14 advances it after the publication decision. State one ordering and remove the other.
- **Witness.** If both the anchor table and the authority-domain evidence/pin stores are restored together, §7.3 cannot detect it. Append a digest of each publication decision into the custodian's chain (or another third-domain witness) so rollback of the authority domain is detectable across domains. The pin store needs the same restore and deletion protections as the anchor table.

### C4. B2 completion: selection rule and signer domain

- **Selection rule.** "A deterministic, reviewed selection rule" is not given. Define it: ordering, tie-breaking, behavior when several eligible candidates exist at one sequence with different content (treat as a fork and reject), and whether an invalid newer candidate blocks progress or is skipped. A skip rule and a block rule have different denial-of-service and manipulation properties.
- **Floor.** Say who writes floor objects, when the floor advances, and how it binds to the anchor.
- **Checkpoint producer.** The "independently authorized checkpoint producer/approver role" (§7.1) is a fourth identity that does not appear in §3 or §9.1. Assign it to an administrative domain, and say whether checkpoint content is derived from the custodian chain or from application data.
- **Minor inconsistency.** §7.1 calls a bundle reference an "untrusted lookup hint", but the §7 request has no reference field. Remove one or define the other.

### C5. B5 completion: key lifecycle scope and compromise timing

- **Scope.** §9.2 covers custodian keys only. Apply the same trust ceremony, overlap rotation, revocation and drill requirements to checkpoint-signer keys, approver keys and producer credentials.
- **Backdating.** "Distinguishes compromise before/after signing time" relies on signing times the holder of a stolen key can forge. Anchor trust to what the authority itself observed: evidence already accepted into a pinned snapshot before the compromise date remains trusted; unseen evidence signed under the compromised key after the earliest plausible compromise time is not.
- **Specifics.** State permitted algorithms, key custody (HSM/KMS or equivalent, extraction resistance, who may invoke signing) and how revocation records reach the authority with bounded latency.

### C6. B1 clarifications

- **Barrier source and freshness.** §5.3 allows "a signed append receipt **or** signed sink high-water barrier" but does not say who supplies it or make one normative. A barrier replayed from earlier is only a weaker lower bound, so it adds assurance only if it is bound to this request (nonce or request-time challenge) and generated after the request. There is no nonce mechanism in the contract.
- **Snapshot cadence.** State whether `latest` generates a snapshot on demand or serves periodic snapshots. If periodic, a fresh barrier can exceed the snapshot's high-water, producing persistent `AUDIT_REPLICATION_LAG`.
- **Suffix wording.** §5.3 says the suffix uses the current verified snapshot high-water. §5.5 step 10 says "monotonic accepted high-water". Use one definition (the live verified snapshot high-water, after the regression check).
- **Clock.** The age bound compares custodian snapshot time with some clock on the authority. Name that clock and the permitted skew in the contract, not only "specified at deployment".
- **Epoch handling.** §5.4 allows a "new epoch/namespace" after unrecoverable restore, but the pin, snapshot manifest and anchor have no epoch field, and the v3 anchor rule (nondecreasing sequence) plus "no v3 schema changes without separate review" conflict with a sequence restart. Define how a new epoch interacts with the pin and the anchor, or state that it requires a new store ID and a fresh bootstrap under C1.

### C7. B7 follow-through: hash-chain schema change and genesis

§4 says to preserve existing hash-chain rules "unless a separately reviewed schema change is approved." §4.1 puts `store_id`, `authority`, `producer_identity` and credential identity into the hashed object, which is such a change, and the local mirror must then carry sink-computed hashes. Acknowledge it as a schema change requiring its own review, and define genesis: whether existing application audit history is imported into the sink chain or the sink starts a new chain, and how §5.5 step 5 ("begins at sequence 1") applies to that choice.

## Non-blocking ambiguities and recommendations

- **Canonicalization.** "Deterministic and byte-for-byte specified" names no format. Reference a standard (for example RFC 8785 JSON canonicalization or a fixed binary encoding), specify integer ranges, Unicode handling and hash domain separation, and require shared test vectors.
- **Cost and abuse.** Each publication fetches and verifies the full chain from sequence 1 and potentially many signatures. Specify per-caller rate limits, maximum snapshot size and whether verification may start from the pinned prefix.
- **Numeric limits.** Beyond snapshot age and suffix, also set: batch size, `reason` length, and the evidence-retention period (§7.3 requires immutability "for the evidence-retention period" but never gives it).
- **Enforcing two-person approval.** §3.4 and §13 require it but name no technical mechanism. Cloud IAM does not natively express "one approver from each domain". State the mechanism.
- **Account topology.** Require separate cloud accounts for application, authority, custodian and evidence/alerting, and address the organization's management or root account as an implicit administrator over all of them.
- **Authority liveness.** Everything fails closed, so authority or custodian downtime blocks approval-sensitive operations. State the intended availability target and how integrity-preserving break-glass differs from availability break-glass.
- **Deployment proportionality.** The acceptance criteria assume distinct operator groups, a named risk owner and a named independent reviewer. If this project is maintained by a single person or small team, those cannot be met as written. The contract should state its target deployment context, or define an explicitly lower-assurance profile rather than leave criteria that can never be satisfied.
- **Review traceability.** The contract cites the round-1 review file at commit `6f82efd`, but that file exists only on the review branch and is not an ancestor of PR #58's head. Either carry the review documents into the PR's tree or cite them by branch and commit explicitly.

## Items I consider resolved

- Atomic-batch-only appends; per-event fallback removed (§4.2).
- Idempotency keys scoped to store, producer and transition identity, with a defined stable transition identity (§4.2).
- `RECONCILIATION_REQUIRED` is fail-closed (§4.4, §6.3).
- Single enforced append choke point with a repository guard test (§4.4).
- Request IDs scoped to store and caller; `reason` bounded and sanitized (§4.2).
- Alert destinations independent of the application and authority control planes (§§3.4, 10).
- Stable error taxonomy for staleness, regression, fork, rollback and evidence mismatch (§6.2).
- Acceptance criteria now require signed risk-owner acceptance, numeric policy values, key drills, and an independent human reviewer, and explicitly state that an AI review does not close the finding (§13).

## Recommended path

Fix C1-C7 in one short revision, add the matching tests to §12 (write-ahead crash recovery, nonce-bound barrier, bootstrap create-only, denial/revocation ingress, candidate-selection fork cases, key-lifecycle drills for every signing key class), and resubmit. The architecture does not need to change.
