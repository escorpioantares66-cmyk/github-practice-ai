# F-03 N3 Independent Human Review Guide

**Review target:** PR #66 — F-03 N3 P1 IAM policy split and P2 protected broker  
**Repository:** `escorpioantares66-cmyk/github-practice-ai`  
**PR:** https://github.com/escorpioantares66-cmyk/github-practice-ai/pull/66  
**Tracker:** https://github.com/escorpioantares66-cmyk/github-practice-ai/issues/63  
**Review status:** OPEN — independent reviewers have not yet been identified  
**Required target SHA:** the exact final PR head recorded when the review is requested. Do not rely on historical SHAs in older comments or this document.

## 1. Purpose and independence

This package asks for two distinct human assessments:

1. **P1 — DynamoDB IAM policy correctness and least privilege.**
2. **P2 — Broker boundary, publisher integration, and application security.**

Prefer two reviewers with complementary expertise. P1 should be reviewed by someone experienced with AWS IAM, DynamoDB transactions, and CloudFormation. P2 should be reviewed by someone experienced with Python service security, TLS/mTLS, authentication boundaries, and distributed-system failure handling.

A reviewer must be independent of the implementation being reviewed. The author of the implementation, an automated code-review model, or a reviewer who only reads this guide does not satisfy the independent-human-review gate. Reviewers must inspect the code and evidence at the exact target SHA.

A single person may cover both tracks only if they have demonstrable competence in both domains and explicitly submit separate P1 and P2 verdicts. Do not treat a review of one track as approval of the other.

## 2. Scope and evidence to inspect

Start from the PR diff against its stated base. Inspect the complete files, not only the diff.

### P1 — IAM policy and infrastructure

- `infra/monotonic-anchor/publication-intent-runtime-policy.yaml`
- `infra/monotonic-anchor/publication-intent-publisher-read-policy.yaml`
- `infra/monotonic-anchor/publication-intent-broker-role.yaml`
- `tests/test_publication_intent_transactions.py`
- `docs/F03_N3_P1_P2_IMPLEMENTATION.md`

### P2 — Broker and publisher security boundary

- `stage2_sdk_ai/publication_intent_broker.py`
- `stage2_sdk_ai/dynamodb_monotonic_anchor.py`
- `tests/test_publication_intent_broker.py`
- `tests/test_publication_intent_transactions.py`
- the three infrastructure templates listed in the P1 scope
- `docs/F03_N3_P1_P2_IMPLEMENTATION.md`

Inspect related call sites, configuration, validators, and tests where needed to establish whether the documented trust boundaries hold. The lists above are minimum entry points, not a restriction on review scope.

## 3. P1 review instructions

Review the policy as an authorization design, not merely as YAML that parses.

### 3.1 Action and resource correctness

- Verify every DynamoDB, IAM, and STS action against the current AWS Service Authorization Reference.
- Verify resource-level support and exact table ARN scope for each action.
- Confirm that the publisher Allow is limited to the intended strongly consistent anchor read.
- Confirm that publisher explicit Deny statements cover the protected tables and all relevant transaction-member, direct-write, batch-write, and PartiQL mutation paths.
- Confirm that publisher role-assumption and pass-role denials target the exact broker role and assess whether other credential or privilege-escalation paths remain.
- Confirm the broker Allow set is exactly the minimum required by the implemented transaction adapter. In particular, do not assume a transaction API name is itself a valid IAM action.
- Review all Deny statements, including their behavior when a condition key is absent or has an unexpected value. Consider policy interaction with identity policies, resource policies, permissions boundaries, session policies, and SCPs conceptually; do not claim effective authorization from this repository alone.

### 3.2 `dynamodb:EnclosingOperation` — explicitly unresolved

The implementation documentation records an uncertainty between the DynamoDB transaction IAM guidance and the DynamoDB Service Authorization Reference's action/condition-key table. The current policy applies `dynamodb:EnclosingOperation` to the `PutItem` transaction-member Allow and does not apply it to the separately scoped `ConditionCheckItem` statement.

The reviewer must independently determine and document:

- Whether the key is supported for each action to which it is applied, using current authoritative AWS documentation.
- Whether the key is single-valued or multivalued in the relevant request context and whether the selected IAM condition operator/set qualifier is correct.
- Whether the Allow condition and corresponding explicit Deny behave as intended for transaction and nontransaction contexts, including when the key is absent.
- Whether the policy can accidentally permit direct nontransactional writes or deny required transaction members.
- Whether the documented transaction semantics are consistent with the adapter's actual request shape.

Do not simply repeat the implementation's interpretation. If authoritative documentation remains ambiguous, record the ambiguity as a blocking finding and specify exactly what AWS-side evidence would be required later. This repository review must not attempt to resolve the ambiguity by making live AWS calls.

### 3.3 Static policy and template checks

- Inspect the offline CloudFormation validation and static IAM policy validation evidence, if present at the target SHA.
- Confirm the tests parse YAML and assert policy semantics rather than relying only on text fragments.
- Identify gaps that require a dedicated policy linter, CloudFormation validator, or a later AWS qualification step.
- Separate syntax/schema validity from semantic least-privilege correctness.

## 4. P2 review instructions

Evaluate whether an untrusted publisher can cause the broker to perform an unauthorized state transition or gain access to the broker's authority.

### 4.1 Request and dispatch boundary

- Confirm the publisher cannot submit arbitrary DynamoDB transaction payloads, table names, keys, expressions, or conditions.
- Confirm the broker exposes only the fixed lifecycle operations and dispatches each operation to the intended adapter method.
- Inspect exact schema validation, unknown/extra field rejection, type/range validation, request-size limits, content-type handling, malformed JSON behavior, and unknown-route behavior.
- Verify that failures, conflicts, and timeouts fail closed and are not converted into successful state transitions.
- Review idempotency, replay, concurrency, stale-generation, and duplicate-request behavior across open, commit, fence, and abandon.

### 4.2 Authentication and transport

- Verify server certificate validation, client certificate validation, certificate pinning, TLS minimum version, and how pins/CA roots are provisioned and rotated.
- Verify no redirect-following or downgrade path bypasses the intended TLS/authentication checks.
- Check whether certificate identity is bound to the intended publisher workload and whether a CA-valid but unauthorized client is rejected.
- Inspect secret handling, private-key permissions, credential sources, logging, exception paths, and whether request/proof material or secrets can leak.
- Distinguish code-enforced mTLS from deployment assumptions such as network isolation, workload identity, secret mounts, and host separation.

### 4.3 Broker-side authorization and state validation

- Confirm authorization-critical validation occurs inside the broker trust boundary, not solely in publisher code.
- Inspect the configured anchor-advancement validator and its use of strongly consistent anchor reads and trusted audit-history/checkpoint context.
- Verify expected generation, candidate checkpoint, authority, and anchor fields are validated against trusted state.
- Determine whether any test-only permissive callback or in-process adapter can accidentally be used by production composition.
- Inspect the publisher's `DynamoDBAnchorStore.advance` path and verify it cannot fall back to a local transaction adapter or acquire broker credentials.
- Review race conditions between validation and transaction execution and whether the transaction conditions enforce the required compare-and-swap semantics.

### 4.4 Deployment assumptions

The templates and application code do not prove deployed isolation. Explicitly list evidence still needed for separate workload identity, credential isolation, metadata-service access, network controls, secret distribution, trust-policy correctness, and operational monitoring. Do not mark these as code-proven merely because the implementation document requires them.

## 5. Test and evidence expectations

- Inspect the exact-head GitHub Actions run(s), their job conclusions, and relevant test output.
- Record the exact commit SHA reviewed and the workflow run IDs inspected.
- Check whether all relevant tests actually execute in CI. A passing general CI workflow is not proof of IAM effective permissions, deployed mTLS configuration, or real DynamoDB behavior.
- Reproduce or independently inspect focused tests where feasible. Report test commands and outcomes.
- Note skipped, experimental, or `continue-on-error` jobs and explain whether they affect the verdict.
- Do not infer that a prior SHA's green CI applies to a later commit.

## 6. Required verdicts and finding format

Submit separate verdicts:

- **PASS:** no blocking findings within the review scope; residual limitations are explicit.
- **CONDITIONAL PASS:** no known exploitable blocker, but clearly enumerated conditions must be satisfied before the relevant gate can close. Issue #63 must remain open until conditions are accepted.
- **FAIL:** one or more blocking correctness, security, or evidence findings remain.

For every finding include:

- Severity: Critical / High / Medium / Low / Informational.
- Exact file path and line range at the reviewed SHA.
- Reproduction or reasoning, impact, and concrete remediation.
- Whether it blocks P1, P2, both, or neither.
- Evidence inspected and any assumptions.

A review must identify the reviewer, date, expertise relevant to the track, exact SHA, verdict, findings, test evidence, and residual risks. Use `F03_N3_REVIEW_REPORT_TEMPLATE.md` for the report.

## 7. How to submit

1. Open PR #66 and confirm its current head SHA. If it differs from the SHA supplied in the review request, stop and ask which revision to review.
2. Review the relevant scope above at that exact SHA.
3. Submit a GitHub review on PR #66 (or attach a signed report and link it in the PR discussion).
4. Use separate review submissions for P1 and P2 where possible. Clearly label the track in the review title/body.
5. Link the report and findings to Issue #63. Do not close or mark the corresponding prerequisite complete unless the owner accepts the review and all required conditions are satisfied.

## 8. Safety and authority boundaries

This review request does **not** authorize:

- AWS account access, role assumption, policy attachment, policy simulation, Access Analyzer calls, or live DynamoDB operations.
- Creation or modification of AWS resources, credentials, trust policies, or deployments.
- Merging PR #66, changing its base, rebasing, or enabling production use.

AWS-dependent qualification is deliberately deferred to the final stages of repository development and requires separate explicit authorization. The reviewer may recommend specific later qualification tests, but must not perform them under this review request.

PR #66 is to remain draft and unmerged until the required reviews and other release gates are explicitly accepted.
