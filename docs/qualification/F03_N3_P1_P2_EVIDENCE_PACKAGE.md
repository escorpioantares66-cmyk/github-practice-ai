# F-03 N3 P1/P2 Implementation Evidence Package

**Purpose:** Consolidate repository implementation, deterministic test, CI, and review evidence before a separately authorized Q1–Q4 qualification exercise.
**Scope:** Repository evidence only. This document does not authorize AWS operations or close deployment gates.

## 1. Evidence baseline and review invalidation

- PR #68 pre-hardening reviewed head: `753c31d4f7a00987ff8ef7b5148fe51f17bbdee2`.
- The two AI verdicts accepted by the owner apply to that exact SHA only.
- This package adds code, tests, policy and deployment-contract documentation. Both prior verdicts must be refreshed against the resulting exact PR #68 head before they count as current-head acceptance evidence.
- Exact-head CI must also be rerun and pass on the resulting SHA. Earlier results do not transfer to a new commit.

## 2. P1 — IAM policy and role separation evidence

| Control | Repository evidence | Qualification limitation |
|---|---|---|
| Broker-only transactional write permission | `infra/monotonic-anchor/publication-intent-runtime-policy.yaml` | Effective attached policies and SCP/boundary evaluation not verified |
| Publisher read-only DynamoDB role | `infra/monotonic-anchor/publication-intent-publisher-read-policy.yaml` | Actual publisher principal and inherited permissions not verified |
| Separate broker workload role | `infra/monotonic-anchor/publication-intent-broker-role.yaml` | Deployed trust relationship/workload identity not verified |
| Separate read-only audit verifier role | `infra/monotonic-anchor/publication-intent-audit-verifier-role.yaml` | Actual trust, external ID and effective permissions not verified |
| Protected-table direct-write denials | Explicit Deny for direct item, batch/PartiQL mutations and `dynamodb:BulkPutItems` | Live allow/deny evaluation remains Q1 |
| Transaction member scoping | `PutItem` Allow conditioned on `dynamodb:EnclosingOperation=TransactWriteItems`; separate `ConditionCheckItem` permission | Recheck AWS authorization reference and effective policy at qualification |

P1 review history and owner dispositions are indexed in Issue #63. They are source-history evidence, not proof of effective IAM.

## 3. P2 — Broker enforcement evidence

| Control | Repository evidence | Qualification limitation |
|---|---|---|
| Fixed lifecycle API/no raw transaction endpoint | `stage2_sdk_ai/publication_intent_broker.py` | Deployed ingress/proxy behavior not verified |
| mTLS and certificate fingerprint pinning | Broker TLS context and runtime authorization tests | Certificate issuance/rotation not qualified |
| Certificate-to-authority/store binding | `CertificateScopeRegistry` and lifecycle authorization tests | Actual registry governance not verified |
| Native publisher/custodian Ed25519 verification | `stage2_sdk_ai/publication_intent_security.py` and security-contract tests | Independent private-key custody/trust-root administration not verified |
| Durable intent/proof binding and replay | `stage2_sdk_ai/publication_intent_transactions.py` and runtime tests | Real DynamoDB atomicity/concurrency remains Q3 |
| Independent audit-history verification | Production factory, trusted checkpoint validator and audit-verifier role template | Deployed mount and effective verifier-role isolation not verified |
| HTTP request framing | Raw mTLS tests reject Transfer-Encoding and duplicate Content-Length; truncated bodies fail before dispatch | No running-server fuzzing or reverse-proxy qualification |
| Audit mount | Linux `/proc/self/mountinfo` most-specific mount check for directory and both files; symlinked files and writable/unavailable mounts fail closed | Host/operator privilege and mount namespace isolation remain Q2/deployment controls |

## 4. v1 deployment decision

The v1 model is one broker workload per `(authority, store_id)`; no multi-store multiplexing. The only supported production composition path is `create_production_broker_server_from_config`. The lower-level `create_broker_server` remains test/internal-only because it accepts an arbitrary validator callback. See `docs/F03_N3_V1_BROKER_DEPLOYMENT_MODEL.md`.

## 5. Review and CI evidence

- Historical PR #68 supplementary review: Issue #63 comment [7536482873](https://github.com/escorpioantares66-cmyk/github-practice-ai/issues/63#issuecomment-7536482873), verdict **PASS WITH NON-BLOCKING FINDINGS**, exact SHA `753c31d4f7a00987ff8ef7b5148fe51f17bbdee2`.
- Earlier PR #66 P1/P2 review history and owner dispositions: Issue #63 comments [7393622049](https://github.com/escorpioantares66-cmyk/github-practice-ai/issues/63#issuecomment-7393622049), [7396222272](https://github.com/escorpioantares66-cmyk/github-practice-ai/issues/63#issuecomment-7396222272), [7393693138](https://github.com/escorpioantares66-cmyk/github-practice-ai/issues/63#issuecomment-7393693138), and [7396408967](https://github.com/escorpioantares66-cmyk/github-practice-ai/issues/63#issuecomment-7396408967). These refer to earlier implementation revisions and are not approvals of the new PR #68 head.
- PR #68 prior exact-head CI: hardened run #954 and Linux checkpoint-boundary run #459 passed on SHA `753c31d4f7a00987ff8ef7b5148fe51f17bbdee2`. A new commit requires new exact-head runs.
- No live AWS evaluation, IAM attachment, role assumption, credential operation, bootstrap, deployment or real DynamoDB test is included.

## 6. Remaining gates and closure rules

| Gate | State | Required evidence |
|---|---|---|
| P1 code/policy evidence | Assembled; exact-head re-review pending | Two accepted AI reviews on final PR #68 SHA; static tests and exact-head CI |
| P2 code/broker evidence | Assembled; exact-head re-review pending | Two accepted AI reviews on final PR #68 SHA; static tests and exact-head CI |
| Q1 — Effective IAM and transaction confinement | OPEN | Authorized effective-policy and adversarial allow/deny evidence |
| Q2 — Bootstrap/runtime principal and workload isolation | OPEN | Authorized identity, trust, credential, network and mount isolation evidence |
| Q3 — Real DynamoDB transaction qualification | OPEN | Authorized service-side concurrency, atomicity, retry, cancellation and response-loss evidence |
| Q4 — Independent publisher/custodian cryptographic authority | OPEN | Independent key custody, trust-root, rotation/revocation and compromise-domain evidence |
| Integrated adversarial qualification | OPEN | Final frozen code/configuration/policies/identities exercised after Q1–Q4 pass |

No P1/P2 item is marked complete solely by documentation or CI. Q1–Q4 remain blocked until the owner separately approves an authorization instrument identifying the account, region, disposable resources, principals, limits/budget, runner, test data, cleanup and stop authority. It must prohibit production data, production identities and production workloads.

**Release decision:** repository evidence preparation only. Not authorized for AWS testing, deployment, merge or production enablement.
