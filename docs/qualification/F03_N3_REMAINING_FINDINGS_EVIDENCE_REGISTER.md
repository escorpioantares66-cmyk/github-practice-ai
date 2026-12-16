# F-03 N3 Remaining Findings — Evidence Register and Test Matrix

**Scope:** Non-deployment planning, deterministic test evidence and future qualification evidence requirements.  
**Tracking issue:** #63  
**Follow-up PR:** #69  
**Current implementation branch:** `security/f03-n3-trust-boundary-assurance`

This register separates work that can be completed in source/tests from work that requires a separately authorized qualification environment. An empty evidence slot is an open gate, not an assumed pass.

## 1. F1 — Operational security gates

| ID | Required property | Evidence required for closure | Current disposition |
|---|---|---|---|
| F1-E01 | Natural-person identity | Approved identity mapping for each requester, approver, publisher operator, custodian operator and bootstrap operator; identity-provider evidence; no shared human accounts | OPEN — no operational evidence supplied |
| F1-E02 | MFA / step-up | Identity-provider policy and sign-in evidence showing MFA for privileged approval and key-management actions | OPEN — not established by principal-name parsing |
| F1-E03 | Requester/approver separation | Role assignment and audit evidence showing the same person cannot satisfy both roles for one approval | OPEN — requires operational proof |
| F1-E04 | Credential separation | Secret inventory and workload configuration proving publisher, broker, custodian and bootstrap credentials are not co-located or mutually readable | OPEN — source documents intended separation only |
| F1-E05 | AWS account custody | Account IDs/ownership attestations and control-plane administration mapping demonstrating independently governed accounts or an equivalently isolated boundary | OPEN — no account provisioning authorized |
| F1-E06 | Effective least privilege | Evaluated identity/resource policies, permissions boundaries, session policies and SCPs; denied direct-write/AssumeRole tests; CloudTrail corroboration | OPEN — templates/tests are E2/E3 only |
| F1-E07 | Storage and single-host boundary | Runtime mount configuration, filesystem ownership/modes, durable private storage, backup/restore evidence, and proof that no NFS/shared multi-host use occurs | OPEN — deployment-level |
| F1-E08 | Runtime revision assurance | Evidence that deployed image/artifact digest, configuration version and source revision correspond to the independently reviewed release SHA | OPEN — no deployment evidence |
| F1-E09 | Monitoring and recovery | CloudTrail/central audit retention, alert ownership, credential revocation, backup restore and incident-response exercise | OPEN — no operational evidence |

**F1 closure rule:** Do not mark any row closed from source code, a runbook, a YAML template or CI alone. Require an independently reviewable artifact for each row. Do not place credentials, secrets, private keys, customer data or unredacted account identifiers in this repository or Issue #63.

## 2. F2 — v2-to-v3 migration failure matrix

The PR #54 runbook already requires a non-destructive migration, pause/drain, source-floor verification, generation continuity, bootstrap-once, read-back and fail-closed startup. The following matrix makes the required outcomes explicit.

| Scenario | Required system/operator response | Acceptance evidence |
|---|---|---|
| Legacy v2 floor missing, malformed or unreadable | Abort migration; keep approval routes paused; preserve source artifacts | Negative test or controlled rehearsal showing no bootstrap or route enablement |
| Legacy audit and v2 floor disagree | Stop; preserve both artifacts; investigate; no automatic repair/re-baseline | Recorded mismatch and fail-closed result |
| Routes cannot be fully drained | Do not publish a new floor or switch runtime configuration | Operator checklist records zero in-flight operations before cutover |
| Candidate object has no VersionId or wrong content identity | Reject candidate; do not advance trusted floor or anchor | Candidate pin rejection test and immutable object-version evidence |
| v3 anchor item already exists | Bootstrap condition must fail; never overwrite or replace existing anchor | Existing test `test_bootstrap_is_once_only_and_does_not_overwrite` |
| Failure after v3 bootstrap but before runtime cutover | Keep routes paused; read back exact account/table/generation/payload; resume only after complete reconciliation | Rehearsal record showing no second bootstrap and no partial runtime enablement |
| Runtime floor and v3 anchor mismatch | Startup/verification fails closed; no re-baseline | Negative startup/verification evidence |
| Stale publisher attempts advancement after another writer advances | Generation plus full-payload CAS rejects stale write | Existing test `test_advance_uses_generation_cas_and_rejects_stale_writer` |
| Same generation but altered anchor payload | Reject advancement | Existing test `test_advance_rejects_same_generation_but_tampered_anchor_payload` |
| Operator requests re-baseline after integrity failure | Require separate documented authority and review; never automatic | Signed approval record and preserved old state; no automatic reset |

**F2 closure rule:** Source tests can prove one-time bootstrap and CAS behavior. They cannot prove that operators pause/drain correctly or that the target AWS environment preserves the required state. A controlled migration rehearsal is still a separate qualification activity and is not authorized by this plan.

## 3. F5 — transaction and recovery test matrix

| Test objective | Required deterministic assertion | Qualification-only evidence |
|---|---|---|
| Durable open recovery beyond 10 minutes | Advance modeled request-token time beyond 600 seconds; reconcile durable intent and CURRENT pointer; issue no second transaction | Actual DynamoDB request-token expiry behavior and service-side response |
| Same intent no longer OPEN | Return conflict; do not recreate or silently reopen the reservation | Real DynamoDB consistent-read/transaction race |
| Concurrent distinct opens | Exactly one reservation wins; fence counter advances once | Real transaction isolation under concurrent clients |
| Response lost after open transaction | Strongly consistent reads confirm exact durable intent and CURRENT pointer before reporting success | Real service response-loss/retry behavior |
| Response lost after commit/fence/abandon | Recover only when durable state, proof identity and expected anchor/pointer state agree | Real transaction atomicity and consistency |
| Proof mismatch | No transaction on wrong authority, scope, generation, version, token or anchor digest | Live request/CloudTrail evidence after authorization |
| IAM bypass | Static policy test asserts intended explicit Deny statements | Effective IAM/SCP evaluation and denied mutation attempts |

**F5 closure rule:** Deterministic tests are E2. They do not establish real DynamoDB isolation, effective IAM, or CloudTrail behavior. Q1/Q3 remain open and separately authorized.

## 4. F4 — review and exact-head CI register

| Target | Exact SHA | Review evidence | CI evidence | Disposition |
|---|---|---|---|---|
| PR #54 | `f1aa8f39792ac98bbaaa9847b40b81113c637d12` | Uploaded independent Grok 4.5 dossier; conditional pass; operational findings remain | Hardened CI and Linux checkpoint workflows reported successful on exact SHA | Source review recorded; F1–F3 assurance gaps remain |
| PR #64 | `980e3c54c4c75749a116306a026136c60da3a34b` | Same dossier's downstream integration assessment; conditional pass | Hardened CI and Linux checkpoint workflows reported successful on exact SHA | Source review recorded; live DynamoDB/IAM remains unqualified |
| PR #68 | `6f58dd5008304e97ad905a7722b65f2b97c2a719` | Two positive AI verdicts accepted; second verdict's session provenance limitation recorded in Issue #63 | Exact-head hardened CI and Linux checkpoint workflows successful | Non-deployment P1/P2 review evidence accepted; does not close operational gates |
| PR #69 | Pending final head | Two distinct independent reviews still required | New branch-specific workflow triggers added; final exact-head results pending | OPEN — do not claim CI or review completion |

If any target SHA changes, its exact-head CI and review evidence must be reassessed. A review of an ancestor is not a review of a changed head.

## 5. Evidence classification

- **E1:** source implementation.
- **E2:** automated tests and their stated assumptions.
- **E3:** static policy, infrastructure and configuration templates.
- **E4:** exact-head CI.
- **E5:** independently verifiable operational/deployed evidence.
- **E6:** unverified.

No E1–E4 artifact closes an E5 requirement.

## 6. Authorization status

The following are **not authorized** by this register:
- provisioning the dedicated disposable AWS qualification account;
- creating or modifying AWS resources or IAM;
- using publisher, custodian, bootstrap or production credentials;
- live S3/DynamoDB testing, role assumption or anchor publication;
- Q1–Q4 qualification;
- production deployment or enablement;
- merging any PR.

The qualification account must be provisioned only under its own explicit authorization. Q1–Q4 execution requires a separate explicit authorization after account provisioning and readiness review. Production deployment requires a further authorization.
