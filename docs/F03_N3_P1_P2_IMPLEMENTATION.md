# F-03 N3 P1/P2 Implementation and Independent Review Package

**Status:** Implementation prepared in this branch; independent AI security reviews and live qualification remain pending.  
**Base:** PR #64 reviewed implementation SHA `980e3c54c4c75749a116306a026136c60da3a34b`.  
**Scope:** P1 policy templates and P2 broker boundary. No AWS resource, IAM attachment, bootstrap, deployment, or production operation is performed by this change.

## P1 — Corrected DynamoDB IAM policy templates

### Policy split

The previous runtime template mixed publisher and transaction-writer responsibilities and used the unsupported standalone `dynamodb:TransactWriteItems` IAM action.

The implementation now separates identities:

- `infra/monotonic-anchor/publication-intent-publisher-read-policy.yaml`: publisher `GetItem` only, with explicit Deny for `ConditionCheckItem`, item writes, batch writes, and PartiQL mutations on both protected tables. It also explicitly denies `sts:AssumeRole` and `iam:PassRole` for the broker role ARN.
- `infra/monotonic-anchor/publication-intent-runtime-policy.yaml`: broker workload policy. It allows strongly consistent `GetItem`; grants `ConditionCheckItem` separately on the two protected table ARNs because AWS's Service Authorization Reference does not list `dynamodb:EnclosingOperation` for that action; and grants `PutItem` only when `dynamodb:EnclosingOperation = TransactWriteItems`. `ConditionCheckItem` is an underlying transaction-member IAM action, not a standalone DynamoDB API operation. It explicitly denies nontransactional `PutItem`, `UpdateItem`, `DeleteItem`, `BatchWriteItem`, `BulkPutItems`, and PartiQL mutation paths.

The transaction adapter currently constructs only `Put` and `ConditionCheck` transaction members. It does not require `UpdateItem` or `DeleteItem`; those permissions are not granted. The adapter's transaction shape remains protected by P2, not by IAM conditions.

### IAM policy generation provenance

The repository source uses Python/boto3. The required `iam-policy-autopilot` route was attempted with `uvx iam-policy-autopilot@latest --version`, but package retrieval failed because the execution environment could not resolve PyPI. Installation/retry was therefore unavailable. The policy was prepared using the documented DynamoDB Service Authorization Reference fallback and must pass the independent AI policy-review gate before any attachment.

AWS documentation basis:
- [Using IAM with DynamoDB transactions](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/transaction-apis-iam.html): transaction Put/Update/Delete/Get members are authorized using underlying item-level permissions; ConditionCheck uses `dynamodb:ConditionCheckItem`; `dynamodb:EnclosingOperation` scopes transaction-only access.
- [DynamoDB actions, resources, and condition keys](https://docs.aws.amazon.com/service-authorization/latest/reference/list_amazondynamodb.html): verify current action/resource/condition-key support again at qualification time.

### P1 review checklist

Each independent AI reviewer must:
1. Validate every action name against the current Service Authorization Reference.
2. Validate the table ARN resource scope and `dynamodb:EnclosingOperation` condition semantics.
3. Confirm publisher explicit Deny prevents all transaction member writes, even if another policy grants them.
4. Confirm broker policy grants only `GetItem`, resource-scoped `ConditionCheckItem` (an underlying TransactWriteItems member action), and `PutItem` conditioned on `dynamodb:EnclosingOperation = TransactWriteItems`; no standalone `TransactWriteItems`, Update, Delete, BatchWrite, PartiQL writes, table administration, or bootstrap action.
5. Review explicit Deny condition behavior when `dynamodb:EnclosingOperation` is absent.
6. Require policy lint/CloudFormation validation and a statement-by-statement review before live use.

Static repository tests are supporting evidence only. They do not prove effective permissions. Effective policy evaluation and service-side allow/deny tests remain Q1 live-qualification work and require separate authorization.

## P2 — Independently protected transaction-shape broker

### Implemented code boundary

`stage2_sdk_ai/publication_intent_broker.py` provides:

- A publisher-side HTTPS client that requires a client certificate and trusted server CA.
- TLS 1.2 minimum and certificate validation.
- A broker-side HTTPS server that requires CA-validated client certificates and additionally pins allowed client-certificate SHA-256 fingerprints.
- A fixed route allow-list: open, commit, fence, and abandon.
- Exact request schemas; extra fields, caller-selected table names, arbitrary expressions, raw transaction lists, and unknown routes are rejected.
- A bounded JSON request body, no redirect following on the client, and no request-body/proof logging.
- The broker dispatches only to the existing `IntentTransactionAdapter` lifecycle methods.
- Opening a reservation is rejected unless a broker-side validator is configured. `make_anchor_advancement_validator(adapter, ...)` performs a strongly consistent read of the live anchor, checks the exact expected generation and anchor JSON, reads the operator-controlled trusted-floor manifest from broker-owned S3 settings, and retrieves the candidate checkpoint using the exact S3 `VersionId` pinned by that manifest.
- The broker requires the trusted-floor manifest to match every floor and candidate field in the proposed anchor. It parses the retrieved checkpoint with duplicate-key and strict-schema rejection, requires the stored envelope to match the publisher-supplied candidate and proposed anchor exactly, and rejects floor/candidate timestamps more than the configured clock skew into the future.
- The broker then applies the explicit `validate_advancement_metadata` checks against the current DynamoDB anchor. This metadata-only function is used only after the broker independently authenticates the publisher-inaccessible floor and reads the exact pinned candidate object. The normal `validate_advancement` API continues to verify checkpoint pins against local audit history; the publisher's local verification result is not trusted by the broker.
- Broker S3 settings are `AGENT_AUDIT_CHECKPOINT_S3_BUCKET`, `AGENT_SANDBOX_AUDIT_CHECKPOINT_S3_KEY`, `AGENT_SANDBOX_AUDIT_CHECKPOINT_FLOOR_S3_KEY`, and `AGENT_SANDBOX_AUDIT_STORE_ID`. `AGENT_SANDBOX_AUDIT_CHECKPOINT_MAX_FUTURE_SKEW_SECONDS` is mandatory for broker startup and must be between 0 and 60 seconds. The separate audit verifier reads the same setting when present and defaults to strict zero-second skew when absent; production must configure the same value for both. The shared policy clamps a permitted future timestamp's freshness age to zero. These settings belong to the broker workload, not the publisher request.
- The broker runtime must install the `audit-s3` optional dependency extra (`boto3`). Missing dependency or missing trust-store settings fails closed. `PyYAML` is included in the development extra for CloudFormation policy tests.
- The publisher may submit the candidate envelope and candidate `VersionId` as proposal data received through the operator publication handoff. Those values remain untrusted: the broker compares them with the publisher-inaccessible floor manifest and exact S3 object version. The publisher does not read or list the trust bucket.
- This validator instance is pinned to one configured sandbox `store_id`. Whether v1 uses one broker per publisher/store or a multiplexed broker with explicit publisher-to-store authorization remains a P2-4 architecture decision; this change does not claim multi-store routing.
- The production factory now composes `verify_sandbox_audit_log_from_s3` into every open-intent authorization. The verifier checks the local hash-chained sandbox audit history against both the current anchor's floor/candidate pins and the proposed floor/candidate pins, applies checkpoint freshness and the unanchored-suffix budget (including one reserved event for the pending transition), verifies the exact pinned candidate S3 version, and validates the proposed anchor's one-step monotonic advance from the independently read current DynamoDB anchor. The broker assumes the separately governed `PublicationIntentAuditVerifierRole` for this verification; that role grants only `s3:GetObject` on the floor, `s3:GetObjectVersion` on the candidate, and strongly consistent `dynamodb:GetItem` access to the anchor table. Its external ID is configured only in the broker workload. The verifier reads `SANDBOX_APPROVALS_DIR/audit.jsonl` from a read-only mount; startup fails closed if the absolute directory or audit file is absent. The publisher identity is never used for this verification. Publisher and custodian Ed25519 proof verification remains independently enforced by the broker's native verifier.
- The runtime policy grants only `s3:GetObject` on the exact trusted-floor object ARN and `s3:GetObjectVersion` on the exact candidate object ARN. It grants no S3 list, write, delete, or bucket-administration permission.
- The S3 action names are checked against the [AWS S3 Service Authorization Reference](https://docs.aws.amazon.com/service-authorization/latest/reference/list_s3.html); revalidate them during independent AI policy review and before attachment.
- The publisher policy explicitly denies **all S3 actions** on the exact trusted bucket ARN and both exact trust-object ARNs, even if another identity or bucket policy would otherwise grant access. It also denies assuming, passing, or changing the separately governed trust-store operator role. These Denies are scoped to the exact bucket, object, and operator role ARNs.

The v1 deployment topology is one broker workload per `(authority, store_id)`; the configured store ID pins the validator and a broker does not multiplex stores. The only supported production composition entry point is `create_production_broker_server_from_config(config=...)`, which constructs the trust registries, native proof verifiers, AWS clients, transaction adapter, trusted-checkpoint validator, and audit-verifier role path before binding. The lower-level `create_broker_server(...)` remains available for tests/internal composition because it accepts arbitrary callbacks; direct production use is unsupported. Keep the listener private and require private-network reachability plus mTLS certificate pinning.

`DynamoDBAnchorStore.advance` now requires an injected broker implementing `open_intent` and `commit_intent`. The former in-process transaction-adapter fallback has been removed from the publisher advancement path. The publisher performs read-only anchor reads and submits typed lifecycle requests to the broker. The broker must be configured with `make_anchor_advancement_validator(adapter, ...)` using its own S3 client/settings (or an independently reviewed equivalent); a permissive callback such as `lambda _: True` is test-only and is not an acceptable deployment configuration.

The publisher's configured store reads these four file-path/origin settings: `AGENT_SANDBOX_AUDIT_PUBLICATION_BROKER_URL`, `AGENT_SANDBOX_AUDIT_PUBLICATION_BROKER_CA_FILE`, `AGENT_SANDBOX_AUDIT_PUBLICATION_BROKER_CLIENT_CERT_FILE`, and `AGENT_SANDBOX_AUDIT_PUBLICATION_BROKER_CLIENT_KEY_FILE`. Partial configuration fails closed. The client key file must be mounted read-only to the publisher workload and must not be a broker AWS credential or verifier key.

### Required workload and credential separation

`infra/monotonic-anchor/publication-intent-audit-verifier-role.yaml` defines the separately assumed, read-only audit verifier role. Its trust is restricted to the exact broker execution role ARN and a required external ID; its permissions are limited to the exact trusted-floor object, exact candidate object version, and anchor-table `GetItem`. `infra/monotonic-anchor/publication-intent-broker-role.yaml` defines a dedicated broker execution role whose trust is restricted to one separately governed workload-principal role ARN and a required external ID. The publisher policy explicitly denies assuming or passing that broker role. The broker role attaches the broker-only policy from P1. Choose stable `BrokerExecutionRoleName` and `AuditVerifierRoleName` values first; create the verifier-role stack using the predictable broker execution-role ARN, then create the broker-role stack using the verifier-role ARN output. The broker execution role's `sts:AssumeRole` permission is scoped only to that exact verifier-role ARN.

The broker configuration additionally requires `audit_verifier_role_arn`, `audit_verifier_external_id`, `audit_max_age_seconds`, and `audit_max_unanchored_suffix`. The production factory checks that `SANDBOX_APPROVALS_DIR`, `audit.jsonl`, and `.audit.lock` are each on the most-specific read-only Linux mount visible in `/proc/self/mountinfo`; symlinked files, missing mount metadata, or any writable mount fail closed. Deployment must still configure a read-only volume/bind mount and separately enforce host/mount-namespace isolation. The verifier role ARN and external ID are used to assume the read-only identity for each audit-history check; the external ID is not passed to the publisher. `SANDBOX_APPROVALS_DIR` must point to a read-only mount containing the authoritative `audit.jsonl` chain and pre-existing `.audit.lock` file. The code boundary and templates are not, by themselves, proof of deployed credential isolation. Before qualification/deployment, the operating environment must enforce all of the following:

1. Run the broker as a separately governed workload (preferably a separate account or isolated compute boundary) with its own short-lived workload identity.
2. Set `BrokerWorkloadPrincipalArn` to that dedicated workload-principal role and configure a unique external ID only in the broker workload. Never use the publisher role as the trusted principal. Verify the workload principal can assume the broker role and that the publisher cannot.
3. The broker process alone receives the broker role credentials through its workload identity. Do not inject those credentials, role session tokens, metadata access, or a broker role-assumption path into the publisher.
4. The publisher receives only its read-only role and its dedicated mTLS client certificate/private key. It must not be able to read broker environment variables, process memory, task/instance credentials, secret mounts, or broker signing/verifier keys.
5. Broker role trust must identify only the broker workload identity. The publisher policy explicitly denies `sts:AssumeRole` and `iam:PassRole` for the broker role; the publisher must also be unable to alter its trust, pass it to another workload, or change the broker's policy/configuration.
6. Place the broker behind network controls that admit only the publisher workload's authenticated network path. mTLS and the certificate pin allow-list remain mandatory; network location alone is not authentication.
7. Keep publisher proof issuance and custodian proof verification under separately governed keys/trust roots. The broker must not accept publisher-supplied verifier decisions or client-selected table/transaction data.
8. Keep genesis/bootstrap authority separate. The publisher policy denies `PutItem`; the broker policy does not grant bootstrap-specific authority.

A shared host, shared privileged runtime identity, shared secret mount, exposed metadata endpoint, or publisher-accessible broker role credential path invalidates the isolation claim.

### P2 adversarial tests

`tests/test_publication_intent_broker.py` covers:
- Fixed lifecycle dispatch and rejection of a raw transaction endpoint.
- Exact request schema enforcement, including extra-field and invalid-generation rejection.
- Raw mTLS tests reject Transfer-Encoding and duplicate Content-Length (including identical duplicates); a body-reader regression test rejects truncated bodies before dispatch.
- HTTPS-only client configuration.
- Successful mutual-TLS request from a pinned client certificate.
- Rejection of a different but otherwise CA-valid client certificate.
- Server requirement for client certificates and TLS 1.2 minimum.
- Conflict propagation without converting a rejected transition into success.

The existing publication-intent transaction tests continue to exercise reservation/commit/fence/abandon invariants through a test-only in-process broker adapter. Production publisher code no longer constructs the DynamoDB transaction adapter.

These tests do not establish host isolation, IAM trust correctness, absence of alternate credential providers, deployed network controls, or real DynamoDB outcomes. Those require independent AI review of the configuration plus Q1/Q2 evidence; live qualification remains separately gated.

## Review and qualification status

| Deliverable | Implementation evidence | Independent AI review | Live qualification |
|---|---|---|---|
| P1 — IAM policy split/correction | Runtime/publisher/broker/verifier policy templates; protected-table explicit Deny for BulkPutItems; static policy assertions | Prior review evidence is indexed in Issue #63; this revision requires exact-head re-review | Not performed |
| P2 — mTLS broker, publisher routing, signed proofs, and independent audit-history verification | Production factory, mTLS, certificate scope, Ed25519 proof validation, durable intent binding, read-only audit verifier role, Linux read-only mount startup check, and raw HTTP framing regressions | Two AI verdicts were accepted for prior PR #68 head 753c31d; changes in this revision require fresh exact-head review | Not performed |

### Formal independent AI review gate

A mandatory human reviewer is not a release prerequisite. P1 and P2 must each pass independent AI security review before being marked complete in Issue #63.

For each review cycle:
1. Use at least two separate AI review runs with separate review contexts. Prefer different model families or providers; do not count two prompts to the same model in one shared context as independent reviews.
2. Give each reviewer the same exact PR head SHA, acceptance criteria, relevant source files, tests, policy templates, and this review package. Reviewers must inspect the implementation rather than rely only on summaries or CI results.
3. Require explicit coverage of threat model, trust boundaries, authorization and scope binding, cryptographic proof validation, replay/idempotency, lifecycle state transitions, transaction atomicity, request parsing, IAM least privilege, credential/workload separation, and test adequacy.
4. Each reviewer must return a verdict (`PASS`, `PASS WITH NON-BLOCKING FINDINGS`, or `FAIL`), findings with severity, exact file/line or test evidence, exploit/precondition where applicable, and concrete remediation or rationale.
5. Any unresolved critical/high finding, any disagreement about a potentially blocking issue, or any unreviewed changed file blocks acceptance. Resolve disagreements through a fresh targeted AI review; do not average conflicting verdicts.
6. Record each AI tool/model and version when available, review-run identifier or dated transcript link, exact reviewed SHA, verdict, findings, and evidence links in Issue #63. Preserve the review artifacts so the decision is auditable.
7. If the PR head changes after review, the previous verdict does not approve the new head. Re-review the new exact SHA; at minimum, both reviewers must assess the changed code and any affected security invariants.

CI is necessary but not sufficient. AI review does not establish deployed AWS permissions, workload isolation, network controls, or real service behavior. Those remain live-qualification requirements and require separate explicit authorization. Human review may be added when useful, but is optional under this gate.

Do not mark P1 or P2 complete in Issue #63 until the AI review gate is satisfied for the final exact head and its evidence is linked. The prior two PR #68 AI verdicts apply to 753c31d4f7a00987ff8ef7b5148fe51f17bbdee2 and do not approve a later commit. Do not begin live Q1 testing until both are implemented, freshly reviewed, and linked. No AWS operations or deployment authorization is implied.
