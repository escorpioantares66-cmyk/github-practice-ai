# P1 Independent Security Review Record — PR #66 (Runtime IAM Policy and Role Separation)

This is the repository record of the independent P1 security review dossier for PR #66. Parts 1–11 reproduce the dossier. Part 12 holds mechanical cross-checks made while recording it, kept separate so nothing in the dossier is silently altered. **Part 12 disputes the technical premise of both Medium findings (M1, M2).**

**This record does not complete P2 and does not authorize AWS changes, policy attachment, role creation, deployment, merge, or live Q1 testing.**

## 1. Review identity

| Field | Value |
|---|---|
| Repository | `escorpioantares66-cmyk/github-practice-ai` |
| Review target | PR #66 — P1 IAM artifacts |
| **Exact commit SHA reviewed** | `92191e610d152e80b2b36b5391cc18444daf3a95` |
| Reviewer (as signed) | `escorpioantares66-cmyk` |
| Review date | 2026-12-04 |
| Review type | Static review only; no AWS operations performed |
| Source dossier | `F03_N3_P1_Independent_Security_Review_PR66.pdf`, SHA-256 `2969d6dfab54a01c25e2cfdbeb9942e1cbb65e21b058290627b308adf5a245ba` |

## 2. Verdict

**PASS WITH NON-BLOCKING FINDINGS.**

The revised P1 artifacts, per the dossier:

- abandon the unsupported standalone `dynamodb:TransactWriteItems` action;
- split the publisher (read-only) from the broker (transaction-scoped ConditionCheck/Put);
- restrict transaction-member permissions with `dynamodb:EnclosingOperation = TransactWriteItems`;
- unconditionally deny `UpdateItem`/`DeleteItem` on the broker, matching the adapter;
- deny batch and PartiQL mutation paths;
- give the broker role a trust policy requiring a specific principal ARN plus ExternalId.

No Critical or High finding was identified that, by itself, grants the publisher write or transaction authority, or allows unintended assumption of the broker role, under the templates as written. Residual issues are Medium and Informational.

## 3. Artifacts reviewed

1. `infra/monotonic-anchor/publication-intent-runtime-policy.yaml` (broker policy)
2. `infra/monotonic-anchor/publication-intent-publisher-read-policy.yaml`
3. `infra/monotonic-anchor/publication-intent-broker-role.yaml`
4. `docs/F03_N3_P1_P2_IMPLEMENTATION.md`

Adapter inspected: `stage2_sdk_ai/publication_intent_transactions.py`. Per the dossier it uses only `get_item` and `transact_write_items` with `Put` and `ConditionCheck` members, and no UpdateItem/DeleteItem members were observed.

## 4. DynamoDB IAM action validation (per dossier)

Compared against AWS "Using IAM with DynamoDB transactions" and the Service Authorization Reference (retrieved 2026-12-04):

- No standalone `dynamodb:TransactWriteItems` Allow is present.
- Broker transaction-member Allow is `ConditionCheckItem` and `PutItem` only, conditioned with `ForAnyValue:StringEquals` / `dynamodb:EnclosingOperation = TransactWriteItems`. This matches AWS Example 2 and the adapter.
- `UpdateItem` and `DeleteItem` are unconditionally denied on the broker.
- Broker `GetItem` Allow matches the adapter's `get_item(..., ConsistentRead=True)`.
- `BatchWriteItem` and PartiQL mutations (`PartiQLDelete`/`Insert`/`Update`) are denied.
- The publisher has only a `GetItem` Allow, plus explicit Denies for `ConditionCheckItem`, `PutItem`/`UpdateItem`/`DeleteItem`, `BatchWriteItem`, and PartiQL mutations.

## 5. Least-privilege assessment (broker runtime policy)

- Allows only the required transaction-member actions under the `EnclosingOperation` condition.
- Allows only `GetItem` for reads; no Query, Scan or BatchGetItem.
- Resources limited to the parameterized `AnchorTableArn` and `IntentTableArn`; no wildcards.
- Unconditional Deny of `UpdateItem` and `DeleteItem`; Deny of `BatchWriteItem` and `PartiQL*` mutations.
- Residual: classic `ExecuteStatement` / `BatchExecuteStatement` / `ExecuteTransaction` names are not in the Deny set (Finding M1).

## 6. Publisher restrictions

The publisher policy grants only `GetItem` on the two tables and explicitly denies the write actions listed above. It also denies `sts:AssumeRole` and `iam:PassRole` on the exact `BrokerRoleArn` parameter.

**Documented limitation.** Explicit Denies apply only within evaluation of this identity policy. They do not prevent another attached identity policy, a resource policy, a permission-boundary misconfiguration, an SCP exception, a session policy, or an alternate credential provider from granting equivalent capability. The AssumeRole/PassRole Denies are defense-in-depth, not a cross-role isolation proof. Live effective-policy evaluation remains a Q1/Q2 requirement.

## 7. Broker role trust policy

- Allows `sts:AssumeRole` only for `Principal AWS = BrokerWorkloadPrincipalArn`, conditioned on `sts:ExternalId = BrokerWorkloadExternalId`.
- Parameter constraints:
  - the principal ARN must match `^arn:[^:]+:iam::[0-9]{12}:role/.+$`;
  - the ExternalId has `MinLength` 16 and `MaxLength` 128, and is `NoEcho`.
- `MaxSessionDuration` is 3600. `ManagedPolicyArns` attaches only the broker runtime policy ARN parameter.
- Template-level residual risk: correctness depends on deployment-time values. The principal must actually be the isolated broker workload identity, and the ExternalId must be high-entropy and known only to that workload. The pattern cannot stop an operator supplying a publisher role ARN.

## 8. Findings

**Critical / High: none identified.**

### Medium

**M1. Incomplete coverage of classic PartiQL/Execute action names in Deny statements.**
Files: `publication-intent-runtime-policy.yaml` (Sid `DenyBatchAndPartiQLMutation`); `publication-intent-publisher-read-policy.yaml` (Sid `DenyPublisherProtectedTableWrites`).
Impact (as stated): the Service Authorization Reference still lists `ExecuteStatement`, `BatchExecuteStatement` and `ExecuteTransaction` alongside `PartiQLDelete`/`Insert`/`Update`. If those names remain independently authorizable, they are not explicitly denied.
Remediation: add `dynamodb:ExecuteStatement`, `dynamodb:BatchExecuteStatement` and `dynamodb:ExecuteTransaction` to both Deny lists, or document intentional reliance on `PartiQL*` only after confirming the current authorization mapping.

**M2. Non-transactional PutItem Deny condition uses `StringNotEquals` only.**
File: `publication-intent-runtime-policy.yaml`, Sid `DenyNonTransactionalItemMutation`, condition `StringNotEquals dynamodb:EnclosingOperation = TransactWriteItems`.
Impact (as stated): when the key is absent (typical for direct `PutItem`), `StringNotEquals` does not match in the usual IAM evaluation model, so the Deny may not fire as a second line of defense. The conditioned Allow still gates `PutItem`, so a direct `PutItem` should still lack an Allow.
Remediation: prefer a Null-based or combined condition, or rely explicitly on the absence of Allow and document that choice. Primary protection remains the conditioned Allow.

### Low / Informational

- **L1.** The publisher AssumeRole/PassRole Denies are identity-policy-local defense-in-depth. Effective isolation requires correct trust, boundaries and credential paths.
- **L2.** No index ARNs in the Resource lists. Acceptable if the adapter never targets indexes (confirmed for the reviewed adapter).
- **L3.** `BrokerWorkloadPrincipalArn` can be set to any matching role ARN, including a publisher role, if operators err. The deployment checklist and independent deployment review should treat principal selection as a controlled step.

## 9. Publisher / broker permission separation

Under the templates as written, assuming they are the only identity policies attached and parameters are correctly bound:

- The publisher cannot Put/Update/Delete/ConditionCheck on the protected tables via this policy, and cannot AssumeRole or PassRole the broker role via this policy.
- The broker can `GetItem`, and can `ConditionCheckItem`/`PutItem` only inside `TransactWriteItems`. Update/Delete, batch and PartiQL mutations are denied.
- Broker role trust is limited to a single parameterized principal plus ExternalId.

This is a sound static expression of the intended separation. **It is not a proof of deployed isolation.**

## 10. Controls unverified until live AWS qualification

- Effective permissions after all identity policies, permission boundaries, SCPs, resource policies and session policies.
- Actual role trust evaluation with real principal ARNs and ExternalId values.
- Credential-provider configuration for publisher and broker workloads (no shared keys, no metadata-endpoint leakage, no publisher-readable broker credentials).
- Absence of alternate write paths (other roles, resource policies, cross-account grants).
- Negative tests: publisher direct Put/`TransactWriteItems` denied; crafted transactions without the broker rejected; publisher AssumeRole to the broker denied.
- Service-side evidence (CloudTrail request parameters, allowed/denied decisions) for representative calls.

## 11. Verification performed by the dossier author, and decision

- Fetched the exact files at `92191e61…`, parsed the YAML (SIDs, Effects, Actions, Resources, Conditions), cross-checked against the AWS DynamoDB transaction IAM guide and Service Authorization Reference (2026-12-04), and traced the adapter's client calls.
- No live IAM simulation, role assumption or AWS API call was performed.
- No unresolved Critical or High finding undermines the intended P1 boundary as expressed in the templates. M1 and M2 "should be remediated or explicitly accepted with rationale before treating P1 as closed in Issue #63".
- P1 may be recorded in Issue #63 only after findings disposition and linkage of this review. P2 and live qualification remain separate open items.

*Signed (as in the source dossier): escorpioantares66-cmyk, Independent Reviewer — P1 IAM Policy & Role Separation, 2026-12-04.*

## 12. Recording notes: mechanical cross-checks

These are not part of the dossier's findings. They were made against the repository and AWS documentation while recording it.

### Verified against the repository at `92191e61…`

| Dossier claim | Result |
|---|---|
| PR #66 head is `92191e61…` | Confirmed (`refs/pull/66/head`). |
| Runtime policy: `GetItem` Allow; `ConditionCheckItem`/`PutItem` Allow under `ForAnyValue:StringEquals EnclosingOperation = TransactWriteItems`; unconditional Deny `UpdateItem`/`DeleteItem`; Deny `BatchWriteItem` and `PartiQLDelete`/`Insert`/`Update`; no standalone `TransactWriteItems` | Confirmed. |
| Publisher policy: `GetItem` only; Denies for `ConditionCheckItem`, Put/Update/Delete, `BatchWriteItem`, `PartiQL*`; Deny `sts:AssumeRole` and `iam:PassRole` on `BrokerRoleArn` | Confirmed. |
| Broker role: single principal plus `sts:ExternalId`; the `AllowedPattern`, ExternalId length and `NoEcho`; `MaxSessionDuration` 3600; one managed policy | Confirmed. |
| L3: any matching role ARN, including a publisher role, is accepted | Confirmed. The pattern is only `^arn:[^:]+:iam::[0-9]{12}:role/.+$`. |
| Adapter transaction members are `Put` and `ConditionCheck` only | Confirmed for `publication_intent_transactions.py`. No Update/Delete members appear in its transaction construction. |

### The premises of both Medium findings are contradicted by AWS documentation

Checked by fetching AWS documentation during recording. This is not a live IAM simulation, and the fetched pages were summarized by a fast model. Confirm with the IAM policy validator or simulator when P1 is closed.

- **M2: the premise appears wrong.** The IAM condition-operators page says: "If the key that you specify in a policy condition is not present in the request context, the values do not match and the condition is *false*. If the policy condition requires that the key is *not* matched, such as `StringNotLike` or `ArnNotLike`, and the right key is not present, the condition is *true*. This logic applies to all condition operators except …IfExists and Null check."
  - By that rule, `StringNotEquals dynamodb:EnclosingOperation = TransactWriteItems` evaluates **true** when the key is absent. The Deny **does** fire for a direct `PutItem`, as the template intends.
  - The dossier's statement that the Deny "may not fire" for key-absent requests is therefore not supported.
  - The same page's example table shows `ForAnyValue:StringEquals` with an absent key as "No match". That means the Allow is correctly gated off for direct calls, as the dossier says.
  - No change appears necessary. A Null-based condition would be harmless, but not required.
- **M1: the premise appears wrong.** The Service Authorization Reference actions table has no actions named `ExecuteStatement`, `BatchExecuteStatement` or `ExecuteTransaction`; those are API operations. The DynamoDB PartiQL IAM page lists four PartiQL actions (`PartiQLSelect`, `PartiQLInsert`, `PartiQLUpdate`, `PartiQLDelete`).
  - The dossier's statement that the reference "still lists" those three names as actions was not supported by what I fetched.
  - The existing `PartiQLDelete`/`Insert`/`Update` Denies appear to cover PartiQL writes.
  - The dossier's own alternative remediation ("document intentional reliance on PartiQL* only after confirming the current authorization mapping") looks like the applicable one.

The dossier asks for M1 and M2 to be "remediated or explicitly accepted with rationale". These checks support acceptance with rationale. That disposition belongs to the reviewer and the repository owner, and this record does not make it.

### Scope not covered by the dossier

PR #66 changes 11 files (+1076/−49) against PR #64. The dossier covers the four artifacts above plus the adapter. It does not mention:

- `stage2_sdk_ai/publication_intent_broker.py` (new, 354 lines) and `tests/test_publication_intent_broker.py` (new, 351 lines). This is the P2 broker implementation. The dossier states it "does not complete P2", so it remains **unreviewed**.
- `stage2_sdk_ai/dynamodb_monotonic_anchor.py` (98 lines changed) and test changes.
- Two CI workflow files. The diff only adds branch names to the trigger lists.

### Other observations

- The anchor store's `bootstrap()` still calls `put_item` directly (one-time genesis, documented as for the separate bootstrap principal only).
  - Both policies deny that call for runtime principals, so the templates and code agree.
  - The bootstrap principal's own policy is not in these artifacts; that is a Q2 matter.
  - This is not a defect, but "only `get_item` and `transact_write_items`" in the dossier is true of the intent adapter, not of the whole anchor module.
- PR #66 is based on PR #64, not on PR #65. It does not contain the PR #65 plan changes.
- *Unverified in this session:* the dossier treats the ExternalId as a secret known only to the broker workload. As far as I know, AWS guidance says an external ID is not a secret and is visible in the role's trust policy to principals who can read the role. If so, it should not be relied on as a credential. The trusted principal ARN is the primary control. Please check this against AWS documentation before relying on it.

**Not performed:** no live AWS, IAM-simulator or DynamoDB testing; no review of the broker module or its tests.

## Sources

- [IAM JSON policy elements: Condition operators](https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_policies_elements_condition_operators.html)
- [IAM security policies with PartiQL for DynamoDB](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/ql-iam.html)
- [Actions, resources, and condition keys for Amazon DynamoDB — Service Authorization Reference](https://docs.aws.amazon.com/service-authorization/latest/reference/list_amazondynamodb.html)
