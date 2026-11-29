# Sandbox approval audit checkpoint runbook

## Purpose and enforcement

The sandbox approval authority now verifies its local audit history against two
independently retained S3 objects before every approval lifecycle operation:

1. **Candidate checkpoint** — an immutable S3 object version containing the
   latest operator-published audit head.
2. **Trusted-floor manifest** — the last checkpoint explicitly accepted by the
   operator, plus the exact S3 VersionId and content identity of the candidate.

The API application role has read-only access. It retrieves the candidate by
the exact version ID pinned in the manifest; it never trusts the mutable
latest pointer. A missing pin, missing object version, version mismatch,
unavailable S3 access, invalid object, rollback, excessive checkpoint age or
an excessive unanchored suffix fails closed and pauses approval operations.

This is a single-host v1 control. It does not provide protection against
compromise of the AWS account administrator, operator credentials, host root,
kernel or physical recovery environment.

## Required runtime configuration

Set these values through the deployment's secret/configuration mechanism.
Do not commit credentials or account identifiers to the repository.

| Variable | Requirement |
| --- | --- |
| `AGENT_AUDIT_CHECKPOINT_S3_BUCKET` | Dedicated private S3 bucket |
| `AGENT_SANDBOX_AUDIT_CHECKPOINT_S3_KEY` | Candidate object key; defaults to `audit-checkpoints/sandbox/latest.json` |
| `AGENT_SANDBOX_AUDIT_CHECKPOINT_FLOOR_S3_KEY` | Trusted-floor object key; defaults to `audit-checkpoints/sandbox/trusted-floor.json` |
| `AGENT_SANDBOX_AUDIT_STORE_ID` | Stable, unique operator-provisioned ID for this sandbox audit store |
| `AGENT_SANDBOX_AUDIT_CHECKPOINT_MAX_AGE_SECONDS` | Explicit maximum candidate age; no default |
| `AGENT_SANDBOX_AUDIT_MAX_UNANCHORED_SUFFIX` | Explicit maximum events after the candidate checkpoint; no default |
| `AWS_REGION` or `AWS_DEFAULT_REGION` | Region for the S3 client |

The candidate and trusted-floor keys must be different. The store ID must
remain stable for the lifetime of the audit history; do not reuse it for
another environment, authority or tenant.

Choose the age and suffix limits as an explicit risk/operations decision.
A lower suffix limit narrows the amount of unanchored history but requires
more frequent operator publication. A suffix limit of zero requires a
checkpoint at the exact current audit head before the next operation. The
code deliberately selects neither limit.

## S3 and IAM boundary

1. Use a dedicated private bucket with Block Public Access enabled, bucket
   owner enforced object ownership, default encryption and versioning.
2. Store the candidate and trusted floor at the two configured object keys.
   Keep version history and backup/recovery procedures under operator control.
3. Give the API application role `s3:GetObject` on the exact trusted-floor
   manifest ARN and `s3:GetObjectVersion` on the exact candidate checkpoint
   object ARN. It must not have `s3:PutObject`, `s3:DeleteObject`,
   `s3:DeleteObjectVersion`, `s3:ListBucket`, bucket-policy administration
   or IAM administration permissions.
4. Enable S3 versioning and reject the unversioned `null` version. Retain
   candidate object versions for at least the audit-retention period. The
   application reads the candidate using the manifest's exact VersionId.
5. Use a separate operator identity/profile to publish checkpoint objects
   and update the trusted-floor manifest. Its credentials must not be
   available to the API process or stored in the application environment.
6. Consider S3 Object Lock only after reviewing retention, cost and recovery
   requirements. Versioning alone is not immutable retention against an
   administrator who can delete object versions.

The application reads both exact object keys on each approval operation.
It does not cache a successful verification as a substitute for checking the
current external trust anchors.

## Initial bootstrap

Bootstrap must be performed before enabling approval routes:

1. Provision the private sandbox approval directory under the application
   service identity. Create an empty regular `audit.jsonl` file with mode
   `0600`; the directory must be private and owned by the application UID.
2. Set the stable store ID and the S3 bucket/key/policy configuration.
3. Under the application identity, create an in-memory sandbox checkpoint.
   The command below emits a bundle to standard output; the shell redirection
   should be performed by the operator so the application cannot write the
   operator's staging file:

```bash
sudo -u APP_SERVICE_USER python - <<'PY' > sandbox-checkpoint-bundle.json
import json
import os
from stage2_sdk_ai.audit_checkpoint_store import create_sandbox_audit_checkpoint

checkpoint = create_sandbox_audit_checkpoint(
    os.environ["AGENT_SANDBOX_AUDIT_STORE_ID"]
)
floor_fields = (
    "authority", "store_id", "sequence", "head_hash",
    "legacy_entries", "created_at", "checkpoint_id",
)
trusted_floor = {field: checkpoint[field] for field in floor_fields}
print(json.dumps(
    {"checkpoint": checkpoint, "trusted_floor": trusted_floor},
    sort_keys=True,
    separators=(",", ":"),
))
PY
```

4. Have the operator inspect the generated checkpoint and confirm that it
   identifies authority `sandbox`, the intended store ID, sequence zero and
   the all-zero head hash for the empty audit log.
5. Split the bundle into the candidate and base trusted-floor JSON objects.
   Publish the candidate with S3 versioning enabled and capture the returned
   VersionId:

```bash
jq -c .checkpoint sandbox-checkpoint-bundle.json > latest.json
jq -c .trusted_floor sandbox-checkpoint-bundle.json > trusted-floor.json
CANDIDATE_VERSION_ID=$(aws s3api put-object \
  --bucket YOUR_BUCKET \
  --key audit-checkpoints/sandbox/latest.json \
  --body latest.json \
  --profile audit-checkpoint-admin \
  --query VersionId --output text)
```

6. Add the exact candidate version and content identity to the trusted-floor
   manifest, then publish that manifest:

```bash
jq --arg version "$CANDIDATE_VERSION_ID" \
   --arg checkpoint_id "$(jq -r .checkpoint_id latest.json)" \
   --argjson sequence "$(jq -r .sequence latest.json)" \
   --arg head_hash "$(jq -r .head_hash latest.json)" \
   --argjson created_at "$(jq -r .created_at latest.json)" \
   --argjson candidate_legacy_entries "$(jq -r .legacy_entries latest.json)" \
   '. + {candidate_version_id:$version,
         candidate_checkpoint_id:$checkpoint_id,
         candidate_sequence:$sequence,
         candidate_head_hash:$head_hash,
         candidate_created_at:$created_at,
         candidate_legacy_entries:$candidate_legacy_entries}' \
   trusted-floor.json > trusted-floor-pinned.json
aws s3api put-object \
  --bucket YOUR_BUCKET \
  --key audit-checkpoints/sandbox/trusted-floor.json \
  --body trusted-floor-pinned.json \
  --profile audit-checkpoint-admin
```

7. Verify the candidate VersionId and manifest contents using the operator
   identity. Confirm that the API role can retrieve the manifest and exact
   candidate version but cannot write, replace, delete or list objects.
8. Start with synthetic requests and verify that approval operations succeed
   only while the pinned version is retrievable and the local history matches
   both the trusted floor and candidate checkpoint.

The bootstrap command assumes the operator has supplied the configured
environment to the application process. Do not run it against an existing
store after an integrity failure to create a replacement trust anchor.

## Trusted-floor rollback threat and required mitigation

The trusted-floor manifest is itself a trust anchor. The verifier validates its schema and checks the candidate against the supplied floor, but it does not have an independent monotonic reference to prove that the manifest is the newest accepted floor. If an administrator can restore an older, valid floor manifest and also restore the audit and candidate to a matching earlier state, this v1 verifier cannot distinguish that complete rollback from the earlier legitimate state. S3 versioning alone does not prevent this: a new version can become the current version, and versioning does not make the newest-version selection an independently monotonic fact.

**This is a known residual limitation and an F-03 release blocker.** Do not describe the trusted floor as rollback-proof against storage/account administrators. The operational design must add an independent anti-rollback anchor outside the S3 account/storage-admin control plane—for example, a separately governed account/service with an append-only monotonic checkpoint record and conditional advancement. The verifier must compare the loaded floor against that external anchor and fail closed on a lower generation, sequence, or mismatched checkpoint identity. The anchor's update authority must be separated from S3 publication credentials, and its recovery procedure must not permit silent reset/re-baselining. A signed manifest alone is insufficient if an attacker can replay an older valid signature.

### Adversarial evidence status

| Threat | Result/status |
| --- | --- |
| Candidate substitution through mutable latest key | Existing test proves exact VersionId retrieval |
| Candidate bytes/content mismatch against manifest pin | Existing test proves fail-closed |
| Missing pinned candidate version | Existing test proves fail-closed |
| Rollback to a lower candidate than the supplied floor | Verifier checks floor sequence and fails closed |
| Restore an older valid trusted-floor manifest | **Not detectable without independent monotonic anchor** |
| Restore floor, candidate, and local audit together | **Not detectable by this single-host v1 trust model** |
| S3 administrator deleting/rewriting retained versions | **Not qualified; requires external retention/account controls** |

The synthetic tests are logic-level evidence only. They cannot establish actual AWS IAM, S3 Versioning, Object Lock, account separation, administrator custody or deployed configuration. These must be verified in the final real-S3 qualification.

## Checkpoint advancement

Checkpoint advancement is a human-controlled operation:

1. Preserve the current audit file, candidate versions and trusted-floor
   manifest version.
2. Verify the current audit chain and compare it with the pinned candidate and
   accepted trusted floor.
3. Investigate any mismatch, stale checkpoint, missing pinned version, rollback
   or unanchored-suffix policy failure. Do not publish a replacement to clear
   an integrity error.
4. Under the application identity, emit a new candidate checkpoint for the
   current sandbox audit head.
5. The operator independently reviews the candidate, event sequence and
   reason for advancement.
6. Publish the candidate as a new S3 object version and capture its VersionId.
   Update the manifest's candidate pin fields to that exact version. Until the
   manifest update succeeds, the API continues reading the previously pinned
   version; the suffix/age policy may pause operations.
7. Advance the trusted-floor checkpoint fields only after the operator
   explicitly accepts the new checkpoint. Preserve prior S3 versions and
   record the operator, timestamp, checkpoint ID and review evidence outside
   the application-writable store.

The API role must never receive the operator publishing credentials. The
manifest is the operator-controlled pointer to the exact immutable candidate
version; the application cannot change that pointer.

A lifecycle operation uses the manifest version it read at the start of its
verification. If an operator updates the manifest concurrently, an already
in-flight operation may finish using the previously pinned candidate. For a
strict checkpoint cutover or emergency revocation, pause approval routes and
drain in-flight operations before publishing the new manifest. Do not treat a
manifest update as instantaneous cancellation of work already in progress.


## Concurrency, checkpoint freshness and residual windows

All sandbox approval lifecycle operations on one host are serialized by a
private application-owned policy lock. The lock covers S3 candidate/floor
verification, the per-approval transition and its audit append. This prevents
concurrent requests for different approval IDs from all passing the same
unanchored-suffix check and collectively exceeding the configured suffix cap.
The per-approval lock is then acquired, and candidate/floor verification is
repeated while that lock is held, immediately before the record is read or
changed.

This is a single-host guarantee. Do not share the file-backed store across
hosts or NFS. The trusted-floor manifest pins the candidate's exact S3
VersionId, checkpoint ID, sequence, head hash and publication time. The API
retrieves that exact version rather than the mutable latest object. Candidate
rollback or replacement therefore fails closed unless the operator-controlled
manifest is also changed. The manifest itself remains part of the trusted
computing base: operator IAM, version retention and protection against
manifest rollback must be independently verified.

The suffix is a deliberate risk budget, not a claim that unanchored events are
tamper-proof. A configured maximum of N permits at most N audit events after
the candidate checkpoint to remain outside the anchored prefix. Each state-changing operation reserves one event immediately before its
record transition and audit append, after authentication, state validation and
idempotency checks. A mutation that would take the suffix beyond N is rejected
before the record changes. An identical, already-proven consume retry does not
append a new event and does not consume another suffix slot. Read-only
inspection and decision retrieval do not reserve an event and remain available
at the configured cap.

A maximum of zero is an explicit stop for state-changing approval operations:
no mutation can append an event without creating an unanchored suffix. For the
strongest usable assurance, choose a maximum of one and publish/accept a
checkpoint after each successful audit append before permitting the next
mutation. This can pause the service between operator publications. A larger
suffix improves availability but increases unanchored history exposure.
Select N and checkpoint age/cadence together based on the rollback/replay
window the owner will accept. Do not choose a production value implicitly in
code or infer that a low age limit removes the suffix risk.

## Interrupted record writes before audit append

A process can stop after the approval record is saved with
`audit_status="pending"` but before the corresponding audit event is appended.
That state is not equivalent to a successful transition. On restart, automatic
reconciliation is allowed only if the audit contains the exact complete
lifecycle and matches the record's scope, actor, receipt, timestamps and
consumption details. If the event is missing, partial, conflicting or corrupt,
the operation remains unavailable for operator review; do not reset the
record to pending, delete the event, truncate the log, or generate a replacement
checkpoint to make it pass. Preserve the record and audit bytes, compare them
with the last trusted floor, and record an operator-controlled recovery
decision outside application-writable storage.

## Failure and recovery

Approval operations pause if either object is missing or unreadable, if the
pinned candidate VersionId is missing or does not match its manifest, if S3 is
unavailable, if the candidate or floor has the wrong authority/store ID, if
the candidate regresses behind the floor, if the local log no longer contains
the trusted floor, or if freshness/suffix policy is exceeded.

On failure:

1. Stop approval-sensitive operations; do not delete or rewrite audit data.
2. Preserve the active audit file, candidate, trusted floor, S3 object versions
   and relevant logs/metadata.
3. Compare local history with the last independently retained trusted floor.
4. Determine whether the event is checkpoint loss, stale publication,
   truncation, full-store rollback, a same-sequence fork or an S3 access issue.
5. Record the investigation and recovery decision outside application storage.
6. Resume only after an operator has verified the history and deliberately
   published a new candidate/floor pair.

If every trusted floor copy is lost, do not export the current local head and
silently declare it trusted. Re-baselining requires a separately reviewed
owner decision and explicit evidence that the previous trust anchor was lost.

## Verification status and remaining operational gates

The repository tests use synthetic S3 objects and temporary audit storage.
The Linux two-UID proof demonstrates a separate operator-owned read-only
checkpoint filesystem boundary on a GitHub-hosted Linux runner. Neither test
proves that a production S3 bucket, IAM policy, operator identity, backup
process, deployment environment or selected policy values have been
provisioned.

Before production use, independently verify the actual bucket, exact IAM
permissions, operator credential separation, version retention, backup and
recovery, stable store ID, chosen age/suffix limits and the deployed API
configuration. No production deployment or permission change is authorized
by this runbook.


## Independent monotonic anchor backend (runtime-enforced)

The verifier now requires a monotonic anchor from DynamoDB in addition to the
S3 candidate and trusted-floor manifest. This table must be deployed in a
**separate AWS account** governed by a different administrator/security
boundary from the checkpoint S3 account. Same-account DynamoDB is not accepted
as the intended independent trust boundary.

Runtime configuration:
- `AGENT_SANDBOX_AUDIT_ANCHOR_DYNAMODB_TABLE`: exact table name.
- `AGENT_SANDBOX_AUDIT_ANCHOR_AWS_REGION`: region (optional if normal AWS region is set).

The reader uses `GetItem` with `ConsistentRead=True` for the store ID key.
The row contains a generation number and canonical JSON anchor. The code checks
that the JSON generation matches the DynamoDB generation attribute. Missing,
malformed, mismatched, or unavailable anchors fail closed on every approval
lifecycle verification. The verifier compares authority, store ID, sequence,
head hash, checkpoint ID, timestamp, and candidate VersionId with the S3 floor.

The app runtime identity in the application AWS account needs only
`dynamodb:GetItem` on the exact table ARN through a cross-account resource
policy and role trust setup. It must not have `PutItem`, `UpdateItem`,
`DeleteItem`, `Scan`, `Query`, table administration or IAM permissions.
The independent anchor publisher has separate credentials and is allowed to
bootstrap once or advance by conditional `PutItem`; it must not be available
to the application process. The conditional expressions are:
- bootstrap: `attribute_not_exists(store_id)`
- advancement: `generation = :expected`

The advancement function validates generation +1 and monotonic floor
progression before its conditional write. Concurrent/stale publisher attempts
fail. This prevents normal stale-writer races; it does not prevent a DynamoDB
administrator in the anchor account from rewriting/deleting data. Account
governance, CloudTrail alerting, deletion protection, PITR, restricted break-
glass, and independently retained recovery evidence are required to defend
against administrator compromise. PITR is recovery support, not a monotonicity
proof.

A CloudFormation table template is provided at
`infra/monotonic-anchor/dynamodb-table.yaml`. Review and deploy it only in
the dedicated anchor account after AWS signup, account separation, and policy
review. The template enables encryption, point-in-time recovery, and deletion
protection. It does not create cross-account roles or policies.

### Bootstrap sequence

1. Pause approval routes and drain in-flight requests.
2. Create and review the S3 candidate plus pinned floor exactly as described
   in the bootstrap steps above.
3. In the separate anchor account, use the publisher identity to initialize
   the DynamoDB row exactly once with the reviewed pinned floor:
   `DynamoDBAnchorStore.bootstrap(floor, authority="sandbox", store_id=...)`.
   Do not run bootstrap on an existing row; it rejects overwrite.
4. Confirm independent account ID, table ARN, key, generation 1 and payload
   against a second-person review/audit record.
5. Configure runtime table/region and cross-account read-only role; verify
   strong read returns the exact anchor and the runtime role cannot write.
6. Resume approval routes only after a successful read-only test. Missing or
   mismatched anchors must remain fail-closed.

### Advancement sequence

1. Pause approval routes and drain operations.
2. Verify current audit, floor, candidate pin and current DynamoDB anchor.
3. Publish new candidate version and new S3 floor, with exact candidate
   VersionId. Do not rebaseline after any integrity failure.
4. Have the separate publisher read current anchor and invoke
   `advance(current, new_floor, authority="sandbox", store_id=...)`.
   Its DynamoDB conditional put requires the stored generation to equal the
   expected current generation. Preserve prior anchor state through account
   audit/recovery controls.
5. Verify floor and anchor match exactly, then test runtime enforcement and
   confirm stale-generation writes fail. Resume routes.

The S3 floor and DynamoDB anchor are not one distributed transaction. Keep
routes paused during advancement: an intermediate mismatch is expected to
fail closed. Never leave a cutover half-completed or silently reset generation.


### IAM policy shape (reviewed before account provisioning)

Application identity policy in the application account (attach to the exact
runtime role; the table's resource policy in the anchor account must also
permit that role):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ReadOnlyMonotonicAnchor",
      "Effect": "Allow",
      "Action": "dynamodb:GetItem",
      "Resource": "ANCHOR_TABLE_ARN"
    },
    {
      "Sid": "PreventAnchorMutationByRuntime",
      "Effect": "Deny",
      "Action": [
        "dynamodb:PutItem",
        "dynamodb:UpdateItem",
        "dynamodb:DeleteItem",
        "dynamodb:BatchWriteItem",
        "dynamodb:Scan",
        "dynamodb:Query"
      ],
      "Resource": "ANCHOR_TABLE_ARN"
    }
  ]
}
```

Publisher identity in the anchor account receives `dynamodb:PutItem` on this
single table only, and no table-management permissions. The application role
must not be trusted by the publisher role. Review both identity and resource
policies, trust relationships, account IDs, and CloudTrail data-event coverage
before enabling the runtime. These policy examples are guidance, not deployed
or validated IAM evidence.


### Legacy v2 anchor migration (mandatory, non-destructive)

Schema v3 intentionally rejects v2 records. There is no supported in-place
conversion path: the bootstrap operation is create-only, and advance validates
the current record as v3 before it can write. **Do not delete, reset, overwrite,
or lower the generation of a v2 row to make v3 bootstrap succeed.**

Use a new table (preferred) or a separately isolated new key namespace. The
old v2 row remains preserved as historical evidence and is never used as the
v3 runtime anchor.

1. Pause all approval-sensitive routes and drain in-flight requests.
2. Export and preserve the complete v2 DynamoDB item, its table ARN/account,
   CloudTrail evidence, S3 floor/candidate objects and exact VersionIds.
3. Independently reconstruct and verify the v2 floor against retained audit
   history. Verify authority, store ID, sequence, head hash, checkpoint ID,
   timestamp and candidate object identity. If any field or historical
   evidence is missing, conflicting or unverifiable, stop; do not migrate.
4. Independently create a complete v3 floor/candidate pin, including
   candidate_legacy_entries, and verify both checkpoint envelopes against
   the retained local history. The v3 candidate must not be inferred solely
   from the v2 anchor payload.
5. Have a second reviewer record the old v2 item digest, new v3 floor and
   candidate VersionId, new table ARN/account, authority/store ID, and the
   reason for cutover. Keep this evidence outside application-writable
   storage.
6. Bootstrap the new v3 table once using DynamoDBAnchorStore.bootstrap.
   This creates generation 1 in the new namespace; it does not claim that the
   v2 generation has been numerically carried forward. The migration record
   must explicitly link the verified v2 state to the new v3 generation.
7. Independently read back and verify the v3 payload, table/account identity,
   generation 1 and exact floor/candidate binding. Verify the application
   role is read-only and cannot reach the publisher identity.
8. Switch runtime configuration while routes remain paused. Test fail-closed
   behavior and exact anchor/floor agreement before resuming.
9. Retain the v2 table/item read-only under the prior retention policy. Do not
   destroy it as part of cutover.

Rollback of the runtime configuration to v2 is not an acceptable recovery
path after v3 is active. Recovery requires a separately reviewed decision
that preserves both generations and establishes which state is authoritative.

### Publisher authority: explicit CAS trust-boundary limitation

The SDK advance method performs application-level validation and a
conditional PutItem compare-and-swap. That protects against ordinary stale
writers that use this method. It is **not a DynamoDB-enforced monotonicity
boundary against a principal that holds dynamodb:PutItem**: that principal
can call the DynamoDB API directly with an unconditional PutItem, replacing
the row and bypassing the SDK's checks and condition expression. The SDK
cannot constrain how a holder of those AWS credentials constructs a separate
API request.

Consequently, the publisher credential is a root-of-trust capability, not a
routine application or broadly distributed operator credential. Before
qualification, place it behind a separately administered publication
boundary (for example, a narrowly scoped publication service or controlled
operator workflow) that authenticates and authorizes each request, validates
the complete proposed state, and is the only workload permitted to assume
the publisher role. Do not expose publisher credentials to the application
process, developer workstations, CI jobs, or general-purpose automation.
Require independent approval for publisher-role assumption and changes to its
trust/policy; alert on every anchor write and retain write evidence outside
the anchor account's mutable control plane.

The publisher role's PutItem permission still means a compromise of that
role
or its credential can bypass wrapper CAS. IAM policy scoping to one table
reduces blast radius but does not make the ConditionExpression mandatory.
The application role must remain read-only. If the threat model requires
resistance even to a compromised publisher principal, this DynamoDB design
alone is insufficient; use a backend whose authorization boundary enforces
append-only/conditional advancement independently of caller-supplied request
parameters, or require a second independent authority to attest each update.

A direct unconditional write test is intentionally retained as a negative
security-boundary demonstration. Passing SDK CAS tests must never be reported
as proof that a publisher credential cannot bypass CAS.
