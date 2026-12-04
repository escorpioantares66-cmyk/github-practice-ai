# F-03 N3 — Readiness Evidence Reconciliation Register

**Assessment authority:** `F03_N3_Live_Testing_Authorization_Readiness_Dossier.pdf`, dated 2026-12-04  
**Governing verdict:** **NOT READY FOR AUTHORIZATION OF ANY LIVE TESTING**  
**Register status:** PR #66 exact-head CI is green; PR #67's recorded exact-head CI is green but its stacked base has since advanced, leaving the branch one commit behind/diverged. Mandatory independent review remains open.  
**Tracking issue:** [Issue #63](https://github.com/escorpioantares66-cmyk/github-practice-ai/issues/63)

This register is subordinate to the signed readiness dossier and `docs/F03_N3_DEPLOYMENT_QUALIFICATION_PLAN.md`. It does not amend the dossier, close a finding by implication, or authorize AWS activity.

## 1. Governing sequence

The dossier (pp. 2–3) requires, in order: (1) explicit dispositions for remaining non-blocking findings or documented residual-risk acceptance; (2) a genuinely independent second reviewer for P1, P2, and N1; (3) green exact-head CI for the final implementation SHAs; (4) linked P1/P2 evidence packages and prerequisite completion in Issue #63; (5) a separate live-test authorization document identifying the disposable account/Region, resources, permitted operations, limits, operator, cleanup authority, and production exclusions; and only then (6) consideration of Q1 and subsequent live runs. The signature on p. 4 is a review record, not an AWS authorization.

## 2. Evidence index and disposition

| Gate / item | Evidence located | Current disposition | Readiness effect |
|---|---|---|---|
| Qualification plan | PR #65 focused documentation review: PASS at `9a2ac9e5f00624df63c8f2cf47c63fd3961edb87`; editorial follow-up `3704d436ebb2de60d47661b7de7f149fb5ea6100`. | Documentation review loop closed. | Satisfied. |
| P1 implementation | PR #66 policy templates, role trust template, static tests, and `docs/F03_N3_P1_P2_IMPLEMENTATION.md`. | Implemented; no policy attached; live/effective IAM not tested. | Implementation evidence present; review and live gates open. |
| P1 M1 — PartiQL/API action mapping | Owner disposition recorded in Issue #63 comment [7396222272](https://github.com/escorpioantares66-cmyk/github-practice-ai/issues/63#issuecomment-7396222272), with AWS Service Authorization Reference and DynamoDB PartiQL IAM documentation. | **ACCEPT WITH RATIONALE — not a valid IAM-action-name gap.** | Owner disposition recorded; independent reviewer confirmation still required by dossier. |
| P1 M2 — missing-key behavior | Same owner disposition record [7396222272](https://github.com/escorpioantares66-cmyk/github-practice-ai/issues/63#issuecomment-7396222272), including IAM condition-operator semantics. | **ACCEPT WITH RATIONALE — missing key makes the negated condition evaluate true.** | Owner disposition recorded; independent reviewer confirmation still required by dossier. |
| P2 implementation | PR #66 broker/client, mTLS, fixed routes, strict schemas, broker-side validator, and publisher routing; implementation package above. | Implemented; deployed workload isolation not proven. | Implementation evidence present; independent review and deployment gates open. |
| P2 M1 — validator/transaction TOCTOU | Owner disposition in Issue #63 comment [7396222986](https://github.com/escorpioantares66-cmyk/github-practice-ai/issues/63#issuecomment-7396222986); separate live DynamoDB plan. | **CODE-LEVEL MITIGATION ACCEPTED; LIVE CONCURRENCY QUALIFICATION OPEN.** | Not closed; live evidence requires separate explicit AWS authorization. |
| P2 M2 — bootstrap separation | PR #67 exact head `47ed122bd70976575306f937cd2aa07d91eba84a`; Issue #63 comment [7396408967](https://github.com/escorpioantares66-cmyk/github-practice-ai/issues/63#issuecomment-7396408967). | **CODE-LEVEL SEPARATION PASS.** Explicit client injection does not prove principal identity or effective IAM. | Code evidence present; independent confirmation and deployed principal/IAM evidence open. |
| P2 N1 — TLS accept-loop stall | PR #67 substantive technical review recorded in Issue #63 comment [7396131540](https://github.com/escorpioantares66-cmyk/github-practice-ai/issues/63#issuecomment-7396131540). | **PASS WITH NON-BLOCKING FINDINGS** at historical SHA `a58cfa27739126478e7f7bedb4e2df8d22c1e942`; connection/thread exhaustion and timeout cleanup follow-ups remain. | Technical review recorded; dossier-required distinct independent review remains open. |
| PR #67 exact-head CI | Head `47ed122bd70976575306f937cd2aa07d91eba84a`; hardened run [47233380567](https://github.com/escorpioantares66-cmyk/github-practice-ai/actions/runs/47233380567) and Linux checkpoint run [47233380242](https://github.com/escorpioantares66-cmyk/github-practice-ai/actions/runs/47233380242). All seven hardened matrix/transport jobs and the Linux checkpoint job succeeded. | **PASS for recorded PR #67 head.** However, compare against the updated base reports `diverged`, `ahead_by=9`, `behind_by=1`, with merge base still `92191e610…`; the base branch is now `34fa625…`. The existing successful runs predate that base movement, so stacked-PR integration validation is not yet current. | Branch synchronization/revalidation remains open; do not claim the current stacked diff is validated. |
| PR #66 exact-head CI | Final head `34fa625e01e8a11f178bc3f36bfab43827c54417`; hardened run [47266008865](https://github.com/escorpioantares66-cmyk/github-practice-ai/actions/runs/47266008865) and Linux checkpoint run [47266008822](https://github.com/escorpioantares66-cmyk/github-practice-ai/actions/runs/47266008822). All seven hardened matrix/transport jobs and the Linux checkpoint job completed successfully. | **PASS — exact-head CI green** at PR #66 final head. | Satisfied for PR #66 head. |
| Independent reviewer | Existing P1/P2 review records and owner adjudications use repository-owner identity. | Dossier's distinct second reviewer requirement is **NOT SATISFIED**. | Blocks live-testing authorization. |
| Q1–Q4 live qualification | No AWS resources, policy attachments, bootstrap, IAM simulation/effective permission evaluation, live DynamoDB, or cryptographic custody qualification performed. | All remain OPEN by design. | Live qualification not authorized. |
| Live-test authorization instrument | No target account/Region, disposable resource inventory, allowed-operation scope, limits, operator, or cleanup authority has been authorized. | Not prepared/approved. | Blocks live testing. |

## 3. Exact-head correction and verification caveat

PR #66's prior exact-head failure was isolated in the generated test certificate chain: modern OpenSSL rejected the test certificate because it lacked X.509 Authority Key Identifier / Subject Key Identifier extensions. The same fixture correction already exists on the stacked PR #67 branch. To make the PR #66 baseline independently testable, the fixture-only correction was ported to PR #66 branch in commit `34fa625e01e8a11f178bc3f36bfab43827c54417`. It adds SKI and issuer-derived AKI extensions; it does not disable TLS verification or change production code.

Follow-up verification confirms PR #66 exact-head CI is now green: hardened run `47266008865` completed successfully across Python 3.11–3.14 build/test/coverage/lint/security/package jobs and Python 3.13–3.15 SDK transport jobs; Linux checkpoint run `47266008822` also succeeded. PR #67 remains open, draft, and unmerged at `47ed122…`. Comparing its head against its updated base (`34fa625…`) reports `diverged`, nine commits ahead and one behind, with the prior `92191e610…` still the merge base. Its recorded successful CI runs (`47233380567`, `47233380242`) are on the exact PR #67 head but predate the base movement; they do not establish validation of the current stacked integration state.

## 4. Reviewer independence boundary

The owner-authored review/adjudication records are retained as legitimate owner dispositions. They are not relabelled as a second independent reviewer. The dossier explicitly requires a distinct reviewer identity for P1, P2, and N1. That review must identify the reviewer, reviewed SHA(s), scope, verdict, findings, and evidence links. No identity is fabricated and no self-review is counted as independent.

## 5. Remaining actions before authorization

1. PR #66 exact-head CI is complete and green at `34fa625e01e8a11f178bc3f36bfab43827c54417` (runs `47266008865` and `47266008822`).
2. Resolve PR #67's stacked-branch divergence deliberately: its base is `34fa625…`, its head is `47ed122…`, and compare reports nine commits ahead / one behind. Do not merge or force-update branches as a shortcut; determine the intended stacked-PR synchronization strategy first.
3. After the PR #67 base relationship is reconciled, obtain current integration CI evidence for the resulting exact diff/head.
4. Obtain the distinct independent reviewer required by the dossier to review P1 policy and P2 broker/security, including PR #66 final head `34fa625…`, PR #67 final head, P2 M2 separation, and N1 lifecycle/resource-exhaustion observations.
5. Record the independent reviewer’s separate P1, P2, and N1 verdicts and disposition any new findings.
6. Only after items 1–5 are complete, prepare the separate live-test authorization instrument required by the governing plan. Do not use this register or the P2 M1 sub-plan as authorization.
7. Keep Q1–Q4 live execution unstarted until explicit authorization is issued and all scope/stop/cleanup controls are approved.

## 6. Safety status

- No AWS API call, resource provisioning, IAM simulation/attachment/change, role assumption, credential change, bootstrap, deployment, or live DynamoDB test was performed by this register.
- No PR was merged or closed.
- PR #67 is to remain open, draft, and unmerged.
- P2 M1 live qualification remains separate from PR #67 code-only remediation and is not authorized.
- The governing dossier verdict remains **NOT READY FOR AUTHORIZATION OF ANY LIVE TESTING**.


## PR #67 stacked-branch synchronization — 2026-12-04

The one-commit-behind relationship was resolved without rebasing, force-pushing, changing PR #67's base branch, or merging either pull request.

- Updated PR #66 base head: `34fa625e01e8a11f178bc3f36bfab43827c54417`.
- Prior reviewed PR #67 head: `47ed122bd70976575306f937cd2aa07d91eba84a`.
- New PR #67 synchronization head: `4980d3acdd1169adb59fc7bc9536f4ed86caf585`.
- Synchronization commit has two parents in order: PR #66 base `34fa625…`, then prior PR #67 head `47ed122…`.
- The synchronization commit reuses the exact prior PR #67 tree SHA `95b48ca5780cb82561d6a344133c0f82f2c049fc`; no implementation or test-file tree content was changed by the synchronization commit.
- PR #66's only added commit is the generated TLS test-certificate key-identifier fixture correction. PR #67 already contains the equivalent SKI/AKI fixture correction; the exact-head raw file was checked to confirm both the fixture correction and PR #67's TLS handshake regression test are present.
- Git compare now reports `ahead`, `ahead_by=10`, `behind_by=0`; merge base is the updated PR #66 head `34fa625…`.
- Branch update was a non-force fast-forward with expected old head `47ed122…`.
- PR #67 remains open, draft, and unmerged. No PR merge was performed.

### Synchronization-head CI

- Hardened CI run [47271489217](https://github.com/escorpioantares66-cmyk/github-practice-ai/actions/runs/47271489217): **PASS**; all seven jobs completed successfully (Python 3.11–3.14 build/test/coverage/lint/security/package jobs and Python 3.13–3.15 SDK transport jobs).
- Linux checkpoint proof run [47271489321](https://github.com/escorpioantares66-cmyk/github-practice-ai/actions/runs/47271489321): **PASS**.
- The synchronized PR #67 exact head `4980d3acdd1169adb59fc7bc9536f4ed86caf585` is CI-green. Earlier head checks remain historical evidence only.

This synchronization changes commit ancestry only. It does not satisfy the independent-review gate or authorize AWS/live testing.
