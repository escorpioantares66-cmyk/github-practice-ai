# Independent Security Review — Reduced-History Candidate

**Status:** Advisory static review; NOT a substitute for an independent human security review. No merge or deployment authorization.

## Reviewed candidate code commit
- Security correction commit: `324fd4bac2e0cc68afc8f0c6937b6b7d67e77ffe`
- Source tree descended from PR #59 head `fa9fcc4f33cef32ca3ded05baecee11bd3b49e50`
- Reviewed paths: approval/authentication, audit checkpoint integrity/store, external monotonic anchor, DynamoDB anchor, WP2 custodian append protocol, WP3 barrier protocol, canonical audit schema, and candidate workflow.

## Finding resolved during review

### SEC-01 — Action-execution barrier verifier did not independently enforce the 60-second lifetime cap
**Severity:** Moderate (policy-enforcement gap)

The issuer limited action-execution barriers to 60 seconds, but the verifier used only the caller-supplied general max-age policy (default 300 seconds). A correctly signed action-execution claim with a lifetime above 60 seconds could therefore be accepted by a verifier configured with a 300-second general maximum.

**Correction:** Verifier now applies `min(max_age_seconds, 60)` for `action_execution` requests, independently of issuer behavior. A regression test constructs an issuer-signed claim with a 61-second lifetime and verifies rejection. Code and regression test were implemented in `324fd4bac2e0cc68afc8f0c6937b6b7d67e77ffe`; a Ruff E501 issue in that commit was corrected in `dd7982b702a2df82aa862a95d08b02dd1fad3852`.


## Skip disposition
The verbose full-suite run reports two skips:
- `tests/test_openai_sdk_transport_compat.py:16` — the candidate HTTPX2 stack is installed in its dedicated CI job.
- `tests/test_sdk_transport_network_compat.py:23` — the candidate HTTPX2 stack is installed in its dedicated CI job.

These are intentional dependency-stack skips, not skipped WP2 tests. The dedicated SDK transport jobs for Python 3.13, 3.14, and experimental 3.15 passed in run 46247444793. The WP2 custodian append tests are exercised by the full suite; their implementation remains reference-only and not production-qualified.

## Scoped review outcome
No additional code-level blocking finding was confirmed in the inspected paths. This is a limited source review, not a full line-by-line audit of every changed file or a formal threat-model validation.

## Explicit qualification / release blockers

1. WP2 append and WP3 barrier protocols are in-memory reference implementations. They do not prove production durable transactions, multi-process/multi-region replay state, or linearizability.
2. Independently governed monotonic anchor custody, account separation, operator write authority, application read-only IAM, and conditional-CAS behavior require real AWS qualification. The template alone is not evidence of deployed controls.
3. S3 exact-version pinning, version retention, Object Lock decision, IAM policy, and recovery procedures remain operationally unqualified.
4. F-04 private deployment isolation and durable storage qualification are outstanding.
5. Credential identities do not establish natural-person identity, MFA, or organizational approval independence.
6. The Second Brain client must refresh and pin the exact qualified contract/candidate commit.
7. Independent human security review on the final candidate SHA remains mandatory.

## CI evidence
The candidate workflow now emits pytest skip reasons with `-ra`. The full qualification run for the exact final candidate SHA must be complete and successful before this report can be upgraded to verified status. Do not merge, deploy, or provision production infrastructure based on this memo.
