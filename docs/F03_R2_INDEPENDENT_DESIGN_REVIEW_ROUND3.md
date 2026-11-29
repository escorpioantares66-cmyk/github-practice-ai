# F-03-R2 Independent Design Review, Round 3 (AI reviewer)

**Reviewer:** Claude (Anthropic, model Sonnet 5.5), acting as an independent AI design reviewer at the repository owner's request
**Date:** 2026-11-29
**Subject:** `docs/F03_R2_PUBLICATION_AUTHORITY_CONTRACT.md`, consolidated revision
**PR:** #58 (draft)
**Contract commit reviewed:** `e8aca863c0f3577dd308c1a8b54b64e91ccace17` (PR head at review time; descends from `c72a82b`)
**Prior reviews:** round 1 `docs/F03_R2_INDEPENDENT_DESIGN_REVIEW.md` (B1-B7); round 2 `docs/F03_R2_INDEPENDENT_DESIGN_REVIEW_ROUND2.md` (C1-C7). Both are on this review branch; see `git log` for the exact commit of this file.

## Disposition: APPROVE FOR IMPLEMENTATION PLANNING, WITH CONDITIONS

All seven round-2 items (C1-C7) are now addressed at the contract level, and the revision closes most of the round-2 non-blocking list as well. The architecture is sound and I see no need for a further full review round. I am approving the design for **planning**, not for implementation, subject to six conditions (P1-P6 below). They are contract-text fixes, but two of them (P1, P2) affect whether approvals can be bypassed, so they must land before the decision-enforcement and publication components are designed in detail. A short delta check on the amended text is enough to confirm them.

## Scope and limits

- Document review only, of the contract at the commit above. I did not review code, tests, IAM policies or CI.
- I read the full 760-line file, including the new §16 and tests 29-58, not only the diff.
- I verified by search (not by memory) that: the old body text superseded by §16.9 is still present in the body; "effective-time policy" (test 35) and "checkpoint issue sequence" (§16.4) are referenced but never defined; and no rule exists for abandoning a pending publication intent.
- This is an AI review. It is advisory and does not satisfy the contract's human independent-reviewer gate (§13, §16.10), and I do not claim it does.

## Reassessment of round-2 items

| ID | Round-2 item | Status | Remaining |
|----|--------------|--------|-----------|
| C1 | Restore bootstrap procedure | **Closed** | Minor: store-ID allocation registry; pin-creation exception to §5.2 (L1, L2). |
| C2 | Decision-evidence ingress, trust roots, enforcement | **Mostly closed** | Direct custodian ingress, roster, `accepted_at` and enforcement list added. Revocation evaluation time is ambiguous (P1); no independent enforcement boundary for executed actions (P2); governance-domain inconsistency (P3). |
| C3 | Write-ahead intent, witness, pin ordering | **Mostly closed** | Intent/completion protocol and recovery table are good. Authority now writes to the custodian but is defined read-only (P3); no abandon/single-open-intent rule (P4); barrier lifetime vs write (M2). |
| C4 | Candidate/floor selection and signer | **Mostly closed** | Tie-break rule contradicts the fork rule and uses an undefined "issue sequence"; quarantine authority and floor state machine undefined (M3, M4). |
| C5 | Key lifecycle scope and compromise timing | **Closed** | Minor: who fixes the compromise time; 60 s revocation bound vs 99.9% SLO (M6, L3). |
| C6 | Barrier, snapshot cadence, clock, epoch | **Closed** | Nonce-bound barrier, on-demand snapshots, single suffix definition, new store ID instead of epoch. Barrier-to-write window (M2). |
| C7 | Schema change and genesis | **Closed** | Minor: timestamp representation; cutover of existing approvals; `legacy-entry counts` relationship (M7, L4). |

Round-2 non-blocking items: account topology, two-person enforcement as a signed workflow, deployment-profile gate, numeric limits (with some fixed caps), RFC 8785 canonicalization, rate limits, availability objective and traceability are all now addressed. Two-person enforcement still lacks a named enforcing component (M1).

## Conditions before implementation (P1-P6)

### P1. Revocation and expiry evaluation time is ambiguous and can fail open (High)

§16.2 says "Expiry and revocation are evaluated as of" the custodian's `accepted_at` for the decision, and test 37 repeats that authority wall-clock changes "cannot resurrect expired/revoked evidence". Taken literally, an approval with a one-hour expiry accepted at time T is valid forever when judged as of T, and a revocation accepted after T never affects it. Test 35 refers to a "defined effective-time policy" that §16 never defines.

Two evaluations are being conflated and must be separated:

1. **Historical validity:** was this decision validly accepted when recorded? This is correctly evaluated as of `accepted_at` against the roster/policy version then in force.
2. **Use validity:** may this approval authorize an action or publication **now**? This must be evaluated at use time, against all revocations, suspensions and roster changes the custodian had accepted up to the request-bound barrier, and against the decision's expiry compared to the trusted clock.

Define both, state which applies to each approval-sensitive operation in §16.2, and fix tests 35 and 37 accordingly.

### P2. No independent enforcement boundary for executed actions (High)

§16.2 requires approval checks "by the application/service boundary" and, for actions outside the publication flow, verification "at that action's independent enforcement boundary". But the sandbox/approval code that performs those actions is application code. If the application executes the action itself, a compromised application skips the check, and the anchor and authority do not constrain it. The contract also states the application check "is not a substitute", yet names no other enforcer.

Either name, per operation, the independent component that verifies the decision receipt before the action takes effect (for example the executor or sandbox host in a separate boundary), or state explicitly that for operations without such a boundary F-03-R2 protects only audit integrity and the application remains trusted for enforcement. The second is acceptable if stated and covered by the risk-owner acceptance (§8); leaving it implied is not.

### P3. Trust-boundary text no longer matches the new actors (High for consistency)

§16 introduces actors and flows that §§3 and 9.1 do not describe:

- **Authority writes into the custodian.** Intent and completion witnesses (§16.1, §16.3) are appended by the authority, yet §3.2 and §9.1 say the authority has read-only access and "no audit-history mutation". Either give it a narrowly scoped producer identity limited to witness event classes (and add it to §9.1), or, preferably, keep witnesses in a **separate witness chain** with its own sequence and hash. A separate chain also avoids two side effects of mixing them into the lifecycle stream: the authority becoming a producer of the lifecycle chain, and witness events inflating the unanchored-suffix count (§16.6).
- **Governance domain vs genesis signers.** §16.2 says a distinct approval-governance domain controls approver trust roots, but the genesis roster is signed by one authority-domain and one custodian-domain administrator, with no governance-domain signer. Resolve which domain holds the roster root.
- **Domain count.** §16.2 names an approval-governance domain, §16.4 an evidence/checkpoint domain, §16.8 a single "approval/checkpoint governance" account plus an "evidence/alerting" account. State whether these are one, two or three domains, and where the authority's own evidence and pin stores sit.
- **New identities** appear only in §16 text: checkpoint signer, floor publisher, approvers/approval service, bootstrap approvers, change-quorum workflow. Add a single matrix (identity, domain, account, key class, permissions) and update §9.1.

### P4. Pending-intent lifecycle is incomplete (Medium)

§16.3 defines recovery for a witnessed intent but not: how many intents may be open per store (require **at most one**); what happens if revalidation fails after a crash because evidence or policy changed (there is no witnessed **abandon/supersede** record, so an intent can stay pending indefinitely); and how a second publisher or restarted authority resolves a stale pending intent before creating a new one. Add a one-open-intent rule and a custodian-witnessed abandon disposition requiring the same two-domain approval as other recovery actions.

### P5. §16.10 gates cannot be satisfied in the order written (Medium, process)

§16.10 says implementation planning cannot be approved until, among other things, the two-person workflow is **demonstrated**, write-ahead recovery is **tested**, direct ingress is **qualified**, and an independent reviewer accepts the "later implementation evidence". Those cannot exist before implementation, so planning approval is unreachable as written. Split into three gates: **planning** (schema review accepted, topology and numeric limits approved), **implementation start** (conditions on this review resolved), and **production qualification** (demonstrations, tests, drills, human reviewer acceptance of evidence).

### P6. Body text still contradicts the superseding section (Medium)

§16 declares that it controls on conflict (§16.9), but the contradicted body text remains in place: the "untrusted lookup hint" bundle reference (§7.1), step 14 advancing the pin after publication (§7.2), "or a signed sink high-water barrier" without a nonce (§5.3), "new epoch/namespace" under the same store (§5.4), "monotonic accepted high-water" as the suffix input (§5.5 step 10), and the §9.2 reliance on signing time. Implementers will read the body first. Fold §16 into the numbered sections (or at least redline each superseded sentence) before implementation, and update the §15 traceability table to cover C1-C7.

## Medium and low findings

### Medium

- **M1. Two-person quorum enforcer.** §16.8 requires a signed approval workflow, but a cloud IAM change is applied by something. Name the component that verifies the two hardware-signed approvals and applies the change using credentials neither approver holds, its domain, and what happens if it is compromised or unavailable.
- **M2. Barrier lifetime vs write time.** A barrier expires in at most 5 minutes (§16.6), but the intent witness, conditional write and recovery retry can occur later. State the maximum interval between barrier and conditional write and require a fresh barrier after any revalidation or retry (§16.3 case 1).
- **M3. Candidate ordering contradiction.** The ordering tuple ends with a lexicographic tie-breaker on candidate identity, but two different identities at the top sequence are defined as a **fork** and rejected, so that tie-breaker is reachable only for identical content. Say what a "tie" is (likely the same content under multiple S3 VersionIds) and give the VersionId rule (for example earliest). Define "custodian/independent checkpoint issue sequence" (§16.4), which is otherwise undefined. Also distinguish objects excluded by "basic identity/scope filtering" from invalid candidates, so a bad object cannot be silently filtered out in conflict with "never silently skip".
- **M4. Quarantine authority and floor flow.** "An independently recorded disposition" lets a blocked candidate be set aside, but who may record it and under what quorum is not stated; one bad object otherwise halts publication until suffix limits suspend approvals. The floor is written by a separate floor-publisher after evidence is "independently accepted", yet the existing store compares floor to anchor, so there is a window after anchor advancement where they differ. Define the state machine and what the authority does in that window.
- **M5. Status-index trust.** The authority relies on a "signed, versioned status index" derived from the custodian chain (§16.2). State who signs it, that the derivation is deterministic and independently reproducible, and that the authority periodically recomputes or spot-checks it, so the custodian's trust is not silently widened beyond append and snapshot.
- **M6. Compromise-time authority.** "Earliest plausible compromise time established by incident evidence" (§16.5) needs a named decider and a recorded, witnessed decision. Expect legitimate events accepted after the authority's last pin but before the compromise date to need reissuance; say so.
- **M7. Cutover of existing approvals.** The custodian chain starts at genesis and legacy history is untrusted (§16.7). Approvals made before cutover have no custodian receipt and so are not usable. State the cutover rule (for example re-approval, or a signed genesis attestation) and how the v3 "legacy-entry counts" in §7.2 step 11 relate to the legacy archive.

### Low

- **L1.** Define who allocates a "never-before-used" `store_id` and how reuse is prevented (§16.1); a custodian-held registry of active and retired IDs would do. State what happens to outstanding approvals when a store is retired.
- **L2.** §5.2 step 5 rejects a **missing** pin, but bootstrap must create the first pin (§16.1 step 3). State the exception explicitly.
- **L3.** A 60-second revocation-freshness bound that fails closed (§16.5) sits uneasily beside a 99.9% monthly availability objective (§16.8): a custodian blip over a minute suspends approval-sensitive use. Either size the revocation feed's availability separately or state the accepted consequence. Also state that the fixed values in §16 (5 min, 5 s, 60 s, 100 events, 1,024 bytes) are upper bounds the risk owner may tighten.
- **L4.** §16.7 requires timestamps as non-negative safe integers; state the unit and epoch and how existing ISO or floating-point event times map to them.
- **L5.** The "inclusion/consistency proof" language (§16.8) suggests Merkle-style proofs, but the chain is linear. Say that incremental verification from the pinned hash over every new event is the proof, and how an authority validates a checkpoint at a sequence below the pin without rescanning (retain accepted per-checkpoint hashes or require the chain path to the pin).
- **L6.** S3 candidate enumeration "of all versions" needs a bound on listing size and a rule for delete markers.

## What is resolved and worth keeping

- Nonce-bound, single-use barrier plus on-demand snapshot (§16.6), closing the stale-snapshot gap I raised in rounds 1 and 2.
- Create-only bootstrap with intent and completion witnesses, a single winner, and idempotent crash recovery (§16.1).
- Write-ahead intent with a deterministic four-case recovery table and a third-domain witness against joint rollback of the anchor and authority stores (§16.3).
- Direct decision ingress to the custodian, with application mirror as projection only, and an explicit statement that unsubmitted decisions are not detectable (§16.2).
- Compromise-time rule anchored to what the authority had already pinned, not to signer-asserted time (§16.5).
- A new store ID rather than an epoch, avoiding a v3 anchor schema change (§16.6).
- A high-assurance profile gate that prevents a single-operator or single-account deployment from claiming qualification (§16.8), and an explicit statement that this kind of AI review does not close the finding.
- 30 new adversarial tests (29-58) that map directly onto the earlier findings.

## Recommended path

1. Resolve P1-P6 in the contract text. P1 and P2 first, since they change what the enforcement components must do.
2. Fold §16 into the body and update the traceability table.
3. Address M1-M7 in the same revision where practical; they can otherwise be tracked as planning inputs.
4. Add tests for: use-time revocation/expiry versus historical validity (P1), witness events not inflating the suffix or a separate witness chain (P3), single open intent and witnessed abandon (P4), barrier refresh on retry (M2), and the candidate tie/fork cases (M3).
5. Proceed to the separate audit event-schema review (§16.7) in parallel with planning.
