# Reduced-History Integration Candidate — Provenance

**Status: UNVERIFIED CANDIDATE. Do not merge.**

Created 2026-11-29 as a separate branch. Existing PR branches #54, #58, and #59 remain untouched and open as evidence.

## Candidate construction

- Base: `main` at `4f5b5e6871fd10009a20f2d0c870a20adaa4c938`
- Source final tree: PR #59 head `fa9fcc4f33cef32ca3ded05baecee11bd3b49e50`
- Source tree SHA: `4ab36271aeb279b11fc36c60ed8ca43cba73aa47`
- Candidate branch: `integration/reduced-history-candidate-2026-11-29`
- Snapshot commit: `608a591ba62b4983a8e03c7c9c43c8903c699dec`

The candidate uses a single reduced-history snapshot commit whose tree is identical to the source PR #59 final tree, with `main` as its parent. This avoids replaying or rewriting any existing PR history. It is a **tree-level integration snapshot**, not an 11-commit logical reconstruction; logical workstream boundaries remain in the integration map for later review.

## Source branches preserved

- PR #54 — `security/approval-f01-f02-remediation`, head `f1aa8f39792ac98bbaaa9847b40b81113c637d12`
- PR #58 — `f03-anchor-advancement-hardening`, head `5c558a7a0e20ad5aa724cba6d629f2f5aca5b64e`
- PR #59 — `wp3-barrier-test-first`, head `fa9fcc4f33cef32ca3ded05baecee11bd3b49e50`

All three were open and draft at construction. No source branch, PR base, PR metadata, or commit history was changed.

## Verification gates (not yet satisfied)

- Verify candidate tree SHA equals the source tree and inspect base-to-candidate diff.
- Run full test suite, strict lint, security/dependency checks, build and applicable CI at the candidate SHA.
- Identify and resolve/disposition WP2 skipped tests.
- Ensure CI triggers for this branch and WP3 barrier tests execute.
- Independent human security review on the exact candidate SHA.
- Review operational blockers: AWS anchor custody/permissions/retention/runtime qualification, F-04 deployment/durable storage, F-02 identity/MFA assurance, Second Brain source-pin refresh.
- No merge, deployment, or production provisioning until separately approved.

The branch is a review candidate only; the snapshot's provenance and existing CI evidence do not establish that candidate SHA itself is verified.
