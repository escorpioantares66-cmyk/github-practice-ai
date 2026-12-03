# Independent Review Record — PR #65 (F-03 N3 Deployment Qualification Plan)

This is the repository record of the independent review dossier for PR #65. Parts 1–8 reproduce the dossier. Part 9 holds mechanical cross-checks made while recording it; they are kept separate so that nothing in the dossier is silently altered.

**This record does not authorize merge, deployment, IAM changes, bootstrap, or production enablement. All qualification gates (Q1–Q4) remain OPEN.**

## 1. Review identity

| Field | Value |
|---|---|
| Repository | `escorpioantares66-cmyk/github-practice-ai` |
| Review target | PR #65 — F-03 N3 Deployment Qualification Plan |
| Reviewed file | `docs/F03_N3_DEPLOYMENT_QUALIFICATION_PLAN.md` (added, 332 lines) |
| **Exact head SHA reviewed** | `d00ad045b4b3a653e035db61f420f7b2c5292b85` |
| Implementation baseline | PR #64 @ `980e3c54c4c75749a116306a026136c60da3a34b` |
| Review type | Engineering and security specification review (documentation only) |
| Reviewer (as signed) | `escorpioantares66-cmyk` |
| Review date | 2026-12-03 |
| Source dossier | `F03_N3_PR65_Independent_Review_Dossier.pdf`, SHA-256 `e08664642ab9a07ac35d5d63937d8338fe64eb9f7825d11179f2f179ab4b2dc8` |
| Tracking | Issue #63 (qualification gates) |

**Scope restriction.** Documentation review only. No implementation, IAM policy, AWS resource, bootstrap, deployment, or merge action was performed or authorized.

**Acceptance standard.** The plan should not be accepted while any blocking technical or security ambiguity remains. Documented future tests are not treated as completed qualification evidence.

## 2. Executive verdict

**CONDITIONAL PASS.**

The plan is a substantial, technically informed specification. It correctly identifies the DynamoDB transaction IAM model, requires evidence rather than documentation alone, defines fail/stop conditions, and separates qualification from production authorization.

It is not yet fully executable or free of residual ambiguity for Q1. The dossier's blocking issues are:

- the policy template is still uncorrected;
- the broker boundary is not enforced strongly enough;
- a few acceptance-criteria gaps could allow a "pass" without demonstrating the intended security property.

Q2–Q4 are stronger and closer to ready once the Q1 policy foundation is fixed.

## 3. PR integrity verification (per dossier)

- PR #65 changes only `docs/F03_N3_DEPLOYMENT_QUALIFICATION_PLAN.md`.
- The head SHA matches the stated target.
- No implementation files, IAM templates, or PR #64 code are altered.
- Status language keeps all gates OPEN and states that the plan performs no qualification.

Result: clean scope isolation. PASS on change-control boundary. (Independently re-verified; see Part 9.)

## 4. Gate-by-gate verdicts on the plan

| Gate | Gate status | Verdict on plan |
|---|---|---|
| Q1 — Effective IAM / transaction-path confinement | OPEN | **CONDITIONAL PASS** — broker mandate and policy pre-condition required (closest to blocking) |
| Q2 — Bootstrap/runtime separation | OPEN | **PASS** (minor tightening recommended; the dossier does not specify it) |
| Q3 — Real DynamoDB transaction qualification | OPEN | **PASS** |
| Q4 — Cryptographic independence | OPEN | **PASS** (strong) |

**Q1 strengths:**

- States that DynamoDB does not authorize via a standalone `dynamodb:TransactWriteItems` action. Authorization applies to the underlying item actions (`ConditionCheckItem`, `PutItem`, `UpdateItem`, `DeleteItem`), and `dynamodb:EnclosingOperation` is the supported scoping condition key.
- Flags the PR #64 policy template as incorrect, because it uses the standalone action plus an unconditional Deny on item writes. It requires correction and independent review before any live Q1 execution.
- Requires full effective-policy evaluation (identity, resource, boundary, session, SCP, endpoint), positive lifecycle transactions, negative direct-write and crafted-transaction tests, and service-side evidence.
- Acknowledges that transaction-scoped item permissions do not enforce business-level lifecycle invariants, and therefore contemplates a broker boundary.

**Q2:** The procedure, allow-list derivation, negative tests, post-genesis disposition (including active-session handling), and evidence requirements are concrete and measurable. The fail/stop conditions are unambiguous.

**Q3:** The scenario matrix covers atomicity, concurrent reservation, commit-vs-fence races, exact-payload conditions, cancellation, response loss at defined suppression points, the ClientRequestToken window against durable state, fencing monotonicity, and replay. It requires strongly consistent reads and service-side evidence, and it distinguishes client-observed errors from confirmed outcomes.

**Q4:**

- The threat-model and compromise-domain framing is the right approach.
- It requires distinct key material and independently governed trust roots, with key-use, key-administration, and verifier-configuration permissions kept separate.
- It requires explicit acceptance of residual common-mode risk where a shared administrator exists.
- Negative compromise simulations and rotation/revocation exercises are required. Private-key material is excluded from evidence.

## 5. Ranked findings

**Critical.** None that render the plan unusable. However, Q1 contains a *latent* Critical if the broker boundary is treated as optional while lifecycle invariants remain non-IAM-enforceable.

### H1 — Q1 broker boundary optionality — High

*Section: Q1 "Important authorization distinction", Procedure, Acceptance criteria.*

IAM plus `EnclosingOperation` can confine how writes occur (transactional or not). It cannot confine what a transaction does. Any acceptance of Q1 that relies solely on scoped item permissions, without a verified and independently reviewed broker (or equivalent), will not demonstrate the intended security property.

The dossier also finds that the evidence required for the broker is listed under "if a broker is required". Those items are trust boundary, interface contracts, credential isolation, negative bypass tests, and independent review of the broker's own authorization. The dossier requires them as a non-optional prerequisite whenever the property cannot be enforced by IAM.

**Required correction:**

- Make the broker (or an equivalent hard boundary that validates transaction shape and lifecycle invariants before the `TransactWriteItems` call) mandatory whenever the design claims that transaction permissions cannot bypass the adapter's lifecycle invariants.
- Require the same depth of evidence for the broker as for the IAM policy.
- Remove language that treats the broker as conditional.

### H2 — Policy-template correction not yet a hard gate artifact — High

*Section: Q1 Procedure steps 2–4 and "Current disposition".*

The plan refuses to treat the existing template as qualified. But the live Q1 procedures are written as if the correction were a step inside Q1, not a completed and reviewed prerequisite.

**Required correction:** Elevate "corrected, statically validated, independently reviewed policy template, with version identifier recorded" to an explicit pre-condition. It must be linked from Issue #63 before any Q1 live-test evidence is accepted.

### M1 — Documentation snapshot not captured — Medium

Resource and index ARNs, and condition-key validation against the *current* Service Authorization Reference, remain ambiguous at execution time. The procedure should require capturing the documentation snapshot and date used.

### M2 — Integrated adversarial run inherits Q1 weaknesses — Medium

The integrated run's pass criteria should explicitly restate that crafted-transaction and broker-bypass tests must still fail closed under the final identities.

### Low / Informational

- Evidence-bundle and status-tracking language is clear and keeps gates OPEN.
- Change-control and frozen-baseline language is appropriate.
- The plan keeps plan correctness, implementation readiness, and deployment qualification distinct.
- There are no circular dependencies that would let a gate pass by referencing itself.

**Per the dossier's severity rules, High findings block full PASS.** Both High findings concern the plan's text, not an implementation defect.

## 6. Distinction of concerns

| Concern | Assessment |
|---|---|
| Plan correctness | Largely sound once the High findings are closed. Executable once the Q1 policy-correction prerequisite and broker-mandate language are tightened. |
| Implementation readiness | Out of scope. PR #64 remains the implementation under qualification, and its policy template is still known-incorrect. |
| Actual deployment qualification | Not performed. All four gates remain OPEN and no evidence bundles exist. |

## 7. Required corrective actions before full PASS

1. Amend Q1 so the broker (or an equivalent shape-enforcing boundary) is mandatory when lifecycle invariants cannot be expressed in IAM, with full evidence for that boundary.
2. Make the corrected, statically validated, independently reviewed policy template a hard pre-condition artifact, linked from Issue #63 before any live Q1 authorization test counts as evidence.
3. Capture and record the exact AWS documentation snapshot and date used for `EnclosingOperation` and action semantics at qualification time.
4. Re-issue a short revision or addendum incorporating the above, and re-review only the changed Q1 language.

Until then, treat Q1 as not fully closed from a specification standpoint.

## 8. Gate status summary (at time of review)

| Gate | Status | Reviewer verdict on plan |
|---|---|---|
| Q1 | OPEN | CONDITIONAL PASS — broker mandate and policy pre-condition required |
| Q2 | OPEN | PASS |
| Q3 | OPEN | PASS |
| Q4 | OPEN | PASS (strong) |

**References cited by the dossier:**

- AWS, *Using IAM with DynamoDB transactions* (item-level permissions and `dynamodb:EnclosingOperation`)
- AWS, DynamoDB actions, resources, and condition keys (Service Authorization Reference)
- AWS, TransactWriteItems API reference and transaction behaviour documentation
- Repository: Issue #63, PR #64, PR #65

*These AWS references were taken from the dossier. They were not re-fetched while recording it.*

## 9. Recording notes: mechanical cross-checks

These are not part of the dossier's findings. They were made against the repository while recording it.

**Verified**

| Dossier claim | Result |
|---|---|
| PR #65 head is `d00ad045…` | Confirmed (`refs/pull/65/head`). |
| PR #64 head is `980e3c54…` | Confirmed (`refs/pull/64/head`). |
| PR #65 changes only the plan file | Confirmed. `git diff --name-status` PR #64→PR #65 shows a single `A docs/F03_N3_DEPLOYMENT_QUALIFICATION_PLAN.md`. PR #64 is an ancestor of PR #65. |
| Plan is 332 lines | Confirmed. |
| The PR #64 policy template is incorrect as described | Consistent with the file. It grants the standalone `dynamodb:TransactWriteItems` and unconditionally denies `PutItem`, `UpdateItem`, `DeleteItem`, and `BatchWriteItem` on both tables. Byte-identical to the PR #62 template; `infra/` is also identical between PR #62 and PR #65. |
| Plan keeps all gates OPEN | Confirmed (plan §6, §9). |

*The template's incorrectness matches the AWS semantics stated in the dossier and the plan. It was not tested against live IAM.*

**Where the plan text bears on the dossier's findings**

- **H1 is substantiated, with a drafting nuance.** The plan already says a "written assertion alone is insufficient" (Q1 acceptance criteria).
  - Its Q1 fail/stop includes "a crafted transaction can violate lifecycle invariants without a verified compensating boundary".
  - The broker remains conditional in three places: Q1 procedure step 10 ("If IAM cannot distinguish…"), the Q1 evidence list ("If a broker is required"), and the Q1 closure row in the status table.
  - The closure row allows "crafted transaction bypass **denied** *or* a separately enforced broker boundary verified". A sample of IAM-denied crafted requests cannot show that no shape-based bypass exists.
  - The plan itself states that `EnclosingOperation` cannot validate transaction shape, so the condition is effectively always true. The residual gap is therefore wording and closure criteria, not a missing concept.
- **H2 is partly addressed in the plan; the gap is narrower than the dossier describes.**
  - §5 says "Q1 policy correction and independent review are mandatory prerequisites to any Q1 live authorization test".
  - The Q1 acceptance criteria require the "exact policy version tested is recorded", and the fail/stop includes "the policy template remains technically incorrect".
  - What the plan does not do is make that artifact a standalone, separately linked row in Issue #63's status table before live evidence is accepted. That is what the dossier's correction asks for.
- **M1 is partly addressed.** §8 says to preserve the documentation version and access date, but the §6 evidence-bundle checklist does not list it.
- **M2 is substantiated.** The integrated run (§5 step 5) lists "crafted transaction attempts" but does not state that they, or broker-bypass tests, must fail closed under the final identities. The broker appears there only as "(if used)".
- **Q2 "minor tightening"** is unspecified in the dossier; no specific change is recorded here.

**Not performed:** no live AWS, IAM, or DynamoDB testing, and no review of PR #64 implementation code in this record.

---

*Signed (as in the source dossier): escorpioantares66-cmyk, Independent Reviewer, 2026-12-03.*
*This record is for PR #65 at `d00ad045b4b3a653e035db61f420f7b2c5292b85`. A later head requires re-review of the changed scope.*
