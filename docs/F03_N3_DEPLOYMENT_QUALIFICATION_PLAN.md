# F-03 N3 Deployment Qualification Plan

- **Status:** Proposed plan; no AWS qualification has been performed.
- **Tracking:** [Issue #63](https://github.com/escorpioantares66-cmyk/github-practice-ai/issues/63)
- **Implementation under qualification:** PR #64, reviewed at SHA 980e3c54c4c75749a116306a026136c60da3a34b.
- **Implementation baseline:** PR #62 at SHA 3794662fc4bf5e1a5eb1ae474a089a902cb1ead6.
- **Review record:** [PR #64 final conditional-pass review](https://github.com/escorpioantares66-cmyk/github-practice-ai/pull/64#pullrequestreview-6158788347).
- **Scope:** Qualification planning and evidence criteria only. This document does not authorize AWS provisioning, IAM changes, bootstrap, deployment, merge, or production enablement.

## 1. Purpose and decision boundary

This plan defines the evidence required to close the four deployment qualification gates tracked by Issue #63. It addresses actual AWS transaction behaviour, effective authorization, bootstrap/runtime separation, and independent publisher/custodian cryptographic authority.

The conditional-pass review of PR #64 is limited to the non-deployment remediation scope. Repository tests and GitHub Actions do not establish real DynamoDB behaviour, effective AWS permissions, principal separation, or independent cryptographic authority.

**Qualification is not production authorization.** Passing these gates may support a separate merge or deployment decision; it does not make that decision automatically.

## 2. Frozen baseline and change control

The reviewed PR #64 head is:

- 980e3c54c4c75749a116306a026136c60da3a34b

The PR #62 implementation baseline is:

- 3794662fc4bf5e1a5eb1ae474a089a902cb1ead6

Before qualification begins:

1. Re-read PR #64 and confirm its current head SHA and open/unmerged state.
2. Confirm the implementation under test is the reviewed SHA. If it has changed, record the new SHA and obtain review of the changed scope before relying on prior evidence.
3. Record the test harness, SDK/runtime versions, AWS account and Region, table names, policy versions, role ARNs, and timestamps.
4. Use a dedicated disposable qualification account or isolated environment, never production data or production identities.
5. Preserve raw outputs and relevant service audit evidence with timestamps and integrity hashes.

Changes to implementation, policy, schema, identity, or verifier configuration after a gate passes invalidate affected evidence until impact is assessed and tests are repeated.

## 3. Authorization and safety boundaries

This plan does **not** authorize:
- Creating or modifying AWS accounts, roles, policies, tables, keys, or other resources.
- Attaching or changing IAM policies or trust relationships.
- Running genesis/bootstrap or initializing a live anchor.
- Deploying the publisher runtime or enabling publication.
- Merging PR #64 or enabling production use.
- Using production credentials, data, or cryptographic keys.

Execution requires separate explicit authorization defining the target account/Region, resource scope, identities, permitted operations, limits, operator, and cleanup authority. Stop if the target cannot be positively identified as isolated and disposable.

Use least-privilege, short-lived test credentials. Never put credentials or private key material in source control, issue comments, CI logs, or evidence artifacts. Preserve evidence before cleanup.

## 4. Qualification gates and acceptance criteria

Each gate is independent. A gate is **PASS** only when its required evidence is linked from Issue #63, acceptance criteria are met, and the result is reviewed. Otherwise it remains OPEN or is marked FAIL. Documentation, static template checks, mocks, and unit tests alone do not qualify a deployment gate.

### Q1 — Effective IAM permissions and direct-write bypass

**Objective:** Prove that the actual publisher runtime identity cannot mutate anchor, intent, or CURRENT rows through direct write APIs, and can perform only the intended transaction path.

**Procedure**
1. Identify the qualification account, Region, table ARNs, publisher runtime role, and every credential/assumption path.
2. Collect the effective authorization context: identity policies, trust policies, resource policies, permissions boundaries, session policies, SCPs, and endpoint policies where applicable.
3. Evaluate permissions for both protected tables and relevant actions, including direct Put/Update/Delete and batch-write APIs, plus intended reads and TransactWriteItems.
4. Attempt prohibited direct mutations with the actual runtime role in the isolated environment, including single-item and batch variants where supported.
5. Verify intended transaction operations are allowed only for intended resources; verify unrelated resources are denied.
6. Inspect CloudTrail or equivalent service-side evidence for caller identity, action, resource, and outcome.
7. Repeat through each supported runtime credential acquisition path.

**Acceptance criteria**
- Every direct row-mutation path against both protected tables is denied to the publisher runtime role.
- Required read and transaction operations are allowed only within intended resource scope.
- No role assumption, wildcard resource, inherited permission, resource policy, or policy layer reintroduces a bypass.
- Service-side evidence matches expected callers and outcomes.
- Exact role and policy versions tested are recorded.

**Evidence**
- Sanitized account/Region, role, and table inventory.
- Effective-policy evaluations and policy documents/version identifiers.
- Action × resource test matrix with expected and observed results.
- Sanitized service-side evidence for representative allowed and denied attempts.
- Reviewer conclusion and residual limitations.

**Fail/stop:** Any direct mutation succeeds; effective permissions cannot be reconstructed; an identity path is untested; or environment isolation is uncertain.

### Q2 — Bootstrap/runtime principal separation

**Objective:** Prove genesis/bootstrap authority is separate from ordinary publisher runtime authority, and runtime credentials cannot acquire or exercise bootstrap privileges.

**Procedure**
1. Inventory bootstrap, publisher runtime, operator, and break-glass identities.
2. Document trust relationships, credential issuance, session duration, approval/MFA controls where applicable, and role-assumption paths.
3. Verify the runtime role cannot assume the bootstrap identity and has no bootstrap permissions.
4. Verify bootstrap credentials are unavailable to the runtime process, environment, task role, instance profile, and credential chain.
5. Attempt bootstrap actions using runtime credentials and confirm denial.
6. Verify the bootstrap identity can perform only explicitly scoped genesis actions in the disposable environment.
7. Verify bootstrap authority is not retained, passed to, or automatically assumed by runtime after initialization.
8. Inspect audit events and review emergency/recovery paths for privilege collapse.

**Acceptance criteria**
- Runtime cannot assume, retrieve, or exercise bootstrap credentials or permissions.
- Bootstrap is separately controlled and limited to approved genesis operations.
- Runtime remains within its runtime policy boundary.
- Audit evidence distinguishes bootstrap from runtime activity.
- No shared long-lived credential or hidden fallback bridges the identities.

**Evidence**
- Principal and trust-relationship diagram.
- Sanitized IAM role/trust policies and permission evaluations.
- Runtime credential-chain review.
- Negative assumption/bootstrap tests and service-side audit evidence.
- Reviewer sign-off on emergency access.

**Fail/stop:** Runtime can obtain bootstrap authority; bootstrap credentials are accessible to runtime; shared credentials prevent attribution; or bootstrap actions are not bounded.

### Q3 — Real DynamoDB transaction qualification

**Objective:** Verify atomicity, conditional-write, concurrency, cancellation, and ambiguous-outcome assumptions against actual DynamoDB rather than only the deterministic transaction model.

**Preconditions**
- Disposable tables matching required key schema, item shapes, and relevant configuration.
- Recorded AWS Region, table ARNs, SDK/runtime versions, retry settings, and transaction client settings.
- Isolated test identities with only required permissions.
- A harness capable of injecting client-side response loss without changing server-side transaction semantics.

**Scenario matrix**

| Scenario | Exercise | Required observation |
|---|---|---|
| Reservation atomicity | Reserve intent while checking exact anchor generation and JSON payload. | Intent and CURRENT appear together, or neither is committed. |
| Concurrent reservation | Competing distinct intent IDs reserve the same store/current slot. | Exactly one wins; CURRENT identifies that intent and token. |
| Commit vs fence | Race valid commit against valid fence for one OPEN intent. | At most one terminal transition succeeds; anchor advances only on commit. |
| Delayed commit | Attempt commit after fence, abandonment, or replacement. | Conditional transaction fails; stale attempt does not advance anchor. |
| Exact anchor condition | Keep generation constant but alter stored anchor JSON. | Condition rejects mismatched bytes. |
| Transaction cancellation | Exercise conditional-check and transaction cancellation outcomes. | Caller classifies safely and reconciles; no blind retry. |
| Lost reservation response | Service commits reservation, client response is suppressed. | Strongly consistent reads recover exact still-OPEN reservation without a second reservation. |
| Lost commit response | Service commits, client response is suppressed. | Reconciliation establishes COMMITTED only from exact proof hash and proposed anchor generation/payload. |
| Lost fence/abandon response | Service commits terminal transition, response is suppressed. | Reconciliation establishes exact terminal state and proof hash. |
| Request-token window | Repeat operation after the 10-minute ClientRequestToken window. | Durable intent state and conditional writes, not token retention, prevent duplicate/conflicting transitions. |
| Token progression / ABA | Fence/abandon and create successive intents. | Fencing counter progresses monotonically and is never reset or reused. |
| Replay/conflicting replay | Replay identical proof, then conflicting proof for same transition. | Identical replay follows documented reconciliation; conflicting replay fails closed. |

For every scenario, record initial state and inputs, execute and timestamp operations, read back authoritative state with strongly consistent reads where supported, compare anchor/intent/CURRENT records against invariants, and preserve sanitized service responses and logs. Repeat race scenarios and record iteration counts and failures. Distinguish client-observed errors from confirmed service-side outcomes.

**Acceptance criteria**
- All atomicity and conditional-write invariants in the implementation document hold against real DynamoDB.
- No race permits two current reservations or stale anchor advancement.
- Ambiguous outcomes reconcile only from authoritative persisted state; unresolved outcomes fail closed.
- Cancellation responses are classified without assuming every cancellation has the same cause.
- Durable recovery works independently of the 10-minute request-token window.
- Fencing counters/tokens remain monotonic across terminal transitions and replacement intents.
- Service-specific assumptions are evidenced and documented.

**Evidence**
- Sanitized table definitions/configuration.
- Exact SDK/runtime and harness versions.
- Scenario results, iteration counts, timestamps, and request IDs.
- Sanitized DynamoDB responses and consistent-read snapshots.
- Injected response-loss logs.
- Defect records, fixes, rerun results, and independent reviewer conclusion.

**Fail/stop:** Any invariant violation, unexpected stale write, unreconciled ambiguous outcome, undocumented service assumption, or use of production resources.

### Q4 — Independent publisher/custodian cryptographic authority

**Objective:** Establish that publisher authorization and custodian attestation use genuinely independent cryptographic authorities, not merely different callback objects.

**Procedure**
1. Define publisher signing and custodian receipt/quorum authorities.
2. Define trust roots, accepted algorithms/key types, identity mapping, key identifiers, rotation, and revocation.
3. Use test keys and test trust roots only.
4. Verify distinct key material and independently controlled trust roots or authorization paths.
5. Review separate custody and administrative control, access controls, and audit trails.
6. Confirm configured verifier identities map to the intended authorities and reject missing, duplicate, or mis-mapped trust configuration.
7. Test correct and incorrect action, store ID, intent ID, expected generation, transition version, fencing token, exact anchor JSON hashes, freshness, and nonce claims.
8. Test invalid signatures, wrong authority/key ID, malformed or out-of-scope claims, stale/future timestamps, replay, revoked keys, and rotated keys.
9. Demonstrate that publisher-only compromise cannot create a valid custodian attestation, and vice versa, under the documented trust model.
10. Verify rotation/revocation effects within documented operational bounds, including cached verifier/configuration behaviour.
11. Record public key fingerprints/key IDs and trust configuration identifiers only; never record private keys or secrets.

**Acceptance criteria**
- Publisher and custodian use distinct key material with independent custody/control.
- Trust roots or authorization paths are independently governed and auditable.
- Each verifier validates only its assigned authority.
- Proof claims are cryptographically bound to exact transition scope and freshness requirements.
- Replay, revocation, rotation, and misconfiguration tests fail closed.
- Evidence demonstrates operational independence, not merely different names or object identities.

**Evidence**
- Trust-boundary and key-custody design.
- Public key fingerprints/key IDs and trust-root identifiers.
- Sanitized verifier configuration and authority mapping.
- Positive/negative signature and receipt test results.
- Rotation/revocation exercise results and audit records.
- Independent security review of the compromise-separation argument.

**Fail/stop:** Shared private key material or uncontrolled shared custody; one authority can mint both attestations; verifier mapping/revocation is ambiguous; or private key material is exposed.

## 5. Execution order and dependencies

Recommended order:

1. **Q1 — Effective IAM and bypass verification.** Establish the actual authorization boundary.
2. **Q2 — Bootstrap/runtime separation.** Confirm runtime cannot obtain genesis authority.
3. **Q3 — DynamoDB transaction qualification.** Exercise the service after identities and permissions are bounded.
4. **Q4 — Cryptographic authority qualification.** Establish independent keys, trust paths, custody, rotation, and revocation.
5. **Integrated adversarial run.** With Q1–Q4 individually passing, test the exact intended runtime identity, tables, and test trust configuration. Include unauthorized direct-write attempts, stale commit after fence, concurrent reservation, ambiguous response recovery, and invalid/revoked custodian proof.

This ordering is a risk-control recommendation, not a claim that all gates are technically independent. If environment dependencies require another order, document why and preserve prerequisite controls.

## 6. Evidence record and status tracking

Maintain one evidence bundle per gate and link it from Issue #63. Each bundle must include:
- Gate ID and scope.
- Exact implementation SHA and configuration/policy versions.
- Environment identity (account, Region, resource identifiers; redact sensitive values in public records).
- Operator, reviewer, and start/end timestamps.
- Procedure and expected outcomes.
- Actual results, including failures and retries.
- Raw evidence locations and integrity hashes.
- Deviations, limitations, defects, and remediation links.
- Explicit PASS / FAIL / OPEN decision with reviewer rationale.

Use this status table in Issue #63; update only after evidence review:

| Gate | Current status | Closure condition |
|---|---|---|
| Q1 — Effective IAM / direct-write bypass | OPEN | Direct mutations denied; intended permissions scoped and independently verified. |
| Q2 — Bootstrap/runtime separation | OPEN | Runtime cannot obtain bootstrap authority; bootstrap is separately controlled and auditable. |
| Q3 — Real DynamoDB qualification | OPEN | Required transaction, race, cancellation, recovery, and fencing scenarios pass against the real service. |
| Q4 — Cryptographic trust separation | OPEN | Independent keys, trust roots/paths, custody, rotation, revocation, and negative tests evidenced. |

No gate is passed by this plan. No AWS qualification is claimed to have been executed.

## 7. Integrated qualification exit criteria

Integrated qualification is complete only when:
1. Q1–Q4 each have reviewed PASS decisions and complete evidence bundles.
2. The integrated adversarial run passes with the exact intended configuration and identities.
3. No unresolved Critical or High security findings remain in the qualified scope.
4. Medium/Low findings are remediated or have explicit, reviewed risk acceptance by the authorized owner.
5. Exact implementation SHA and relevant configuration versions are frozen and recorded.
6. Exclusions and residual risks are stated clearly.

After qualification, prepare separate decision records for:
- Whether PR #64 is eligible to merge.
- Whether deployment to a non-production environment is authorized.
- Whether production enablement is authorized.

These are separate decisions requiring explicit approval. Passing qualification does not authorize any of them.

## 8. Current disposition

- PR #64 remains open and unmerged.
- The reviewed PR #64 SHA remains the reference baseline unless a new SHA is explicitly reviewed.
- Q1–Q4 remain OPEN until evidence is produced and reviewed.
- This plan creates or modifies no AWS resources, IAM policies, bootstrap state, or deployed runtime.
- Production enablement remains blocked pending qualification and a separate authorization decision.
