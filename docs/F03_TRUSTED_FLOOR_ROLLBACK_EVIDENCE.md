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
