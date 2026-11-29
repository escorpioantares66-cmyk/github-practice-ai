# F-03-R2 Independent Design Review, Round 4: focused delta review (AI reviewer)

**Reviewer:** Claude (Anthropic, model Sonnet 5.5), acting as an independent AI design reviewer at the repository owner's request
**Date:** 2026-11-29
**Subject:** `docs/F03_R2_PUBLICATION_AUTHORITY_CONTRACT.md`
**PR:** #58 (draft, open)
**Final commit reviewed:** `aadd6cfc746fd4f3b2e7b89a7131cc4c7decce91`
**Contract blob:** `a68b4511a5494fe93eb5cd158b49f0dec66bbde3`
**Review request:** PR #58 comment `7250172468` (requested as "7250172"; the full ID is 7250172468)
**Prior reviews on this branch:** round 1 `..._REVIEW.md`, round 2 `..._ROUND2.md`, round 3 `..._ROUND3.md`. See `git log` for the exact commit of this file.

## Disposition: CONDITIONAL

- **Closed:** P1 (historical vs current-use validity), P2 (at contract level), P5 (gate order).
- **Closed in intent, with residual defects:** P3 (trust-domain consistency), P4 (pending-intent lifecycle), P6 (superseded wording).
- **Recommendation:** the planning gate (§17.6, gate 1) may proceed. I recommend the implementation-start gate (§17.6, gate 2) **not** be declared satisfied until R1-R4 below are fixed. R5-R7 are planning inputs and can close alongside them.

The revision is a careful response and I found no problem requiring redesign. Two defects are security-relevant: a race between abandoning an intent and a delayed anchor write (R1), and the privilege concentrated in the Quorum Enforcement Service (R2).

## Scope and verification

- Focused delta review against the exact commit above, as requested. Not a full architecture re-review. I did not review code, tests, IAM policies or CI.
- I confirmed that the PR head is `aadd6cf`, that the blob at that commit is `a68b4511...`, and that the latest commit is +17/-1 as stated.
- The latest commit sits on `2c40bcb` (about +104 lines). Measured from the round-3 contract (`e8aca86`), the cumulative change is +121/-1, in only two hunks: a 16-line addition to §15 and the replacement of §16.10 plus new §17. **The body, §3.4, §9.1 and §12 were not edited.** The review below covers the cumulative change, since P1-P6 depend on both commits.
- I read §15, §16.10 and all of §17 in full, and re-read the unchanged sections where they interact with the new text. I checked specific claims by search against the final file.
- This is an AI review. It is advisory and does not satisfy the contract's named human independent-reviewer gate (§16.10, §17.6), and I do not claim it does.

## Reassessment of P1-P6

| ID | Condition | Status | Summary |
|----|-----------|--------|---------|
| P1 | Historical vs current-use validity | **Closed, one residual** | §17.1 separates the two evaluations correctly. Revocation latency windows differ (barrier 5 min vs revocation bound 60 s); stale test text remains (R4, R6). |
| P2 | Independent enforcement or explicit residual | **Closed at contract level** | §17.2 requires a named enforcer per operation or a signed risk-owner record. The enforcement map is a deliverable not yet written, and the enforcer is missing from the identity matrix (R3). |
| P3 | Trust-domain and witness consistency | **Mostly closed** | Separate witness chain; authority no longer writes either chain; identity matrix added. QES concentration, missing identities, unreconciled domain counts, undefined chain assignment (R2, R3, R5). |
| P4 | One open intent and witnessed abandon | **Mostly closed** | Rule is sound. No fencing against a delayed write after abandon; no recovery row for an abandoned intent; every abandon needs two-domain approval (R1). |
| P5 | Achievable gate order | **Closed** | §17.6 splits planning, implementation-start and production gates; §16.10 defers to it. Gate approvers are not named (R7). |
| P6 | Explicit redline of superseded text | **Closed per my "at least redline" option, incomplete** | §17.7 covers every sentence I named, but not several others, and §15 overstates what was amended (R6). |

## Required fixes

### R1. Abandon-versus-delayed-write race and pending-intent enforcement (P4; implementation-start gate)

**The race.** Authority instance A witnesses intent I and then stalls. Recovery instance B revalidates, fails, and obtains a witnessed abandon of I (which requires two-domain approval, so it takes time). A resumes and performs the conditional write. The DynamoDB condition checks only the expected generation and exact prior payload (§7.2 step 13), both still true, so the write succeeds and applies an abandoned intent. Nothing in §17.4 prevents this; a search of the contract finds no fencing, lease or equivalent. §16.3's four-case recovery table also has no case for an abandoned intent whose proposed digest then appears in the anchor.

**Fix:**

- Add fencing. For example, make the anchor write a transaction that also checks a separate intent-status or lease item (no v3 anchor schema change needed), or give each intent a short absolute expiry and permit abandon only after expiry plus clock skew plus maximum write latency. The lease check is stronger against a paused process.
- Add recovery rows: abandoned intent whose proposed digest is found in the anchor is an incident (`PUBLICATION_EVIDENCE_MISMATCH`), quarantined, not "treated as applied".
- State who enforces "at most one unresolved intent". It must be the custodian rejecting a second intent append while one is open, not each authority instance checking on its own.
- Reconsider that every abandon requires two-domain approval. Abandoning an intent that has not been applied, while the anchor still equals the expected prior value, is a fail-safe action. As written, an ordinary revocation arriving between intent and write halts the store until two-domain approval, and a halted store eventually suspends approval-sensitive use. Allow an authority-signed, custodian-witnessed abandon for deterministic safety failures once fencing exists, and reserve two-domain approval for ambiguous anchor states.

### R2. Quorum Enforcement Service concentrates privilege (P3/M1; implementation-start gate)

§17.3 makes the QES "the only component permitted to apply cross-domain IAM, role-trust, retention or recovery changes" using credentials neither approver holds, and says that if compromised "governed changes stop". That understates the risk: a compromised QES holds cross-domain write credentials and can apply arbitrary changes itself. Its quorum check is then a software check performed by the party holding the keys. Also:

- **Quorum matrix.** §3.4's rule ("one authorized approver from each administrative domain") was written for two domains. With six, the contract does not say which pair or set of domains must approve which change class. Add a change-class to required-domains table.
- **Containment latency.** While the QES is unavailable, all governed changes queue, including emergency containment such as disabling a compromised credential. Permit unilateral, witnessed, deny-only containment (privilege reduction is fail-safe), reviewed after the fact, alongside the break-glass path in §9.3.

**Fix options for the privilege concentration** (any one, or a combination): target-side verification so each domain's own control plane verifies the signed change digest; one QES instance per target domain with credentials scoped to that domain and change class; and an independent detective control in the evidence domain that compares each applied change with its approved digest. Keep the QES identity separate from governance administrators.

### R3. Identity matrix and domain count (P3/P2; planning gate)

- **Missing identity.** §17.2 requires a "separately administered executor/sandbox host" that verifies current-use validity before the effect. It is not in the §17.3 matrix. (The only "executor" in the matrix is the QES's change-executor credential.) Add the action enforcer with its domain, credential, inputs (barrier, status index) and trusted clock.
- **Other actors** that appear in the text but not the matrix: risk owner, incident commander (decides compromise time, §17.5), bootstrap approvers (§16.1).
- **Floor publisher versus checkpoint signer.** The matrix merges them into one row and "checkpoint/floor key", while §16.4 describes a dedicated floor-publisher identity. State whether these are separate identities and keys.
- **Domain count.** §3.4 describes two domains; §9.1 is unchanged; §16.8 lists five accounts with "approval/checkpoint governance" combined; §17.3 lists six with them separate; the enforcer would make a seventh. State one authoritative topology and apply it to §3.4, §9.1 and §16.8.

### R4. Revocation latency window and enforcer clock (P1; implementation-start gate)

§17.1 evaluates revocations accepted "through the current request-bound barrier". A barrier can be up to five minutes old at the time of the effect (§17.5 M2), while the revocation propagation bound is 60 seconds (§16.5, §17.5 L3). A revocation accepted after the barrier was issued but before the effect is invisible for up to the barrier-to-effect interval, which for actions is not bounded in the text.

Either require the enforcer's barrier at effect time to be no older than the revocation bound (for example 60 s) for actions, with publication allowed its own tighter limit, or document the accepted residual window in the risk-owner record. Extend the trusted-clock and skew rules to the enforcer, which §17.1 relies on for expiry.

### R5. Chain assignment and checkpoint-issue sequence (P3/M3; planning gate)

The custodian now sequences the lifecycle chain, the witness chain, decision ingress, a status index, a checkpoint-issue sequence, a store registry, barriers and snapshots. The contract does not say which record goes where:

- Decisions, roster changes and revocations: lifecycle chain? §17.3's status index is "bound to exact lifecycle sequence/hash", which suggests so.
- Two-person approval signatures (§16.8 says "the custodian chain"), QES results (§17.3 says witness chain), key lifecycle events, registry entries, quarantine dispositions, abandon records, compromise-time decisions: unspecified.

Add one table assigning every record type to a chain or store. Also define the **checkpoint-issue sequence** (§17.5 M3): it is custodian-assigned, but checkpoints are produced by a different domain, so the submission flow is undefined, and it is unclear whether the issue sequence is inside the signed checkpoint content. If it is, a re-issued identical checkpoint has different content and triggers the fork rule; if it is external metadata, the ordering tuple needs it explained. Resolve which.

### R6. Redline completeness and traceability accuracy (P6; planning gate)

The contract is now layered: body, §16, §17, with two overlapping redline lists (§16.9, §17.7). §17.7 covers every sentence I named in round 3, but not these:

- The §16.2 sentence that expiry and revocation are "evaluated as of this recorded acceptance time", which is the exact P1 defect.
- The §16.2 statement that approval-sensitive operations are enforced "by the application/service boundary", which conflicts with §17.2 ("defense in depth, not an enforcement boundary").
- The §16.8 five-account list (versus six domains in §17.3).
- §12 tests 35 and 37, which §17.1 says are "replaced" but whose original wording remains in place (test 37 still states the acceptance-time semantics P1 rejects).
- §7.3's "independently retained publication record": §17.3 puts the pin and evidence stores in the authority's own account, so independence now rests on the custodian witness chain. State that §7.3's rollback comparison uses the latest custodian completion witness, with local evidence as a cross-check.

**Traceability (§15).** The new rows cite §§3.4, 9.1, 5.2, 5.3-5.5, 7.1-7.2 and 9.2 as addressing items, but those sections are unchanged; the fix is a supersession note in §17. Distinguish "amended in place" from "superseded by §17.x". Also, the new rows were inserted after blank lines, so the Markdown table breaks (they render as plain pipe text with no header).

Before implementation start, produce one consolidated clean normative text with §16 and §17 folded in. "Conflict-free normative text" (§17.6 gate 2) is hard to demonstrate from a layered document that depends on a precedence rule.

### R7. Custodian-trust residual and gate approvers (P5/§8; planning gate)

- **Custodian concentration.** Given R5, the custodian is now the sole source of barriers, snapshots, status indexes, issue sequences and the witness. Section 8's residual-risk statement addresses a compromised application and key lifecycle, but not full custodian compromise (not only a stolen key). A compromised custodian can fabricate forward evidence; the pin prevents regression, not fabrication. Add this to the risk-owner acceptance list with compensating controls (independent recomputation, evidence-domain copies, monitoring).
- **Gate approvers.** §17.6 names the human reviewer only at gate 3. Name who approves gates 1 and 2.
- **Timing mismatch.** §17.2 requires the signed application-trust residual record "before implementation planning", while §17.6 puts the enforcement map at gate 1 and the residual at gate 2. Align them.

## Smaller findings

- **Quarantine quorum** (§17.5 M4) includes the risk owner, so every bad candidate needs a specific individual; name an alternate.
- **"After cutover"** (§17.5 M7) has no defined cutover event; define it and record it in the custodian witness chain.
- **Test coverage.** Tests 59-76 map well to P1-P6. Add tests for: delayed write after abandon with fencing (R1); a QES applying a digest different from the approved one (R2); enforcer barrier age at effect (R4); chain assignment and issue-sequence handling (R5). Update or remove tests 35 and 37 (R6).

## What is resolved and worth keeping

- The P1 split between historical acceptance validity and current-use validity, including "historical validity never makes expired or revoked evidence usable" (§17.1).
- A separate custodian witness chain with its own sequence, hash, key and recovery high-water, and an authority that submits digests but writes to neither chain (§17.3).
- One-open-intent rule, identical-payload retry only with a fresh barrier and snapshot, and an immutable original intent (§17.4).
- Duplicate-version versus fork semantics for candidates, with excluded objects limited to those outside the configured namespace and no silent skipping of in-scope invalid candidates (§17.5 M3, L6).
- A floor state machine with a bounded in-flight mismatch tied to the witnessed intent (§17.5 M4).
- Store registry preventing ID reuse, invalidation of pre-custodian approvals at cutover, and Unix-second timestamps with versioned legacy conversion (§17.5 L1, M7, L4).
- Sequential, achievable gates, and an explicit statement that this AI review cannot satisfy the human-review gate (§17.6, §16.10).
- New adversarial tests 59-76.

## Recommended path

1. Fix R1-R4 (the security-relevant items) and have them delta-checked before the implementation-start gate is declared satisfied.
2. Resolve R5-R7 as planning inputs, including the chain-assignment table, the identity and domain matrix, and the consolidated clean text.
3. Add the tests listed above and correct the §15 table.
4. Proceed with the separate audit event-schema review in parallel.
