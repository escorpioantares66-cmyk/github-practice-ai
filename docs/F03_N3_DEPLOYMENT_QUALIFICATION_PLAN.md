# F-03 N3 Deployment Qualification Plan

- **Status:** Proposed plan; no AWS qualification has been performed.
- **Tracking:** [Issue #63](https://github.com/escorpioantares66-cmyk/github-practice-ai/issues/63)
- **Implementation under qualification:** PR #64, reviewed at SHA `980e3c54c4c75749a116306a026136c60da3a34b`.
- **Implementation baseline:** PR #62 at SHA `3794662fc4bf5e1a5eb1ae474a089a902cb1ead6`.
- **Review record:** [PR #64 final conditional-pass review](https://github.com/escorpioantares66-cmyk/github-practice-ai/pull/64#pullrequestreview-6158788347).
- **Scope:** Qualification planning and evidence criteria only. This document does not authorize AWS provisioning, IAM changes, bootstrap, deployment, merge, or production enablement.

## 1. Purpose and decision boundary

This plan defines the evidence required to close the four deployment qualification gates tracked by Issue #63. It addresses actual AWS authorization, bootstrap/runtime separation, DynamoDB transaction behaviour, and independent publisher/custodian cryptographic authority.

The conditional-pass review of PR #64 is limited to the non-deployment remediation scope. Repository tests and GitHub Actions do not establish real DynamoDB behaviour, effective AWS permissions, principal separation, or independent cryptographic authority.

**Qualification is not production authorization.** Passing these gates may support a separate merge or deployment decision; it does not make that decision automatically.

## 2. Frozen baseline and change control

The reviewed PR #64 head is:

- `980e3c54c4c75749a116306a026136c60da3a34b`

The PR #62 implementation baseline is:

- `3794662fc4bf5e1a5eb1ae474a089a902cb1ead6`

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

### Q1 — Effective IAM permissions and transaction-path confinement

**Objective:** Prove that the actual publisher runtime identity cannot mutate anchor, intent, or CURRENT rows through nontransactional write APIs; can perform the intended transactional lifecycle; and cannot use transaction permissions to bypass the adapter's lifecycle invariants.

**Important authorization distinction**

DynamoDB does not authorize `TransactWriteItems` through a standalone `dynamodb:TransactWriteItems` IAM action. The transaction's individual operations are authorized using their underlying item-level actions: `dynamodb:ConditionCheckItem`, `dynamodb:PutItem`, `dynamodb:UpdateItem`, and `dynamodb:DeleteItem`. The `dynamodb:EnclosingOperation` condition key can scope those item permissions to `TransactWriteItems`.

Therefore:

- A policy statement granting `dynamodb:TransactWriteItems` is not a valid substitute for the underlying item-level permissions.
- An unconditional explicit Deny on `PutItem`, `UpdateItem`, or `DeleteItem` also denies those operations when they are members of an otherwise intended transaction.
- Transaction-scoped item permissions can distinguish transaction calls from nontransactional calls. They do **not** validate the business meaning or permitted shape of a transaction. A caller allowed to submit transactions may be able to construct a different transaction against resources/keys within its authorization scope.

The current policy template at the PR #64 baseline must be corrected and reviewed before Q1 execution. This plan does not change that template. The template currently uses the standalone `dynamodb:TransactWriteItems` action and unconditionally denies item-level write actions; do not treat it as a qualified or deployable policy.

**Mandatory Q1 prerequisites — tracked separately in Issue #63**

Q1 live authorization testing is blocked until both prerequisite artifacts are complete and independently reviewed:

- **P1 — Corrected runtime IAM policy template:** replace the unsupported standalone transaction action with the required underlying item-level actions; scope transaction item permissions with the documented `dynamodb:EnclosingOperation` condition; ensure nontransactional, batch, and PartiQL write paths are explicitly denied without blocking intended transaction members. Record the corrected file path, commit SHA, blob SHA, static-validation results, and independent policy-review record in Issue #63.
- **P2 — Enforced transaction-shape boundary:** implement and independently review a trusted broker or equivalent hard enforcement boundary that validates permitted lifecycle operations and transaction shape before any DynamoDB write. The untrusted publisher must not possess direct DynamoDB write credentials or permissions, broker credentials, or an alternate path around validation. Record the component/version, trust boundary, interface contract, credential isolation, negative bypass tests, and independent review in Issue #63.

Both prerequisites are separate tracked deliverables, not merely steps to be performed during live Q1 testing. Until both are linked and marked complete in Issue #63, Q1 remains blocked and no live Q1 authorization test may be counted as qualification evidence.

**Procedure**

1. Identify the qualification account, Region, table ARNs, publisher runtime role, all credential/assumption paths, and every principal that can access the protected records.
2. **Complete P1 before Q1 execution:** correct and statically validate the runtime policy template before creating or attaching any policy (see Mandatory Q1 prerequisites). Replace the unsupported standalone transaction action with the underlying item-level actions required by the adapter, including `ConditionCheckItem` and only the required Put/Update/Delete operations. Scope the intended item-level permissions to `dynamodb:EnclosingOperation = TransactWriteItems` using the documented condition-key semantics.
3. Do not apply an unconditional Deny to item-level actions required inside transactions. If explicit Deny statements are used to make the nontransactional boundary robust against other Allows, condition them so they target calls outside `TransactWriteItems` (for example, absence of the enclosing-operation context); separately deny batch and PartiQL write paths that are not part of the approved adapter protocol. Validate every condition against the current DynamoDB Service Authorization Reference and actual policy evaluation.
4. Re-read the corrected policy and perform static checks for unsupported IAM action names, missing underlying actions, unintended wildcard resources, incorrect table/index ARNs, condition-key typos, and accidental permission expansion. Obtain an independent policy review before any live qualification.
5. Collect the complete effective authorization context: identity policies, trust policies, resource policies, permissions boundaries, session policies, SCPs, VPC endpoint policies where applicable, and credential acquisition paths.
6. Evaluate permissions for both protected tables and relevant APIs. Include direct `PutItem`, `UpdateItem`, `DeleteItem`, `BatchWriteItem`, and applicable PartiQL write operations, plus the intended transactional item actions.
7. With the actual runtime identity in the isolated environment, attempt prohibited nontransactional single-item and batch mutations. Confirm they are denied.
8. Exercise each intended adapter lifecycle transaction (reservation, commit, fence, and abandonment where applicable). Confirm the legitimate transaction is authorized and succeeds when its application-level conditions are valid.
9. Attempt crafted, unauthorized `TransactWriteItems` requests using the runtime identity. Include attempts to modify protected anchor, intent, and CURRENT records outside the adapter's permitted lifecycle transitions, omit or weaken required conditions, target another intent, or bypass the expected state/version/token checks.
10. For each crafted transaction, determine whether IAM itself denies it. Because `dynamodb:EnclosingOperation` does not validate transaction shape or business invariants, a **trusted broker or equivalent independently protected enforcement boundary is mandatory**. Do not make this boundary conditional on observed IAM results. The untrusted publisher must have no direct DynamoDB write permissions or credentials and must not be able to obtain broker credentials, assume the broker role, invoke its underlying write path, alter its validation configuration, or reach an alternate write route. The broker (or equivalent) must expose only validated lifecycle operations and enforce the permitted transaction shape and state/version/token invariants before issuing writes. Independently review and test the enforcement component itself, including credential isolation, configuration control, and negative bypass attempts. IAM transaction scoping remains necessary defense-in-depth but is not a substitute for this boundary.
11. Inspect CloudTrail or equivalent service-side evidence for caller identity, API operation, resource, and outcome. Repeat through every supported runtime credential acquisition path.

**Acceptance criteria**

- The runtime policy template has been corrected, statically validated, and independently reviewed before Q1 execution; the exact policy version tested is recorded.
- The effective permissions deny all tested nontransactional direct-mutation paths against both protected tables, including relevant batch/PartiQL paths.
- Required item-level actions are permitted only for the intended transaction operation and exact resource scope; the policy does not accidentally block valid lifecycle transactions.
- All intended reservation, commit, fence, and abandonment transaction paths succeed when their conditions are valid and fail when their conditions are invalid.
- A trusted broker or equivalent independently protected transaction-shape enforcement boundary is implemented, independently reviewed, and tested; it is mandatory, not conditional. It validates the complete permitted lifecycle operation and transaction shape before writes.
- The publisher has no direct DynamoDB write permissions or credentials and cannot retrieve broker credentials, assume its role, modify its enforcement configuration, invoke its underlying write path, or use an alternate write route.
- Crafted transaction and broker-bypass attempts fail closed under the final deployed identities and configuration; evidence demonstrates that the enforcement boundary—not merely a sample of IAM-denied requests—prevents lifecycle-invariant bypass.
- No role assumption, wildcard resource, inherited permission, resource policy, session policy, or other policy layer reintroduces a bypass.
- Service-side evidence matches expected callers and outcomes.

**Evidence**

- Sanitized account/Region, role, table, mandatory broker/equivalent enforcement component, and credential-path inventory.
- Corrected policy template, static-validation output, independent policy review, deployed policy documents/version identifiers, and effective-policy evaluations.
- Action × resource × enclosing-operation test matrix with expected and observed results.
- Positive evidence for intended lifecycle transactions and negative evidence for direct and crafted transaction attempts.
- Service-side evidence for representative allowed and denied attempts.
- Mandatory broker/equivalent enforcement evidence: trust boundary, interface contract, transaction-shape and lifecycle validation tests, credential isolation, configuration/administrative separation, independent review, and negative bypass tests.
- Reviewer conclusion, limitations, and residual risks.

**Fail/stop:** Any prohibited direct mutation succeeds; the mandatory broker/equivalent boundary is absent, bypassable, not independently reviewed, or unable to validate transaction shape and lifecycle invariants; the publisher has direct write credentials/permissions or an alternate write path; any crafted transaction or broker-bypass attempt succeeds; the intended lifecycle transaction is blocked; effective permissions cannot be reconstructed; an identity path is untested; either mandatory prerequisite P1/P2 is incomplete or unlinked in Issue #63; the policy template remains technically incorrect; or environment isolation is uncertain.

### Q2 — Bootstrap/runtime principal separation

**Objective:** Prove genesis/bootstrap authority is separate from ordinary publisher runtime authority, and runtime credentials cannot acquire or exercise bootstrap privileges.

**Procedure**

1. Inventory bootstrap, publisher runtime, broker (if used), operator, and break-glass identities.
2. Derive a bootstrap action/resource allow-list from the actual genesis procedure. For every permitted action, record the exact resource ARN, required condition, expected state transition, and reason it is necessary. Exclude wildcard resources/actions unless a documented AWS service constraint makes one unavoidable and an independent reviewer accepts the residual scope.
3. Document trust relationships, credential issuance, session duration, approval/MFA controls where applicable, and every role-assumption or credential-provider path.
4. Verify the runtime role cannot assume the bootstrap identity and has no bootstrap permissions, including through resource policies, session policies, inherited roles, or alternate credentials.
5. Verify bootstrap credentials are unavailable to the runtime process, environment, task role, instance profile, build/deployment pipeline, broker, and credential chain.
6. Attempt each bootstrap action using runtime credentials and confirm denial.
7. In the disposable environment, verify the bootstrap identity can perform only the allow-listed genesis actions and cannot perform ordinary runtime lifecycle operations unless explicitly required and separately approved.
8. Define the post-genesis disposition before execution: revoke/disable or remove bootstrap credentials and unnecessary trust; prevent new sessions; and address already-issued sessions using a documented, testable invalidation or expiry control. If a bootstrap role must remain for recovery, keep it disabled or separately gated, with explicit reauthorization, short-lived credentials, and auditable break-glass controls.
9. Verify post-bootstrap runtime operation does not retain, pass, or automatically assume bootstrap authority. Test both newly issued and any still-valid pre-existing sessions within the documented session lifetime.
10. Inspect audit events and review emergency/recovery paths for privilege collapse.

**Acceptance criteria**

- A reviewed, exact bootstrap action/resource allow-list exists and matches the executed genesis procedure.
- Runtime cannot assume, retrieve, or exercise bootstrap credentials or permissions through any tested path.
- Bootstrap is separately controlled, least-privileged, and limited to approved genesis operations.
- Post-genesis credentials and trust are revoked/disabled or retained only behind a separately approved, tested, auditable recovery control; active-session handling is documented and verified.
- Audit evidence distinguishes bootstrap, runtime, broker, and operator activity.
- No shared long-lived credential or hidden fallback bridges the identities.

**Evidence**

- Principal and trust-relationship diagram, including credential-provider and session paths.
- Bootstrap allow-list with action, resource, condition, and justification.
- Sanitized IAM role/trust policies and effective permission evaluations.
- Runtime credential-chain review and negative assumption/bootstrap tests.
- Post-genesis revocation/disablement or retained-recovery-control evidence, including active-session treatment.
- Service-side audit evidence and reviewer sign-off on emergency access.

**Fail/stop:** Runtime can obtain bootstrap authority; bootstrap credentials are accessible to runtime; shared credentials prevent attribution; bootstrap actions exceed the allow-list; or post-genesis authority remains usable without an explicitly reviewed recovery control.

### Q3 — Real DynamoDB transaction qualification

**Objective:** Verify atomicity, conditional-write, concurrency, cancellation, retry, and ambiguous-outcome assumptions against actual DynamoDB rather than only the deterministic transaction model.

**Preconditions**

- Disposable tables matching required key schema, item shapes, and relevant configuration.
- Recorded AWS Region, table ARNs, SDK/runtime and harness versions, retry configuration, and transaction client settings.
- Isolated test identities with only required permissions.
- A harness capable of suppressing client-observed responses after a request reaches the service, without changing server-side transaction semantics.
- A documented retry experiment profile. For response-loss attribution, first use a controlled single-attempt profile (or an equivalent instrumented transport) so automatic SDK retries cannot obscure whether the first request committed. Then run a separate test with the production-intended retry configuration.

**Scenario matrix**

| Scenario | Exercise | Required observation |
|---|---|---|
| Reservation atomicity | Reserve intent while checking exact anchor generation and JSON payload. | Intent and CURRENT appear together, or neither is committed. |
| Concurrent reservation | Competing distinct intent IDs reserve the same store/current slot. | Exactly one wins; CURRENT identifies that intent and token. |
| Commit vs fence | Race valid commit against valid fence for one OPEN intent. | At most one terminal transition succeeds; anchor advances only on commit. |
| Delayed commit | Attempt commit after fence, abandonment, or replacement. | Conditional transaction fails; stale attempt does not advance anchor. |
| Exact anchor condition | Keep generation constant but alter stored anchor JSON. | Condition rejects mismatched bytes. |
| Transaction cancellation | Exercise condition-check and transaction cancellation outcomes. | Caller classifies safely and reconciles; no blind retry. |
| Lost reservation response | Service commits reservation, client response is suppressed. | Strongly consistent reads recover the exact still-OPEN reservation without a second reservation. |
| Lost commit response | Service commits, client response is suppressed. | Reconciliation establishes COMMITTED only from exact proof hash and proposed anchor generation/payload. |
| Lost fence/abandon response | Service commits terminal transition, response is suppressed. | Reconciliation establishes the exact terminal state and proof hash. |
| SDK retry behaviour | Repeat response-loss cases with controlled single-attempt and intended retry profiles. | Attempt count, retry decisions, request IDs, client request token, and final service state distinguish a retry from reconciliation. |
| Request-token window | Repeat an identical request with the same ClientRequestToken inside and after its documented 10-minute idempotency window; separately test changed parameters with a reused token. | Token idempotency is treated as time-bounded request protection, not durable operation identity; persisted intent state and conditions prevent duplicate/conflicting transitions. |
| Token progression / ABA | Fence/abandon and create successive intents. | Fencing counter progresses monotonically and is never reset or reused. |
| Replay/conflicting replay | Replay identical proof, then conflicting proof for same transition. | Identical replay follows documented reconciliation; conflicting replay fails closed. |

For every scenario, record initial state and inputs, operation timestamps, SDK attempt/retry count, client request token, AWS request IDs for each observed attempt, and authoritative final state. Use strongly consistent reads where supported. Compare anchor/intent/CURRENT records against invariants and preserve sanitized service responses and logs. Repeat race scenarios and record iteration counts and failures. Distinguish client-observed errors from confirmed service-side outcomes.

The response-loss harness must state precisely where the response is suppressed (for example, after the service response is received by the test transport but before the caller processes it). Do not label a client timeout as proof that the service committed. Establish commit status from authoritative persisted state and service-side evidence.

**Acceptance criteria**

- All atomicity and conditional-write invariants in the implementation document hold against real DynamoDB.
- No race permits two current reservations or stale anchor advancement.
- Ambiguous outcomes reconcile only from authoritative persisted state; unresolved outcomes fail closed.
- Cancellation responses are classified without assuming every cancellation has the same cause.
- The single-attempt experiment proves response-loss recovery independently of automatic SDK retries; the configured-retry experiment separately proves safe behaviour under the intended SDK retry policy.
- Evidence records each attempt and its request ID where available, retry configuration, retry count, and ClientRequestToken use.
- Durable recovery works independently of the 10-minute request-token window; changed-parameter token reuse is handled safely.
- Fencing counters/tokens remain monotonic across terminal transitions and replacement intents.
- Service-specific assumptions are evidenced and documented.

**Evidence**

- Sanitized table definitions/configuration.
- Exact SDK/runtime, harness, transport, and retry configuration/version.
- Scenario results, iteration counts, timestamps, attempt counts, request IDs, and ClientRequestToken values (or safely redacted identifiers).
- Sanitized DynamoDB responses and strongly consistent read snapshots.
- Injected response-loss logs showing the suppression point.
- Defect records, fixes, rerun results, and independent reviewer conclusion.

**Fail/stop:** Any invariant violation, unexpected stale write, unreconciled ambiguous outcome, unobservable retry behaviour, undocumented service assumption, or use of production resources.

### Q4 — Independent publisher/custodian cryptographic authority

**Objective:** Establish that publisher authorization and custodian attestation use genuinely independent cryptographic authorities and independently governed control domains, not merely different callback objects, key labels, or key IDs.

**Threat model and independence definition**

Before testing, document the compromise domains that the design is intended to separate:

- Publisher signing key or publisher runtime compromise.
- Custodian signing key or custodian verifier compromise.
- Shared operator, administrator, or cloud-account administrator compromise.
- Key-management/control-plane administrator compromise.
- Build, deployment, CI, configuration, or verifier-update supply-chain compromise.
- Shared host, workload, credential-provider, or secrets-access compromise.

For each domain, state which authority it can invoke, which keys it can use or administer, which trust configuration it can change, and whether it can cause both required attestations to validate. Independence means that compromise of either signing authority alone cannot mint the other authority's valid attestation, and that no single routine operator or shared administrative path can silently create or substitute both authorities. If a shared higher-level administrator can control both, that residual common-mode risk must be explicitly identified and either removed or accepted by the authorized risk owner; it must not be described as full independence.

**Procedure**

1. Define publisher signing and custodian receipt/quorum authorities, their distinct responsibilities, and the exact claims each is permitted to attest.
2. Define trust roots, accepted algorithms/key types, identity mapping, key identifiers, rotation, revocation, and verifier configuration ownership.
3. Use test keys and test trust roots only.
4. Verify distinct private key material and independently governed trust roots or authorization paths. Distinct key IDs or verifier callback objects alone are insufficient.
5. Review key custody, administrative control, key creation/deletion/rotation permissions, signing permissions, verifier configuration permissions, and audit trails. Where a managed key service is used, distinguish key-use permissions from key-administration and policy-administration permissions.
6. Map each administrative and operational principal to the compromise domains above. Verify publisher operators cannot administer or invoke custodian signing authority, and custodian operators cannot administer or invoke publisher signing authority, except for explicitly documented and separately approved break-glass procedures.
7. Confirm configured verifier identities map to the intended authorities and reject missing, duplicate, or mis-mapped trust configuration.
8. Test correct and incorrect action, store ID, intent ID, expected generation, transition version, fencing token, exact anchor JSON hashes, freshness, and nonce claims.
9. Test invalid signatures, wrong authority/key ID, malformed or out-of-scope claims, stale/future timestamps, replay, revoked keys, and rotated keys.
10. Demonstrate separately that publisher-only compromise cannot create a valid custodian attestation and custodian-only compromise cannot create a valid publisher authorization, under the documented threat model.
11. Exercise rotation and revocation, including propagation bounds, cached verifier/configuration behaviour, and treatment of in-flight or previously issued proofs.
12. Record public key fingerprints/key IDs and trust configuration identifiers only; never record private keys or secrets.

**Acceptance criteria**

- Publisher and custodian use distinct key material with separately controlled custody.
- Trust roots or authorization paths are independently governed and auditable.
- Key-use, key-administration, trust-root administration, and verifier-configuration permissions are separately identified; any common administrator or common-mode control is disclosed and risk-assessed.
- Each verifier validates only its assigned authority and cannot silently substitute the other authority's trust configuration.
- Proof claims are cryptographically bound to exact transition scope and freshness requirements.
- Replay, revocation, rotation, cache invalidation, and misconfiguration tests fail closed within documented operational bounds.
- Evidence demonstrates operational independence against the stated compromise scenarios, not merely different names, callback objects, key IDs, or key material under common unrestricted control.

**Evidence**

- Threat model and compromise-domain matrix, with each scenario mapped to controls and tests.
- Trust-boundary and key-custody design.
- Public key fingerprints/key IDs and trust-root/configuration identifiers.
- Sanitized verifier configuration, authority mapping, and administrative permission matrix.
- Positive/negative signature and receipt test results, including publisher-only and custodian-only compromise simulations.
- Rotation/revocation exercise results, cache/propagation measurements, and audit records.
- Independent security review of the compromise-separation argument and documented residual-risk decision.

**Fail/stop:** Shared private key material or uncontrolled shared custody; one signing authority can mint both attestations; a single routine administrator can silently substitute both authorities without detection; verifier mapping/revocation is ambiguous; compromise tests do not demonstrate the claimed separation; or private key material is exposed.

## 5. Execution order and dependencies

Recommended order:

1. **Q1 — Effective IAM and transaction-path confinement.** Correct and review the policy template first, then establish the actual authorization and transaction-shape boundary.
2. **Q2 — Bootstrap/runtime separation.** Confirm runtime cannot obtain genesis authority and post-genesis bootstrap access is removed or separately gated.
3. **Q3 — DynamoDB transaction qualification.** Exercise the service after identities and permissions are bounded.
4. **Q4 — Cryptographic authority qualification.** Establish independent keys, trust paths, custody, rotation, and revocation.
5. **Integrated adversarial run.** With Q1–Q4 individually passing and P1/P2 linked as independently reviewed prerequisites in Issue #63, test the exact frozen implementation SHA, corrected policy version, final runtime and broker identities, tables, broker enforcement configuration, and test trust configuration. The broker/equivalent boundary is mandatory. Exercise unauthorized direct single-item, batch, and PartiQL writes; crafted `TransactWriteItems` attempts that alter protected anchor/intent/CURRENT records, omit or weaken conditions, target another intent, or bypass state/version/token checks; direct attempts to obtain or invoke broker credentials; attempts to alter broker configuration or reach alternate write paths; stale commit after fence; concurrent reservation; ambiguous response recovery under both controlled single-attempt and configured SDK-retry profiles; bootstrap denial including still-valid sessions; and invalid, replayed, rotated, and revoked custodian proofs.

**Integrated pass criteria:** every prohibited direct-write, crafted-transaction, broker-credential, broker-configuration, alternate-path, bootstrap, and invalid-proof attempt is denied or rejected by the intended enforcement boundary, with service-side/audit evidence identifying the final caller and outcome. Only valid lifecycle operations through the broker succeed. State invariants remain intact after every adversarial sequence; ambiguous outcomes reconcile from authoritative state; no stale commit advances the anchor; and retry behaviour is fully observable. Any successful bypass, unexplained identity, missing service evidence, or untested enforcement path fails the integrated run.

This ordering is a risk-control recommendation, not a claim that all gates are technically independent. If environment dependencies require another order, document why and preserve prerequisite controls. Q1 policy correction and independent review are mandatory prerequisites to any Q1 live authorization test.

## 6. Evidence record and status tracking

Maintain one evidence bundle per gate and link it from Issue #63. Each bundle must include:

- Gate ID and scope.
- Exact implementation SHA and configuration/policy versions.
- Environment identity (account, Region, resource identifiers; redact sensitive values in public records).
- Operator, reviewer, and start/end timestamps.
- Procedure and expected outcomes.
- Actual results, including failures, retries, request IDs, and service-side outcomes.
- Raw evidence locations and integrity hashes.
- **AWS documentation snapshot:** exact document titles and URLs, retrieval/access date and time (UTC), version/revision or archived snapshot identifier where available, and preserved copies or content hashes for the DynamoDB transaction IAM guide, DynamoDB Service Authorization Reference, and relevant API/transaction-behaviour references. Record the exact action and condition-key semantics relied upon, including `dynamodb:EnclosingOperation`. Re-check the current documentation at execution time; do not rely solely on the links in §8.
- Deviations, limitations, defects, and remediation links.
- Explicit PASS / FAIL / OPEN decision with reviewer rationale.

Use this status table in Issue #63; update only after evidence review:

| Gate | Current status | Closure condition |
|---|---|---|
| Q1 — Effective IAM / transaction-path confinement | OPEN | P1 corrected IAM template and P2 mandatory broker/equivalent boundary independently reviewed and linked in Issue #63; direct writes denied; intended transactions allowed; crafted transaction and broker-bypass attempts fail under final identities. |
| Q2 — Bootstrap/runtime separation | OPEN | Exact bootstrap allow-list verified; runtime cannot obtain bootstrap authority; post-genesis credentials/trust revoked or separately gated and auditable. |
| Q3 — Real DynamoDB qualification | OPEN | Required transaction, race, cancellation, response-loss, retry, recovery, and fencing scenarios pass against the real service. |
| Q4 — Cryptographic trust separation | OPEN | Threat model and compromise domains tested; independent keys, trust paths, custody, administration, rotation, and revocation evidenced. |

No gate is passed by this plan. No AWS qualification is claimed to have been executed.

## 7. Integrated qualification exit criteria

Integrated qualification is complete only when:

1. Q1–Q4 each have reviewed PASS decisions and complete evidence bundles.
2. The integrated adversarial run passes with the exact intended configuration and identities.
3. No unresolved Critical or High security findings remain in the qualified scope.
4. Medium/Low findings are remediated or have explicit, reviewed risk acceptance by the authorized owner.
5. Exact implementation SHA and relevant configuration versions are frozen and recorded.
6. Exclusions, common-mode risks, and residual risks are stated clearly.

After qualification, prepare separate decision records for:

- Whether PR #64 is eligible to merge.
- Whether deployment to a non-production environment is authorized.
- Whether production enablement is authorized.

These are separate decisions requiring explicit approval. Passing qualification does not authorize any of them.

## 8. References

The IAM and service-specific procedures must be checked against current AWS documentation at execution time:

- [Using IAM with DynamoDB transactions](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/transaction-apis-iam.html) — underlying item-level permissions and `dynamodb:EnclosingOperation`.
- [DynamoDB actions, resources, and condition keys](https://docs.aws.amazon.com/service-authorization/latest/reference/list_dynamodb.html) — supported IAM actions and condition keys.
- [TransactWriteItems API](https://docs.aws.amazon.com/amazondynamodb/latest/APIReference/API_TransactWriteItems.html) — transaction request shape and atomicity.
- [DynamoDB transaction behaviour](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/transaction-apis.html) — isolation and transaction conflict behaviour.

AWS documentation can change; preserve the documentation version/access date used for the qualification evidence.

## 9. Current disposition

- PR #64 remains open and unmerged.
- The reviewed PR #64 SHA remains the reference baseline unless a new SHA is explicitly reviewed.
- Q1–Q4 remain OPEN until evidence is produced and reviewed.
- The policy-template correction and independent policy review described under Q1 have **not** been performed by this documentation revision.
- This plan creates or modifies no AWS resources, IAM policies, bootstrap state, or deployed runtime.
- Production enablement remains blocked pending qualification and a separate authorization decision.
