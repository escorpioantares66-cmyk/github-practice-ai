# F-03 N3 Trust-Boundary Remediation and Remaining Findings Plan

**Status:** Non-deployment remediation plan; implementation and deterministic verification only.  
**Baseline review:** PR #54 `f1aa8f39792ac98bbaaa9847b40b81113c637d12`; PR #64 `980e3c54c4c75749a116306a026136c60da3a34b`.  
**Downstream implementation context:** PR #68 `6f58dd5008304e97ad905a7722b65f2b97c2a719`.  
**Tracking:** Issue #63; implementation follow-up PR #69.

## 1. Objective and security decision

F3 is not closed merely because the publisher and custodian use different verifier callbacks or because two registry files exist. Closure requires proof that (a) the signed transition is bound to the exact durable authority and operation, (b) publisher and custodian cryptographic roles cannot be substituted, (c) the broker receives only public verification material, and (d) the people, systems and configuration that control the two private keys and their trust roots are genuinely independent.

The code can enforce proof shape, signature role, key-material non-overlap, durable-state binding, certificate scope and fail-closed mutation behavior. It cannot establish who controls a private key, who can change the deployed registry files, whether workload credentials are isolated in the live environment, or whether AWS evaluates the intended effective permissions. Those require separately reviewable operational evidence.

## 2. Trust-boundary model

| Principal / component | Permitted authority | Must not possess |
|---|---|---|
| Publisher | Request typed broker lifecycle operations; read only the anchor state needed by its client | Broker transaction credentials; bootstrap credentials; publisher or custodian private keys in the broker; custodian private key; trust-registry write access |
| Broker | Authenticate mTLS peer; enforce certificate scope; verify both signatures; validate audit history; execute fixed intent transactions using its dedicated workload role | Publisher or custodian private signing keys; bootstrap authority; caller-selected transaction expressions or table names |
| Publisher signer | Sign publisher transition claims using its independently controlled private key | Custodian private key or custodian registry administration |
| Custodian signer | Independently witness the same canonical claims using a different private key and trust root | Publisher private key or publisher registry administration |
| Trust-configuration administrator | Approve and distribute public-key registry/configuration changes under audited change control | Ability to sign publisher or custodian proofs solely by virtue of configuration administration |
| Audit verifier | Read the exact trusted-floor object, pinned candidate version and monotonic anchor using its separately assumed read-only role | Broker transaction-writer credentials or any mutation/bootstrap permission |
| Bootstrapper / anchor publisher | Perform separately authorized genesis or monotonic-anchor publication actions | Runtime publisher/broker credentials; routine application authority |

The production topology remains one broker workload per `(authority, store_id)`. The broker loads public keys only. Publisher and custodian private keys remain outside the broker and are independently governed.

## 3. Normative F3 invariants and acceptance tests

### F3-TB-01 — Separate cryptographic roles

**Invariant:** Publisher and custodian registries have exact role labels and distinct public-key material. Each signature is verified only against its role's registry. Both signatures cover the identical canonical claims bytes and use different domain-separation prefixes.

**Code enforcement:**
- Exact registry schema and role validation.
- Duplicate JSON keys, duplicate key IDs, duplicate public-key material within a registry, and cross-role public-key overlap are rejected.
- Only active Ed25519 keys verify; revoked or unknown key IDs fail closed.
- Publisher and custodian signatures use separate domain prefixes.
- Loaded registry mappings are immutable after validation.

**Deterministic acceptance:**
- A valid pair of independently generated keys signs identical claims and verifies.
- Reusing one public key across roles fails during registry loading/verifier construction.
- A publisher signature made with the custodian domain fails publisher verification, and vice versa.
- Wrong-role registry, wrong algorithm, malformed key/signature encoding, duplicate IDs/material, revoked keys, unknown IDs, extra fields and altered claims all fail closed.
- Attempting to replace a key in a loaded registry raises `TypeError`.

**Relevant tests:** `test_native_verifier_accepts_two_independent_signatures_over_same_claims`, `test_native_verifier_rejects_invalid_or_cross_role_proofs`, `test_role_signature_rejects_the_other_roles_domain_separation`, `test_trust_registry_rejects_duplicate_key_ids_and_material`, `test_file_loader_rejects_shared_publisher_and_custodian_key_material`, and `test_trust_registry_key_mapping_is_immutable`, plus `test_trust_registry_direct_constructor_copies_and_freezes_mapping`.

### F3-TB-02 — Cryptographic scope includes authority

**Invariant:** A valid signature for one authority cannot be replayed under another authority even if store ID, intent ID, generation, transition version, fencing token and anchor digests happen to match.

**Required signed claims (exact schema):**
- `action`
- `authority`
- `store_id`
- `intent_id`
- `expected_generation`
- `transition_version`
- `fencing_token`
- `anchor_sha256`
- `proposed_anchor_sha256`
- `issued_at`
- `nonce`

**Code enforcement:** The broker persists authority on the durable intent at open. The transaction adapter derives the expected authority from that persisted record and compares it with the signed claims before any transaction. It never accepts transition-time authority from a request body to redefine the stored scope.

**Deterministic acceptance:**
- A valid proof with the persisted authority succeeds.
- Changing only `authority` while retaining every other claim fails.
- The rejected transition produces zero additional transaction calls.
- Missing, extra, malformed or wrong-type authority claims fail closed.
- The same authority binding is checked for commit, fence and abandon.

**Relevant tests:** `test_transition_proof_is_bound_to_persisted_authority`, `test_native_verifier_rejects_malformed_authority_claim`, `test_authority_claim_is_covered_by_both_role_signatures`, the exact-claim/schema tests in `test_publication_intent_security_contract.py`, and the production mTLS lifecycle test.

### F3-TB-03 — Durable operation and fencing binding

**Invariant:** Both signatures bind the action, authority, store, intent, expected generation, transition version, fencing token and hashes of the exact expected/proposed anchor payloads. A valid signature is not authorization to transition a different intent or current state.

**Deterministic acceptance:**
- Wrong action, authority, store, intent, generation, transition version, fencing token, expected-anchor digest or proposed-anchor digest is rejected.
- Expired/future-issued proofs and malformed nonce values are rejected.
- Exact replay is accepted only where the durable state machine explicitly allows the exact stored proof; changed proof content is rejected.
- Rejected proofs do not mutate the intent, pointer or anchor.

**Relevant tests:** proof scope/freshness tests, fencing-token and transition-version mismatch tests, `test_transaction_adapter_rejects_non_v2_proof_before_verifier_calls`, replay tests, and production lifecycle tests.

### F3-TB-04 — Broker does not hold signing authority

**Invariant:** The broker receives public verification keys only. No private signing key is accepted in the registry schema, committed to the repository, mounted into the broker, or exposed through the publisher interface.

**Deterministic acceptance:**
- Registry schemas reject unknown/private-key fields.
- Production factory loads separate publisher and custodian public registries and fails before listener bind if either is absent or malformed.
- No API route accepts caller-supplied registries, verifier callbacks, signing keys or boolean verification decisions.

**Operational evidence still required:** Secret inventory and workload configuration review demonstrating that neither private key, signing service credential nor secret-store read permission is available to the broker or to the opposite signer.

### F3-TB-05 — Certificate and authority scope

**Invariant:** The mTLS peer certificate fingerprint authorizes an explicit `(authority, store_id)` pair. Open authorizes before validation/reservation; commit/fence/abandon authorize against the authority and store persisted on the intent. Request headers and body fields cannot override the TLS peer identity or durable scope.

**Deterministic acceptance:**
- Unknown certificate, wrong authority and wrong store are denied for all lifecycle routes.
- Denial occurs before validator invocation or transaction mutation.
- Caller-supplied authority cannot redefine an existing intent.
- A transition authorized for one scope cannot be used for another.

**Relevant tests:** `test_denied_transitions_never_mutate`, `test_denied_open_runs_no_validator_or_mutation`, `test_reopening_under_another_authority_conflicts`, and `test_production_server_enforces_signed_lifecycle_transitions_over_mtls`.

### F3-TB-06 — Trust-registry administration and lifecycle

**Invariant:** Registry administration is separate from both signing roles and from the publisher workload. Registry updates are controlled, reviewed, integrity-checked and auditable. Revocation and rotation do not silently widen trust.

**Repository controls:** strict schema, role validation, duplicate-key rejection, cross-role material rejection, active/revoked status, broker-owned configuration and immutable in-memory registry mappings.

**Required operating procedure:**
1. Generate publisher and custodian key pairs independently; record public-key fingerprints only.
2. Record the authorized key owner, custodian, administrative group, generation method, creation date, intended role and revocation contact for each key.
3. Ensure no individual or shared secret store can silently substitute both signers' private keys.
4. Require separate approval for changes to each registry and an auditable change record containing old/new public-key fingerprints, key IDs, status changes, approvers and effective time.
5. Test rotation with an overlap period containing distinct active keys for the same role; test that revoked keys stop verifying after the broker reload/restart procedure.
6. Never copy private keys into the repository, broker environment, publisher workload, CI logs or issue comments.
7. Treat a registry/configuration administrator who can add arbitrary public keys as a high-trust principal; protect and independently audit that administrative path.

**Closure evidence:** registry file digests and versions; access-control/change-control evidence; public-key fingerprint register; separate signer custody attestations; successful rotation/revocation exercise; proof that the broker cannot retrieve either private key.

### F3-TB-07 — AWS workload and IAM separation

**Invariant:** The publisher cannot assume or pass the broker role, mutate either protected table, access the trust bucket, or alter trust-store operator configuration. The broker role can perform only the transaction-member operations and exact reads required by the implementation. The audit-verifier role is separately assumed and read-only. Bootstrap authority remains separate.

**Static evidence:** the three policy templates and role trust templates under `infra/monotonic-anchor/`, plus policy tests.

**Qualification evidence required (not authorized yet):**
- Effective policy evaluation including attached identity policies, resource policies, permissions boundaries, session policies and applicable SCPs.
- Explicit denial of publisher direct table mutations and broker non-transactional mutation paths.
- Verification of the broker's exact role trust and verifier-role external ID.
- Proof that publisher cannot assume/pass the broker role or modify role trust/configuration.
- Proof that the audit verifier has only exact S3 object reads and anchor `GetItem`, and receives credentials distinct from the transaction-writer client.
- CloudTrail evidence for role assumption and denied mutation attempts.

Static YAML assertions are not effective-IAM evidence.

## 4. F3 implementation delta in this follow-up

The review identified that PR #68 already enforced separate Ed25519 registries and rejected overlapping public-key material, but the signed claims and transaction adapter did not include `authority`. The durable intent already stored authority, and the broker already enforced certificate scope, but the cryptographic proof did not bind that part of the scope.

This follow-up adds:
- `authority` to the exact signed-claims schema and string-ID validation.
- Authority comparison against the durable intent record before transaction execution.
- Authority in the test proof builders and production lifecycle proof fixtures.
- Immutable mapping semantics for the loaded trust registry.
- Explicit domain-separation tests.
- A test that advances beyond the modeled 10-minute client-request-token window and asserts durable recovery does not issue a second transaction.

The authority-bound proof contract is explicitly versioned as schema v2; publisher/custodian registry and certificate-scope documents remain schema v1. Before any consumer signs or verifies this updated contract, all producer/consumer implementations must be updated together and reviewed at the same exact head. Do not mix old ten-claim proofs with the new eleven-claim schema.

## 5. Remaining findings — non-deployment work

### F1 — Operational security gates

**Code status:** The dossier found credential-shape/role-separation checks and read-only access design, but no evidence of live natural-person identity, MFA, credential custody, AWS account separation, deployed IAM or runtime configuration.

**Non-deployment work now:** Maintain an evidence checklist for:
- named natural-person requester/approver identities and MFA/step-up evidence;
- independent publisher, application, custodian and bootstrap credentials;
- separate AWS account custody and least-privilege policy mapping;
- one-host/private durable storage configuration and runtime revision pinning;
- credential rotation/revocation runbook and recovery exercise;
- audit/CloudTrail retention and monitoring ownership.

**Closure rule:** No source-only test can close these operational requirements. Mark them open until evidence is produced in a separately authorized qualification environment.

### F2 — v2-to-v3 migration safety

**Existing baseline:** The PR #54 runbook already specifies a non-destructive migration, route pause/drain, source-floor verification, generation continuity, read-back and fail-closed recovery. The code uses one-time bootstrap and generation/payload CAS.

**Non-deployment work now:** Convert the runbook into an operator sign-off checklist and failure matrix. Required cases:
- missing or malformed legacy floor;
- v2 floor and audit history disagree;
- anchor table already contains an item;
- candidate VersionId missing or does not match content;
- failure after bootstrap but before runtime cutover;
- runtime starts with mismatched floor/anchor;
- interruption during route pause/drain;
- stale publisher attempts advancement after a successful generation increment;
- attempted re-baseline after integrity failure.

**Acceptance:** Each failure leaves routes paused or the verifier fail-closed; recovery preserves the old state and evidence; no automatic overwrite, deletion or re-baseline is permitted. Live migration exercise remains separately authorized.

### F5 — PR #64 transaction and recovery integration

**Code status:** PR #64 already reconciles durable intent state before issuing a repeated open transaction and documents that DynamoDB `ClientRequestToken` is only a 10-minute duplicate-request guard.

**Non-deployment work now:** The regression suite must model token expiry and assert that recovery reads the durable intent and CURRENT pointer before any new transaction. It must also keep the terminal/non-OPEN case fail-closed, and retain proof/fencing mismatch, concurrency and response-loss tests.

**Qualification-only remainder:** Real DynamoDB atomicity/isolation, transaction cancellation semantics, service-side token expiry, throttling, response-loss and effective IAM still require Q1/Q3 evidence. No mock test is promoted to a real-service guarantee.

### F4 — Independent review and exact-head verification

The uploaded independent dossier is the review evidence for PR #54 and PR #64 at the exact SHAs stated above. The GitHub workflow records currently show both required workflows successful on each of those SHAs. Any code or policy change invalidates the relevant exact-head review/CI claim and requires fresh verification.

PR #68 has two accepted positive AI review verdicts at `6f58dd5008304e97ad905a7722b65f2b97c2a719`, with the second review's provenance limitation recorded in Issue #63. PR #69 changes the proof schema and therefore requires fresh exact-head CI and independent review; PR #68's verdicts do not automatically approve PR #69.

## 6. Verification evidence classes

- **E1 — Source:** implementation and exact line-level review.
- **E2 — Tests:** deterministic tests with backend assumptions explicitly stated.
- **E3 — Static configuration:** policy and deployment templates.
- **E4 — CI:** exact-head workflow results.
- **E5 — Operational:** independently verifiable deployed identity, IAM, custody, isolation and monitoring evidence.
- **E6 — Unverified:** no adequate evidence.

Do not upgrade E1–E4 into E5.

## 7. Execution order and release gates

1. Complete F3 test-first implementation and deterministic CI on PR #69.
2. Obtain two distinct AI reviews of PR #69's exact head, with reviewer identity/provenance, scope, findings and verdicts recorded in Issue #63.
3. Complete the F2 migration checklist/failure matrix and F1 operational evidence register as documentation-only work.
4. Complete F5 deterministic recovery and proof-binding tests; record real DynamoDB and effective IAM as qualification-only.
5. Reconfirm exact-head CI and the review status for PR #54, #64, #68 and the new follow-up separately.
6. Only after non-deployment work and independent review are accepted may a separate request be prepared for the dedicated disposable qualification account.
7. Account provisioning and Q1–Q4 live tests require separate explicit authorization. Production deployment requires a further independent authorization.

## 8. Prohibited actions under this plan

This plan authorizes read-only source inspection, repository documentation, deterministic tests, commits to the dedicated follow-up branch, CI and independent AI review only.

It does **not** authorize:
- AWS account provisioning or resource creation;
- IAM attachment or mutation, role assumption or credential use;
- bootstrap or monotonic-anchor publication;
- live DynamoDB/S3 qualification or Q1–Q4 execution;
- deployment, production enablement or service restart;
- merging PR #54, #64, #68 or the follow-up PR;
- changing `main` or release gates.

The dedicated disposable qualification account and Q1–Q4 authorization remain separate gates.
