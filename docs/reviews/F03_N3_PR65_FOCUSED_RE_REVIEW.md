# Focused Independent Re-Review Record — PR #65 (Q1 prerequisites and integrated adversarial run)

This is the repository record of the focused re-review dossier for PR #65. It follows the earlier record in `F03_N3_PR65_INDEPENDENT_REVIEW.md`, which was a CONDITIONAL PASS at `d00ad045…`. Parts 1–8 reproduce the dossier. Part 9 holds mechanical cross-checks made while recording it, kept separate so nothing in the dossier is silently altered.

**This record does not authorize merge, deployment, IAM changes, bootstrap, live Q1 testing, or production enablement. Q1–Q4, P1 and P2 remain OPEN.**

## 1. Review identity

| Field | Value |
|---|---|
| Repository | `escorpioantares66-cmyk/github-practice-ai` |
| Review target | PR #65 (open) — F-03 N3 Deployment Qualification Plan |
| Reviewed file | `docs/F03_N3_DEPLOYMENT_QUALIFICATION_PLAN.md` (single file, documentation only) |
| **Exact head SHA reviewed** | `9a2ac9e5f00624df63c8f2cf47c63fd3961edb87` |
| Prior review SHA | `d00ad045b4b3a653e035db61f420f7b2c5292b85` |
| Reviewer (as signed) | `escorpioantares66-cmyk` |
| Review date | 2026-12-03 |
| Source dossier | `F03_N3_PR65_Focused_ReReview_Dossier.pdf`, SHA-256 `85aa6b27a3fe3b35c6073155ec23aa1d2400b3bc0b0b2e7b571fd9c0bd8ec81d` |
| Tracking | Issue #63 |

**Scope.** Documentation-only review of Q1, its mandatory prerequisites (P1/P2), acceptance criteria, evidence checklist, fail/stop conditions, and the integrated adversarial run in §5. Also covered: the §6 AWS documentation snapshot requirement and the Q1 status-table closure condition.

**Head-SHA notice.** PR #65's head has since advanced to `3704d43…`. This dossier covers only `9a2ac9e…`. See Part 9.

## 2. Verdict

**PASS.**

The revised plan establishes enforceable prerequisites (P1 and P2) that must be completed and independently reviewed before any live Q1 authorization testing. It distinguishes what IAM can enforce from what needs a mandatory transaction-shape enforcement boundary. It requires service-side evidence and defines objectively observable pass/fail conditions for Q1 and the integrated run. In the dossier's words: no material gap remains that would permit unsafe Q1 execution or an untested transaction-shape bypass under the plan as written.

## 3. Scope confirmation (per dossier)

- Head SHA verified via the GitHub API as `9a2ac9e5…`.
- Change remains documentation-only (single file).
- Reviewed in full: Q1 (objective, authorization distinction, mandatory prerequisites P1/P2, procedure, acceptance criteria, evidence, fail/stop); §5 (integrated run and pass criteria); §6 (AWS documentation snapshot); the Q1 status-table closure condition.

## 4. Prerequisite assessment (P1 / P2)

Per the dossier, P1 and P2 are independently identifiable, mandatory, and linked to Issue #63.

- **P1 — Corrected runtime IAM policy template.** Replace the unsupported standalone `dynamodb:TransactWriteItems` with the underlying item-level actions. Scope with `dynamodb:EnclosingOperation`. Explicitly deny nontransactional, batch and PartiQL paths without blocking intended transaction members. Record the file path, commit SHA, blob SHA, static-validation results and independent policy-review record in Issue #63.
- **P2 — Enforced transaction-shape boundary.** A trusted broker or equivalent hard boundary validates permitted lifecycle operations and transaction shape before any DynamoDB write. The untrusted publisher must not hold direct DynamoDB write credentials or permissions, broker credentials, or an alternate path. Record the component/version, trust boundary, interface contract, credential isolation, negative bypass tests and independent review in Issue #63.

Blocking language (quoted by the dossier): "Until both are linked and marked complete in Issue #63, Q1 remains blocked and no live Q1 authorization test may be counted as qualification evidence." The Q1 status-table closure condition and the fail/stop conditions restate this. The plan does not claim that IAM transaction scoping alone enforces business-level invariants.

## 5. Q1 technical assessment

- The "Important authorization distinction" matches AWS documentation. `TransactWriteItems` is not a standalone IAM action. Authorization uses the underlying item-level actions. `EnclosingOperation` scopes those to transactional calls. It does not validate transaction shape.
- The broker/equivalent boundary is mandatory (acceptance criteria: "it is mandatory, not conditional").
- Acceptance criteria require evidence that:
  - the boundary validates the complete lifecycle operation and shape before writes;
  - the publisher has no direct write credentials and cannot obtain broker credentials, assume its role, modify its configuration, or use an alternate route;
  - crafted-transaction and broker-bypass attempts fail closed under final identities, shown by the boundary and not merely by sample IAM denials.
- Fail/stop conditions fail Q1 if the mandatory boundary is absent, bypassable, not independently reviewed, or unable to validate shape. They also fail Q1 if the publisher has a direct write path, if any crafted or bypass attempt succeeds, or if P1/P2 is incomplete or unlinked.

**AWS documentation snapshot (§6).** The plan requires exact titles and URLs, retrieval time in UTC, a version or archived snapshot identifier where available, and preserved copies or content hashes. It also requires recording the exact action and condition-key semantics relied upon (including `EnclosingOperation`) and a re-check at execution time. The dossier judges this sufficient for later audit.

## 6. Integrated adversarial run (§5) assessment

The run is conditioned on Q1–Q4 passing and on P1/P2 linked as independently reviewed prerequisites. It tests the frozen implementation SHA, corrected policy version, final runtime and broker identities, tables, broker enforcement configuration, and test trust configuration. Scope per the dossier:

1. Unauthorized direct single-item, batch and PartiQL writes.
2. Crafted `TransactWriteItems` that alter protected anchor/intent/CURRENT records, omit or weaken conditions, target another intent, or bypass state/version/token checks.
3. Attempts to obtain or invoke broker credentials, alter broker configuration, or reach alternate write paths.
4. Stale commit after fence; concurrent reservation.
5. Ambiguous response recovery under controlled single-attempt and configured SDK-retry profiles.
6. Bootstrap denial, including still-valid sessions.
7. Invalid, replayed, rotated and revoked custodian proofs.

Pass criteria require every prohibited attempt to be denied or rejected by the intended enforcement boundary, with service-side or audit evidence of the final caller and outcome. Only valid lifecycle operations through the broker succeed. State invariants hold, ambiguous outcomes reconcile from authoritative state, no stale commit advances the anchor, and retry behaviour is observable. Any successful bypass, unexplained identity, missing service evidence, or untested enforcement path fails the run.

## 7. Findings

**No blocking defects identified in the revised Q1 or §5 text.**

| ID | Class | Observation |
|---|---|---|
| I1 | Informational, non-blocking | Procedure step 2 described correcting the policy template as a step inside Q1. That is consistent with P1, but could be read as allowing the correction during live testing. Suggested a one-line cross-reference ("complete P1 first (see Mandatory Q1 prerequisites)"). |
| I2 | Informational, non-blocking | The Q1 evidence list still read "broker (if used)" in the inventory bullet. Leftover wording only; P2 and the acceptance criteria make the broker mandatory. |
| I3 | Context | Implementation of P1/P2, their independent reviews, and all live qualification evidence remain future work, correctly documented as open. Their absence is not a documentation defect. |

## 8. Residual risks and decision

- No material documentation gaps for the scoped Q1/§5 content. I1 and I2 do not weaken enforceability.
- Still open, and correctly documented as such: P1 template correction and independent review; P2 broker implementation, credential isolation and independent review; all live Q1–Q4 evidence; integrated-run evidence.
- A PASS is warranted: the plan is internally consistent, technically sound against DynamoDB IAM semantics, and defines enforceable prerequisites and testable criteria. P1 and P2 must still be implemented, independently reviewed and recorded complete in Issue #63 before live Q1 testing begins.

*Signed (as in the source dossier): escorpioantares66-cmyk, Independent Reviewer, 2026-12-03.*

## 9. Recording notes: mechanical cross-checks

These are not part of the dossier's findings.

**Verified at `9a2ac9e5…`**

| Dossier claim | Result |
|---|---|
| Head is `9a2ac9e5…`, PR #65 open | Confirmed (`refs/pull/65/head` at the time of recording). |
| Only the plan file changed | Confirmed. Against PR #64 the diff is the single added file. Against the prior reviewed `d00ad04` it is one modified file (+20/−7). |
| P1 and P2 present, with the quoted blocking sentence | Confirmed. The sentence is in the plan under the Mandatory Q1 prerequisites. |
| Broker "mandatory, not conditional" in acceptance criteria | Confirmed. |
| Fail/stop covers an absent or bypassable boundary and incomplete/unlinked P1/P2 | Confirmed. |
| §5 integrated run covers direct, batch and PartiQL writes, crafted transactions, broker-credential attempts, and the other listed items | Confirmed. |
| §6 AWS documentation snapshot requirement | Confirmed. |
| I2: "broker (if used)" in the Q1 evidence inventory | Confirmed at `9a2ac9e5…`. The same phrase also appears in the Q2 procedure inventory (step 1), which the dossier does not name. |

**PR #65 has moved since this review**

- At recording time PR #65's head is `3704d436ebb2de60d47661b7de7f149fb5ea6100` ("docs: close N3 qualification plan review observations"). It sits directly on `9a2ac9e5…`.
- The change is 2 lines in the same file. It reads as closing I1, since Procedure step 2 now begins "Complete P1 before Q1 execution … (see Mandatory Q1 prerequisites)". It also reads as closing I2 in the Q1 evidence list.
- "broker (if used)" still appears once, in Q2 step 1.
- **This dossier does not cover `3704d43…`.** Its PASS applies to `9a2ac9e5…` only. A later head needs re-review of the changed scope, however small.

**Not performed:** no live AWS testing, and no review of implementation code.
