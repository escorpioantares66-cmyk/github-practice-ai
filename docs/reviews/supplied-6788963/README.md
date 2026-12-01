# Supplied review dossiers — frozen candidate `6788963`

Record of two review dossiers supplied by Lee (Elim Agency) and filed here on
2026-12-01 by Claude (independent AI reviewer), together with what Claude did and did not verify.

**These are supplied third-party artifacts, filed as received. They are not Claude's own review.**
Claude's own reviews of PR #58 are the `F03_R2_INDEPENDENT_DESIGN_REVIEW*.md` files in `docs/`.

## Scope separation

| | PR #58 reviews (Claude) | These dossiers (supplied) |
|---|---|---|
| Subject | F-03-R2 Publication Authority **Contract** (design, docs only) | Frozen **candidate implementation** |
| Ref | PR #58, branch `f03-anchor-advancement-hardening` | `integration/reduced-history-candidate-2026-11-29` |
| SHA | `7cfcc72` … `54725d3` | `678896340230257a7188c2f0d30ae74d61c83ab9` |

Different SHA, different branch, different artifact. Nothing here changes the status of PR #58, which remains draft.

## Files (as received; SHA-256)

| File | SHA-256 |
|---|---|
| `Independent_Human_Security_Review_Dossier_6788963.pdf` | `4a2fa4f523b146af56e162f293c384c4f95853f798f985e0f1634b87556e2593` |
| `Architecture_Review_Dossier_6788963.pdf` | `0d9f06742f2826df89ebfb9bec1fb5f8fc8cc9b159344ada668cc5ac156518a6` |

Both are 4 pages, dated 2026-11-29, verdict **PASS WITH CONDITIONS**. Neither names a reviewer
(PDF author metadata: "anonymous").

## Dossier 1 — Independent Human Security Review

- Target: `678896340230257a7188c2f0d30ae74d61c83ab9`; CI run #748 (ID 46247643591) green.
- Open Critical/High: none. One historical finding, **SEC-01 (Moderate)**: WP3 verifier did not
  independently enforce the 60 s action-execution cap (it applied only the caller-supplied max-age,
  default 300 s). Fixed in `324fd4b` (+ style `dd7982b`): verifier applies `min(max_age_seconds, 60)`
  for `action_execution`; regression test uses a 61 s signed claim.
- Residuals (documented as non-defects): principal labels ≠ natural-person identity/MFA; WP2/WP3 are
  in-memory reference implementations; AWS anchor/S3/Object Lock/IAM are template + test artifacts;
  single-host file-backed authority (no NFS / shared disk); documented CI skips.
- Conditions (blocking until met, each needs a named risk owner):
  1. AWS operational qualification (anchor conditional-write semantics, IAM/account separation, S3 exact-version pinning, retention/Object Lock, recovery).
  2. WP2/WP3 production readiness (key custody, durable multi-process/multi-region state, linearizability).
  3. Human identity and separation of duties (natural-person identity, MFA) before production approvals.
  4. Relying-party pinning to the exact qualified commit; recompute scope digests at point of use.
  5. Recovery attribution: explicit, attributable, independently auditable; never infer authorization from incomplete records.
- Explicitly **not** qualified: AWS services, deployment isolation, production key custody, durable
  custodian state, multi-region behavior, trusted time, identity/MFA, Second Brain integration.

## Dossier 2 — Architecture Review

- Same SHA/branch/CI run. AR-1…AR-10: AR-1–AR-6, AR-9, AR-10 pass; AR-7 (storage) and AR-8
  (deployment/F-04) coherent design, operational proof outstanding. Open Critical/High/Moderate: 0.
- Noted gap: system-context diagrams are reconstructible but not recorded as ADRs.
- Conditions (architecture → operational gates), one per gate: ANCHOR, STORAGE, CUSTODIAN-WP2/WP3,
  IDENTITY, DEPLOYMENT/F-04, INTEGRATION (relying parties pin the exact SHA/contract).
- States that architecture approval does not mean any operational gate has passed.

## What Claude verified (read-only, 2026-12-01)

- Remote `integration/reduced-history-candidate-2026-11-29` head **equals** `678896340230257a7188c2f0d30ae74d61c83ab9`.
- That commit exists (author Lee Cooper, 2026-11-29T09:29:24Z, "docs: disposition CI skips and record lint correction").
- CI run 46247643591 is run #748, `push` on that branch, `head_sha` = that SHA, **completed / success**.
- `324fd4b` and `dd7982b` are both ancestors of the frozen SHA (ahead_by 6 and 2, behind_by 0).
- SEC-01 fix is present in `stage2_sdk_ai/barrier_snapshot_protocol.py`: `MAX_ACTION_BARRIER_AGE_SECONDS = 60`;
  issuer (line ~202) and verifier (line ~326) both apply `min(..., 60)` for `action_execution`. Test
  `test_action_execution_barrier_lifetime_is_capped_at_sixty_seconds` and a 61 s rejection case exist in
  `tests/test_barrier_snapshot_protocol.py`.

## What Claude did NOT verify

- **Authorship and independence.** The dossiers are anonymous. Claude cannot confirm that a human
  reviewer exists, who they are, or that they are independent of the implementation's authors. The
  title "Independent Human Security Review" is the document's own claim. Dossier 1 states AI assistance
  was used as a secondary aid. Until a named reviewer attests, treat this as an **unattributed
  review record**, not a satisfied human-review gate.
- Any other security claim (role separation, one-time consume, hash-chain integrity, fail-closed
  recovery, adversarial cases). Claude did not run the test suite or review those modules for this filing.
- Whether the reviewer "tools/environment" statement (static inspection, no AWS) is accurate.
- Whether the "Operational Qualification Plan" and "Architecture Review Specification" referenced exist
  or say what the dossiers describe; they were not supplied.
- CI coverage claims (focused approval-recovery tests, full suite, coverage gate) beyond the run's success status.

## Notes for Lee

- Both verdicts are conditional. None of the listed conditions is closed by these documents.
- The dossiers authorize no merge, deployment, AWS provisioning or production access, and nor does this filing.
- Per the dossier, any change to the frozen SHA voids both reviews. The branch head currently matches.
- Observation (Claude's, not from the dossiers): the dossiers' "independence" statements are phrased
  generically ("under the supplied security review package constraints"). A signed attestation with
  reviewer name, date and conflict-of-interest statement would make the gate auditable.
- This record is an independent AI reviewer's filing. It does not replace the independent human security review.
