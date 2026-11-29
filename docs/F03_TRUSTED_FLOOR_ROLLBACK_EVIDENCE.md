# F-03 trusted-floor rollback adversarial evidence (local/synthetic)

## Scope
Code and documentation review plus synthetic test additions only. No AWS resources, permissions, deployments, or production state were changed. No actual S3 qualification was performed.

## Result
- Candidate version pin: covered by existing exact-VersionId test.
- Candidate tampering/mismatch: covered by existing fail-closed test.
- Missing pinned candidate version: covered by existing fail-closed test.
- Candidate pointer/latest substitution: covered by existing exact pinned retrieval test.
- Candidate sequence regression against supplied trusted floor: enforced by verifier.
- Trusted-floor rollback: **unresolved by code alone**. A valid older floor passes schema validation because the manifest contains no independent freshness/monotonic reference. New test `test_valid_trusted_floor_has_no_intrinsic_rollback_freshness` documents this boundary.
- Rollback of floor + candidate + local audit as a complete set: outside current single-host v1 threat model; cannot be detected without a trust anchor external to those stores.

## Required remediation before operational qualification
Implement or provision an independently administered monotonic anchor (e.g. separate account/service with append-only checkpoint generation/sequence and conditional advancement). The verifier must reject floors whose generation, sequence, or checkpoint identity is older/different than the external anchor. Separate its update credentials from S3 publication. Signed old manifests are not sufficient anti-rollback.

## Verification evidence
The existing suite previously passed at PR #54 head `d95a7e118dcc805260371ac8dd2743f2ec0550bf` (493 passed, 2 skipped, 88% coverage; historical CI evidence only). This new branch adds one focused boundary test and runbook clarification. A fresh CI run is required to report results for this change; no local Python execution environment was available in this session.

## Real S3 qualification
BLOCKED. AWS identity connection works, but S3 returned `NotSignedUp` for this account. Do not activate S3 or provision resources without explicit approval. Qualification remains pending actual service activation and independent anchor design/provisioning.


## Independent monotonic anchor implementation (code-level)

Added `stage2_sdk_ai/external_monotonic_anchor.py` with:
- strict anchor schema, authority/store identity, positive generation, floor sequence/head/checkpoint ID/time, and optional candidate S3 VersionId;
- exact floor-to-anchor binding (sequence, head hash, checkpoint identity, timestamp, and candidate version pin);
- proposed advancement checks: generation must increment exactly one, sequence cannot regress, same-sequence fork is rejected, and timestamp cannot regress;
- `verify_checkpoint_with_anchor` strict entry point that checks the independently supplied anchor before invoking the existing policy verifier.

Adversarial tests added in `tests/test_external_monotonic_anchor.py` cover altered/rolled-back floor fields, missing/malformed anchor, skipped/replayed generation, sequence rollback, same-sequence fork, timestamp regression, and candidate VersionId mismatch.

## Important implementation boundary
This is a verifier contract and advancement validator, **not a deployed anchor service**. Atomic compare-and-swap persistence, append-only retention, authenticated transport, authorization separation, durability, recovery, and anti-administrator rollback must be provided by an independently administered backend. The module does not itself store state or prove that a supplied anchor is authentic/latest. Production callers must retrieve it from that backend and use the strict wrapper; no integration has yet been qualified. A storage backend that permits rollback by the same administrator is not independent enough.

## Current verification
- GitHub Actions run **645** executed against commit `deed7b9438165da7e4852ceef326f9ef73732e58` (2026-11-29); all 8/8 checks succeeded.
- Python 3.11, 3.12, 3.13, and 3.14 each ran the full suite: **500 passed, 2 skipped**. The new `tests/test_external_monotonic_anchor.py` was included and reported **50 statements, 0 missed (100% coverage)** in the coverage report.
- Ruff strict passed in each build matrix job. Focused approval recovery tests passed: **137 passed**.
- Python 3.15 SDK transport checks and Linux two-UID checkpoint proof also passed.
- These results establish test-level validation of the anchor validator, not an operationally deployed independent anchor backend.
- Real S3 qualification: BLOCKED by AWS signup Step 3 error 880104; no AWS resource changes made.


## Backend and runtime integration implementation

Added:
- `stage2_sdk_ai/dynamodb_monotonic_anchor.py`: DynamoDB backend with strongly consistent GetItem, one-time conditional bootstrap, and generation-conditional PutItem advancement (CAS).
- Runtime enforcement in `audit_checkpoint_store.verify_sandbox_audit_log_from_s3`: every verification reads the configured DynamoDB anchor and requires exact binding to the S3 floor before candidate validation and checkpoint policy. Missing backend/table/row, read failure, or mismatch fails closed.
- `infra/monotonic-anchor/dynamodb-table.yaml`: DynamoDB table template with SSE, PITR and deletion protection.
- `docs/SANDBOX_AUDIT_CHECKPOINT_RUNBOOK.md`: separate-account deployment, read-only application access, publisher separation, bootstrap and paused advancement procedure.
- Backend tests for strong read, bootstrap cannot overwrite, conditional advancement and stale writer rejection.

**Qualification still pending:** these latest integration changes have not yet been tested by CI. The table is not provisioned, and separate AWS-account separation, cross-account IAM, publisher credentials, CloudTrail monitoring and actual runtime qualification have not been verified. The S3 and anchor cutover is a non-transactional two-store operation; route pause/drain is required during bootstrap/advancement.


## CI for backend/runtime integration commit

Latest PR head: `28ff36f2dbb022776c48f12c311c68922f28dafc`.
Actions run `46211386936` was created for this exact head. At evidence refresh,
the 7 build/SDK jobs were queued and the Linux two-UID proof was running or
completed separately; **the new backend/runtime tests have not yet produced
a completed CI result**. Do not extrapolate the earlier 500-pass CI to these
new changes.


## Adversarial review remediation — candidate monotonicity, verified advancement, bootstrap (baseline f1aa8f3)

Baseline retained unchanged: `f1aa8f39792ac98bbaaa9847b40b81113c637d12`.

Implemented on branch `f03-anchor-advancement-hardening`, draft/working PR #58:
- Anchor schema format **v3** binds floor and candidate `legacy_entries` counts in addition to sequence, head hash, checkpoint ID, timestamp, and exact candidate VersionId. Older anchor formats are rejected; migration/re-bootstrap requires an operator-reviewed, paused route procedure.
- Advancement rejects candidate sequence rollback and same-sequence identity/time/version/legacy-count forks.
- Candidate metadata consistency requires the candidate not precede the floor; same-sequence head and legacy counts must match; candidate timestamp cannot precede floor.
- Bootstrap and advancement require a complete candidate pin, including `candidate_legacy_entries`, and an exact candidate checkpoint envelope matching the pin.
- Publisher-side verification checks floor and candidate checkpoint envelopes against local audit history before persistence.
- Regression tests cover nonzero main-authority legacy counts and reject candidate legacy-count substitution.

## Verification status of this remediation

The CI trigger gap was that both workflows filtered `pull_request.branches` to `main`, while PR #58 targets `security/approval-f01-f02-remediation`. Both workflow filters now include that remediation base branch.

GitHub Actions run **683** passed against exact head `6dc8beb36b47042f4589cecfb29e4a4ff60f918a`:
- Python 3.11, 3.12, 3.13 and 3.14: **518 passed, 2 skipped** in each full-suite run.
- Focused approval recovery tests: **138 passed** in each build matrix job.
- Ruff strict, dependency audit, coverage gate (80% minimum), wheel/sdist build, CLI checks and read-only storage audit all passed.
- SDK transport compatibility on Python 3.13, 3.14 and 3.15 passed.
- Linux two-UID checkpoint proof run **201** passed.

This is software-level CI evidence only. No local Python execution was performed in this session. Real S3/DynamoDB qualification remains separate and blocked; no AWS resources or permissions were changed.


## Independent review follow-up — F-03-R1 and F-03-R2

Review baseline: `8cc0e4259a198963085c1f5b8e81db00dc9ebb78`.
Remediation is limited to repository tests and documentation. No AWS resources,
IAM policies, credentials, deployments, or production state were changed.

### F-03-R1 — v2-to-v3 migration safety

- Confirmed there is no supported in-place migration: v3 validation rejects
  v2; bootstrap is create-only; advance requires a valid v3 current anchor.
- Added a regression test preserving a legacy v2 record while bootstrapping a
  v3 record in a distinct namespace.
- Added a mandatory non-destructive migration procedure: pause/drain, preserve
  old evidence, independently verify history, build a complete v3 pin, obtain
  second-person review, bootstrap a new table/namespace at generation 1,
  verify read-only runtime access, and retain v2 evidence.
- No automatic v2 conversion or destructive reset was introduced.

Disposition: **procedural migration path specified; operational migration
not performed or qualified.** The test uses a synthetic DynamoDB client and
does not prove a real AWS cutover.

### F-03-R2 — publisher credential bypass of wrapper CAS

- Added a negative test demonstrating that an unconditional PutItem can replace
  the anchor despite the SDK's CAS checks. This mirrors DynamoDB PutItem
  semantics; it is not a live AWS exploit test.
- Documented publisher PutItem as a root-of-trust capability. SDK conditional
  writes protect cooperating callers, not a principal that can issue direct
  unconditional writes.
- Required a separately administered publication boundary, restricted role
  assumption, no publisher credentials in the app/CI/developer environment,
  independent approval and monitoring of anchor writes.
- Explicitly recorded that table-scoped IAM permissions do not force callers
  to include a ConditionExpression. A compromised publisher principal remains
  capable of bypassing wrapper CAS.

Disposition: **trust-boundary limitation made explicit and operational
controls specified; technical resistance to publisher compromise is not
implemented.** If the threat model requires that property, replace or augment
this backend with an independently enforced append-only/conditional authority.

### Verification status

The test additions were committed before the documentation remediation.
A fresh GitHub Actions run for the resulting head is required. No test result
is claimed here until CI reports against the exact final commit SHA. AWS
DynamoDB/account-separation qualification remains pending.


## Test-hardening follow-up — migration and CAS races

Test commit: `0f179415dee3d22020edd2086b5f9610b3bb1d83`.

F-03-R1 migration coverage now exercises the legacy v2 item through the
DynamoDB store API: bootstrap against the occupied legacy namespace is
rejected, advancement of the v2 payload is rejected by v3 schema validation,
and the original item and generation are asserted unchanged. A separate v3
namespace is then bootstrapped at generation 1. This remains a synthetic
client test; it is not an AWS migration qualification.

F-03-R2 test coverage now includes simultaneous bootstrap attempts and
simultaneous advances from the same generation. The thread-safe fake applies
the conditional check and write under one lock to model DynamoDB's atomic
conditional-write behavior. Exactly one competing writer is expected to win.
Existing stale-writer and direct unconditional-PutItem boundary tests remain.

These tests improve the SDK-level concurrency model but do not establish
live-service semantics, cross-account isolation, IAM enforcement, or
resistance to a compromised publisher principal. Those remain operational
and architectural release gates.

CI for this test-hardening commit must be evaluated against the exact SHA
above; results from earlier heads are not evidence for these changes.
