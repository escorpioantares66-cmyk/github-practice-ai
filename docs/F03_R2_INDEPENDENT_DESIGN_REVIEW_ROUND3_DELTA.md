# F-03-R2 Independent Design Review, Round 3 delta check (AI reviewer)

| | |
|---|---|
| Branch | `security/f03-p1-p6-consolidated-corrections` |
| Commit reviewed | `4b598ab1e97338fc1da1409b6d7a1d71c07880a2` (3 commits on `e8aca86`: `08c1ac2`, `ffc97eb`, `4b598ab`) |
| Parent reviewed in round 3 | `e8aca863c0f3577dd308c1a8b54b64e91ccace17` |
| File | `docs/F03_R2_PUBLICATION_AUTHORITY_CONTRACT.md` (815 lines; +77/−22 vs parent) |
| Scope | P1–P6 from `F03_R2_INDEPENDENT_DESIGN_REVIEW_ROUND3.md` and the amended text only |
| Reviewer | Claude (AI). Advisory. Does **not** satisfy the independent human security review gate. |

## Disposition: P2 and P5 resolved; P1, P3, P4, P6 substantially resolved with residual gaps. Five new items (N1–N5), none a regression of a closed finding.

Request a short follow-up edit, not another full round. N1 and N3 matter most because they decide whether the P1/P2/P4 corrections can actually be enforced.

## Branch relationship (read first)

`4b598ab` and the PR #58 line (`aadd6cf` → `54725d3` → `5c558a7`) both fork from `e8aca86`; their merge-base is `e8aca86`. This branch contains **none** of the PR line's changes, and I reviewed only this branch. Two separate sets of edits to the same sections will conflict. Decide which line is canonical, or merge them, before anyone treats either as the reviewed text. Where the PR line already addresses a point below (notably N3), my round 4 review `F03_R2_INDEPENDENT_DESIGN_REVIEW_ROUND4.md` covers that line; I have not checked whether it carries over here.

## Per-finding result

| Finding | Result | Basis |
|---|---|---|
| P1 revocation/expiry time | **Resolved for publication; gap for non-publication actions (N1)** | §16.2 now separates *historical validity* (at `accepted_at`, against the roster/policy then in force) from *use validity* (trusted current time; all revocations/suspensions/roster changes accepted through the nonce-bound barrier). "Effective-time policy" wording removed. Tests 35 and 37 rewritten to match and fail closed on rollback, uncertain time, stale status. §9.2 aligned (acceptance into a pinned snapshot before earliest plausible compromise). |
| P2 enforcement boundary | **Resolved** (follow-up N2) | §16.2 names the executor/sandbox host or an action gateway that is the only path to the effect, verifying the signed exact-scope receipt and current status immediately before the effect, rejecting missing/stale/unavailable/mismatched/expired/revoked/replayed evidence. App-side check is defense-in-depth only. Operations with no such component are stated to give audit integrity only, require listing in the §8 risk-owner acceptance, and the implementation inventory must name the enforcer per operation. This is the second option I offered, done explicitly. |
| P3 trust-boundary consistency | **Mostly resolved (N2, N3, N4)** | Separate publication-witness chain with its own sequence/hash; excluded from lifecycle counts and suffix; §3.3 and §9.1 now give the authority a witness-append-only interface and keep it read-only for lifecycle history. Genesis roster now signed by an approval-governance admin and a custodian admin (the earlier authority-domain signer is gone). §16.8 states six domains and adds a normative identity/account/key/permission matrix. |
| P4 pending-intent lifecycle | **Partially resolved (N3)** | At most one unresolved intent per store; new requests blocked until completed, reconciled or abandoned; custodian-witnessed `ABANDON` with intent ID, reason, evidence, approvers; abandoned intent immutable; retry uses a new request ID and intent. Good. Not covered: the race between abandon and an in-flight conditional write, and who enforces single-open and abandon quorum. |
| P5 gate order | **Resolved** (nit N5) | §16.10 split into Gate A (design planning), Gate B (implementation start), Gate C (production qualification). Demonstrations, tests and drills moved to Gate C. Statement that the AI review does not satisfy the human gate retained. |
| P6 body text vs §16 | **Mostly resolved (N4)** | Body text amended in place for §5.4 (fresh `store_id`, no epoch), §5.5 step 10 (suffix from current verified snapshot; pin is a lower bound), §7.1 (reference informational only), §7.2 (pin accepted before the decision; steps renumbered, no post-publication pin advance), §9.2. §16.9 is now a normative redline. §16.11 maps P1–P6 to corrections. |

## New items

### N1. Use-validity is defined against the authority's barrier, but the P2 enforcer has no equivalent (Medium-High)

§16.2 evaluates use validity "at the time an approval-sensitive action is requested, using the authority's trusted clock and the latest verified custodian state through **that request's nonce-bound barrier**". The nonce-bound barrier (§16.6) is a *publication-request* mechanism owned by the authority. For actions outside publication, the same paragraph says the executor/gateway verifies "current-use status **immediately before the action takes effect**". Two problems:

1. The executor has no stated clock, barrier, nonce, freshness bound or status-index verification, so "current-use status" is undefined there.
2. "When requested" and "immediately before effect" are different instants. With no maximum interval, an approval revoked after request but before a long-running action completes can still take effect.

Define, for executor/gateway actions: who issues the barrier, the nonce binding, the maximum age at the moment of effect, and the clock the enforcer trusts. The tests (35, 37) cover only the authority path; add executor-path cases.

### N2. Identity matrix is incomplete and merges two roles (Medium)

P3 asked for one matrix covering every new identity. The matrix has eight rows but omits: the **executor/sandbox host or action gateway** (introduced by the P2 fix), the **change-quorum workflow/enforcer** (round-3 M1, which is still unanswered), **bootstrap approvers**, and the **status-index signer** (M5). It also folds the checkpoint signer and the floor publisher into one row, although §16.4 treats the checkpoint signer as a distinct identity constrained by the evidence/checkpoint domain. State whether they are one identity or two, and add the missing rows or state where they are covered.

Domain count is now stated three ways: §3.4 lists five domains (omits application and organization-management); §16.8 says six accounts; the matrix has seven accounts plus the management/root account. Pick one wording and use it everywhere.

### N3. Witness interface and abandon cannot enforce what §16.3 now requires (Medium-High)

- §3.3/§16.3 say the authority submits only witness **digests**. A custodian that sees only a digest cannot enforce "at most one unresolved intent per store", cannot tell an `ABANDON` from a completion, and cannot verify the two-person approval that abandon requires. A compromised authority could append an `ABANDON` digest on its own authority. Require the witness events to be structured (store ID, intent ID, event type, prior witness hash) so the custodian enforces single-open and uniqueness, and require the signed two-domain approval to be carried in and verified by the custodian before an `ABANDON` is witnessed.
- Abandon does not fence the conditional anchor write. If the intent was witnessed and the write was issued but delayed (retry, network partition, restarted authority), an abandon can be witnessed and a new intent started while the old write can still land, producing a second competing advancement. §16.3 recovery case 1 retries "the same conditional write after revalidating"; nothing says the abandon makes that write impossible. The protocol needs an atomic abandon-versus-write rule (for example a guard that the write checks transactionally). I raised this on the PR line in round 4 (R1); the same hole remains here.
- A "second publisher or restarted authority" resolving a stale intent is still not specified beyond "blocked until completed, reconciled, or abandoned": state who may initiate reconciliation or abandon and after how long.

### N4. §5.3 body text still lacks the nonce binding (Low-Medium)

P6 named §5.3's "or a signed sink high-water barrier" without a nonce. §5.3 still reads: "The authority obtains/uses a signed append receipt or signed sink high-water barrier representing the minimum accepted sequence". The earlier §16.9 list that named this item was replaced by the new redline, and the new redline omits it. Amend §5.3 (or add it to the redline) so a receipt or barrier that is not request-bound is explicitly not sufficient freshness evidence. Also: §15 mixes B1–B7 and C1–C7 under "addresses the prior review", while the P1–P6 mapping sits in §16.11; add one sentence pointing between them.

### N5. Gate A and Gate B overlap, and Gate A's reviewer is unspecified (Low)

Gate A requires "the contract's P1–P6 corrections are incorporated"; Gate B requires P1–P6 "to be closed in the contract". Same condition at two gates. Keep it in one place. Gate A says "an independent reviewer accepts the design" without saying whether that is the named human reviewer; Gate C says human. State it, so an AI review cannot be read as meeting Gate A.

Cosmetic: the sentence "Policy examples and mocked policy tests are not qualification evidence." now appears twice in a row at the end of the identity section.

## Open from round 3, outside this delta's scope

M1–M7 and L1–L6 were not part of P1–P6 and I did not re-check them, except where they intersect: M1 (quorum enforcer) and M5 (status-index signer) are still unnamed in the matrix (N2). M2 (barrier age versus the later conditional write) is still open: step 9 obtains the barrier, step 14 writes, and no maximum interval or refresh rule appears in the amended text.

## Recommended path

1. Settle which line is canonical (this branch or PR #58) before further edits.
2. Fix N3 first (structured witness events, quorum verified by the custodian, abandon-versus-write fence), then N1, then N2.
3. N4 and N5 are one-line edits.
4. Add tests for: executor-path barrier/age (N1); witness rejection of a second open intent and of an unapproved abandon (N3); abandon racing a delayed write (N3).

This review is an advisory design review by an AI. It is not the independent human security review and does not authorize implementation, merge, deployment, or any infrastructure change. PR #58 and the contract on this branch were not modified.
