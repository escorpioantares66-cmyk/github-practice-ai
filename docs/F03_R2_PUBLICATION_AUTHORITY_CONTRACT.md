# F-03-R2: Independent Monotonic Anchor Publication Authority

**Status:** Consolidated revision submitted for independent round-3 review  
**PR:** #58 (must remain draft and unmerged)  
**Design baseline:** `faca4dbc876b4b49902e77f9f61b72847a008723`  
**Prior contract:** `7cfcc72d296329c2990d7cb27f68e93444f774d7`  
**Reviews addressed:** Round 1 `docs/F03_R2_INDEPENDENT_DESIGN_REVIEW.md` (review branch commit `6f82efd1735072894770d26152fe54501c04167e`); round 2 `docs/F03_R2_INDEPENDENT_DESIGN_REVIEW_ROUND2.md` (review branch commit `efc88cf`, reviewing contract `c72a82bfa3865b8b8299bcb040109dc02876b5ec`)  
**Decision preserved:** Replace caller-held publisher credentials with a separately administered publication authority.  
**Audit evidence decision preserved:** The authority verifies against a separately administered, read-only audit-history copy. The application's writable audit file is not an authority verification source.

## 1. Purpose and security objective

The existing DynamoDB SDK validates proposed anchor advancement and uses conditional writes. A principal with `dynamodb:PutItem` can nevertheless issue a direct unconditional write and bypass those SDK checks.

This contract establishes a narrow publication authority that independently verifies evidence and enforces monotonic advancement. Application callers may request advancement but cannot construct or persist the trusted anchor.

The authority's audit-history source must be independently administered and read-only to the authority. A local application log, caller-uploaded log, or asynchronously copied file without a completeness protocol is insufficient.

The authority must fail closed if it cannot establish freshness, continuity, authenticity, authorization, or consistency with its independently retained publication history.

## 2. Existing implementation facts and boundaries

At the inspected baseline:

- `sandbox_approval.py` appends JSONL audit events under a file lock and fsyncs each append. Each event has a sequence, previous hash, event fields, and SHA-256 hash.
- `audit_checkpoint_integrity.py` verifies checkpoints against the local audit file. Its current verifier does not accept an independently supplied audit snapshot.
- `audit_checkpoint_store.py` verifies the S3 floor, reads the exact candidate S3 VersionId, and compares the floor with a strongly consistent DynamoDB anchor.
- `external_monotonic_anchor.py` enforces v3 generation, sequence, timestamp, identity, candidate-pin, and checkpoint-envelope rules.
- `dynamodb_monotonic_anchor.py` performs DynamoDB persistence operations. Its SDK-level condition is not a security boundary against a direct caller holding PutItem.

The publication authority must reuse the v3 validation rules but must not call a verifier that silently reads the application's local writable log.

This contract defines target architecture and qualification requirements. It does not claim that any target control is already implemented or qualified.

## 3. Decision and trust boundaries

Implement a dedicated publication service in a separately administered security boundary.

### 3.1 Application caller

May:
- Submit a narrowly scoped advancement request.
- Submit permitted lifecycle events through the authenticated audit append interface.
- Read its request status and resulting publication evidence, subject to authorization.

Must not:
- Hold `dynamodb:PutItem` or equivalent anchor-write permission.
- Assume the publication service execution role or publisher role.
- Select arbitrary S3 buckets, object keys, candidate versions, floor objects, or checkpoint envelopes.
- Supply authoritative audit history or an arbitrary anchor payload.
- Modify the independently retained audit copy, its retention policy, snapshot controls, publication evidence, or replication controls.

### 3.2 Publication authority

May:
- Authenticate and authorize callers.
- Read the current anchor using a strongly consistent read.
- Read only configured S3 floor/candidate sources and exact versions selected by its own policy.
- Read the independently administered audit-history copy and signed manifests.
- Verify audit freshness, continuity, integrity, completeness of accepted events, and required authenticity evidence.
- Apply the existing v3 validation rules.
- Perform the narrowly scoped conditional anchor write.
- Emit publication evidence to independent retention.
- Maintain a separately protected monotonic record of the latest audit snapshot accepted for each store.

Must not:
- Accept arbitrary DynamoDB writes or caller-supplied anchor JSON.
- Treat caller-provided generations, candidate references, or audit history as authoritative.
- Treat the local application audit file as independent evidence.
- Bootstrap over an existing anchor or silently repair, reset, or rebaseline after an integrity failure.
- Accept a snapshot that regresses, forks, fails to extend its previously accepted prefix, or exceeds configured freshness/suffix policy.

### 3.3 Audit custodian

A separately administered audit-ingestion and retention boundary controls:
- Append acceptance and per-store sequence allocation.
- Immutable audit-history retention.
- Snapshot creation and signing.
- Signed append receipts and snapshot manifests.
- Audit-source identity, retention, backup, restore, and recovery controls.

The application team must not administer this boundary. The publication authority has read-only access to retained lifecycle history and snapshot metadata; it has no permission to rewrite/delete lifecycle events, alter retention, administer signing keys, or change the custodian's recovery controls. A separately authenticated witness-append interface accepts structured publication-intent, completion, bootstrap, and abandon events into the distinct witness chain; each event includes store ID, intent ID (where applicable), event type, prior witness hash, and event-specific fields. The custodian validates the event type and lifecycle invariants, including at most one open intent per store, unique intent IDs, and legal disposition transitions. It cannot write lifecycle events or modify existing witness records.

### 3.4 Administrative separation

The publication authority, audit custodian, approval-governance, checkpoint/evidence, and alerting trust domains must be explicitly distinguished. The publication authority and audit custodian must not share a single administrator capable of independently changing both trust domains.

At minimum:
- Publication-authority administration and audit-custodian administration use distinct privileged identities and distinct accountable operator groups.
- No individual identity may unilaterally change both domains' role trust, verification-key trust roots, retention/immutability settings, or recovery configuration.
- Any cross-domain change (including key trust, role trust, retention, or recovery) requires two-person approval with one authorized approver from each administrative domain.
- Emergency break-glass access is time-bounded, independently approved, separately logged, and reviewed after use. Break-glass must not silently bypass evidence checks or authorize ordinary re-bootstrap.
- Alerting and evidence destinations must be outside both the application and publication-authority control planes.

A single independent administrator controlling both authority and custodian is not an acceptable final deployment model.

## 4. Independent audit-history architecture

The independent audit sink is the authoritative committed event history for publication verification. The application's local `audit.jsonl` may remain an operational mirror, but it is not a trust source for the publication authority.

The initial implementation should use an authenticated append API and immutable, ordered event storage. Preserve existing event semantics and hash-chain rules unless a separately reviewed schema change is approved.

### 4.1 Canonical event envelope and producer binding

Each accepted event's canonical hashed object must include, at minimum:
- `store_id` and audit `authority`.
- `seq`: sink-assigned, one-based sequence number.
- `previous_hash`: hash of the immediately preceding accepted event, or 64 zeroes for the first event.
- Authenticated `producer_identity` and producer credential/key identity.
- Event-schema version.
- Existing event fields: action, approval ID, actor, event time, scope digest, and details.
- `hash`: SHA-256 of the canonical event object excluding the hash field.

Producer identity, store ID, and authority are mandatory members of the canonical hashed object. There is no alternative in which producer identity is merely carried in optional external metadata or an unsigned envelope. The signed receipt and signed snapshot manifest must also bind store ID, authority, schema version, and the producer identity associated with each accepted event or batch.

Canonical serialization must be deterministic and byte-for-byte specified. Duplicate JSON keys, non-finite numbers, malformed encodings, unknown schema versions, invalid sequence values, invalid hashes, and cross-store/authority splicing must be rejected.

The sink authenticates the workload independently of event-supplied actor fields. It assigns sequence numbers and validates the previous hash. A producer cannot choose an arbitrary sequence, producer identity, or chain reset.

### 4.2 Append API, idempotency, and atomicity

The audit custodian exposes:

`POST /v1/audit-stores/{store_id}/events`

Request:
- A bounded ordered batch of event bodies.
- A stable idempotency key per event, derived from the store identity and a stable transition identity.
- Authenticated workload identity through mutually authenticated transport or an equivalently strong workload credential.
- No caller-selected sequence number or previous hash is authoritative.

A stable transition identity is a server-generated immutable identifier for one logical lifecycle transition. It must remain unchanged across retries and must not be derived solely from mutable free-text fields. The idempotency key is domain-separated and scoped to store ID, authenticated producer identity, and transition identity.

Sink behavior:
1. Authenticate the producer and authorize it for the specified store and event classes.
2. Canonicalize and validate each event, including producer identity, store ID, and authority.
3. Serialize appends per store.
4. Assign the next contiguous sequence and previous hash.
5. Persist the entire submitted batch durably and atomically before acknowledging it.
6. Reject gaps, conflicting duplicates, invalid transitions where sink policy applies, and attempts to replace prior events.
7. Return signed receipts for the committed batch.

**Atomicity rule:** a batch is all-or-nothing. The API must not fall back to partial per-event durable outcomes. If atomic batch commit cannot be guaranteed, callers must submit one event per append operation. The prior contract's per-event reconciliation fallback is removed.

Exact replay of an already accepted idempotency key and identical canonical event content returns the original receipt without a second append. Reuse of the same key with different content is a security conflict and is rejected.

The publication request ID is separately scoped to store ID and authenticated caller identity. Reuse with different request content is rejected. The free-text `reason` is length-bounded, control characters are rejected or normalized, and it is treated as descriptive metadata—not authorization evidence.

### 4.3 Signed append receipt

The sink signs a canonical receipt containing at least:
- Receipt schema version and signing-key ID.
- Store ID, authority, producer identity, and producer credential/key identity.
- Accepted sequence range and event count.
- Previous and resulting head hashes.
- Event hash or batch digest.
- Idempotency key(s) and stable transition identity/identities.
- Sink commit timestamp from the custodian's trusted clock.
- Durable atomic commit outcome and receipt ID.

A receipt is issued only after durable commit. It proves that the custodian accepted the identified event(s), not that their business assertions were true.

### 4.4 Commit ordering, reconciliation, and lifecycle enforcement

A lifecycle transition is not reported as successfully audited or eligible for subsequent approval-sensitive use until the independent sink has acknowledged durable acceptance.

Required ordering:
1. Prepare the event from the validated transition.
2. Submit it to the independent sink.
3. Sink durably commits it and returns its signed receipt.
4. Persist/reconcile the local record and local audit mirror.
5. Mark the transition audit-complete only when the required receipt is verified and local state is reconciled.

If the sink commits but the response is lost, retry with the same idempotency key and identical content; the original receipt must be returned.

If the sink accepts the event but the local mirror write fails, the independent event remains committed. The local mirror is repaired from the sink by exact sequence and hash. The operation enters `RECONCILIATION_REQUIRED`; it remains fail-closed for approval-sensitive use until reconciliation is complete. No new event is fabricated.

If the sink is unavailable or rejects an event, the lifecycle operation fails closed. It must not report success based only on a local append. There is no asynchronous-only replication path that allows a lifecycle operation to become successful before independent durable acknowledgement.

All lifecycle event writers must use one enforced append choke point. The implementation must include:
- A central event-writer interface through which every lifecycle transition must pass.
- A repository-level guard test/inventory that fails when a lifecycle writer bypasses the choke point or can mark a transition complete without a verified sink receipt.
- Tests for success, rejection, timeout, lost response, mirror failure, reconciliation, and approval-sensitive blocking.

A written instruction to developers is not an enforcement mechanism.

## 5. Snapshot, freshness, and monotonic verification

The authority requires a consistent immutable view of the audit stream. A signed, internally consistent snapshot alone does not prove that it is the latest snapshot. The authority must establish freshness relative to acknowledged appends and relative to snapshots it has already accepted.

### 5.1 Snapshot API and manifest

The audit custodian exposes:

`GET /v1/audit-stores/{store_id}/snapshots/latest`

and, for reproducible review:

`GET /v1/audit-stores/{store_id}/snapshots/{snapshot_id}`

The response contains:
- Immutable snapshot ID.
- Store ID, authority, producer-binding schema version, and event-schema version.
- First sequence (1 for a full-history snapshot).
- Committed high-water sequence and hash.
- Event count and canonical content digest.
- Snapshot creation time from the custodian's trusted clock.
- Retention/immutability policy identifier.
- Signing-key ID and custodian signature.
- Ordered event records, or immutable segment references plus cryptographic proofs sufficient to reconstruct and verify the complete chain from sequence 1 through the declared high-water mark.
- A signed manifest binding all the above fields and the exact snapshot content.

For segmented snapshots, each segment must have contiguous sequence boundaries, previous/next hash linkage, a content digest, and inclusion in the signed manifest. No unverified gaps or omitted ranges are allowed.

### 5.2 Persisted last-accepted snapshot pin (B1)

For each store, the publication authority must persist an independently protected monotonic snapshot pin containing:
- Last accepted snapshot ID.
- Last accepted high-water sequence.
- Last accepted high-water hash.
- Manifest digest and custodian signing-key ID.
- Acceptance timestamp and authority decision/evidence ID.

The pin is publication evidence, not an application-controlled cache. It must be retained outside application-writable storage and protected against rollback by the same independent administrative separation required for publication evidence.

Before every advancement, the authority must:
1. Load the persisted pin using a strongly consistent read.
2. Verify that the live snapshot high-water sequence is not lower than the pinned sequence.
3. If the sequence is equal, require the same high-water hash and compatible snapshot identity/content; a different hash at the same sequence is a fork and is rejected.
4. If the sequence is higher, verify that the new snapshot contains the exact previously pinned sequence/hash and therefore extends the previously accepted chain prefix.
5. Reject a missing, reset, regressed, forked, or non-prefix-consistent pin/snapshot relationship and alert.
6. Once a snapshot has passed signature, chain, receipt-barrier, freshness, and prefix-extension verification, durably record its acceptance and advance the pin with a monotonic compare-and-swap before using that snapshot for any publication decision. This snapshot-acceptance record is independent of whether the subsequent anchor advancement succeeds. A failed or abandoned publication must not erase a snapshot already accepted by the authority. The pin update must be recoverable and must never regress; a crash after pin acceptance but before anchor publication is safe because the next attempt must present an equal or newer prefix-consistent snapshot.

The authority must never lower or recreate this pin through normal operation. Recovery of the pin itself is a break-glass event requiring independent evidence and two-person approval; it cannot be inferred from the currently presented snapshot.

### 5.3 Freshness and acknowledged-receipt lower bound (B1)

The custodian's `latest` operation must provide a linearizable high-water view relative to acknowledged append receipts, or expose a signed read barrier that lets the authority prove the snapshot includes every append committed before the barrier.

For each publication:
- The authority obtains/uses a signed append receipt or signed sink high-water barrier representing the minimum accepted sequence that must be visible.
- The selected snapshot high-water must be at least that sequence.
- The snapshot must not be older than the configured maximum snapshot age.
- The authority calculates the unanchored suffix from the current verified snapshot high-water minus the checkpoint sequence, after proving that the snapshot meets the receipt barrier and monotonically extends the persisted pin. The pin is a non-regression lower bound, not a substitute for the current snapshot high-water. A stale snapshot must never be used to reduce the computed suffix.
- A stale snapshot must not understate the suffix or make an old anchor appear fresh.

The maximum snapshot age and maximum unanchored suffix are mandatory, explicit, numeric deployment-policy values with units, approved by the security risk owner and recorded in the deployment evidence. They must not be left as implicit defaults, silently inferred, or tuned downward during an outage to permit publication. No production qualification or acceptance is allowed while either value is unset. The trusted clock source, allowed clock skew, and behavior on clock uncertainty must also be specified; clock uncertainty fails closed.

If the required receipt/barrier sequence is not present, or freshness cannot be proven, reject with `AUDIT_REPLICATION_LAG` (HTTP 503) or a distinct stable freshness error. Never accept a stale snapshot as a fallback.

### 5.4 Sink restore, failover, and sequence non-reuse (B1)

The custodian must prevent a backup restore or failover from reusing any previously acknowledged sequence number for different content.

Required controls:
- Preserve the sequence allocator/high-water and accepted idempotency/receipt index in a recovery domain independent of the restorable event-store image.
- Before serving writes after restore/failover, reconcile the recovered stream against the independently retained maximum acknowledged sequence/hash and receipt history.
- If the recovered stream is behind or conflicts, quarantine the store read-only. Do not accept new appends, reset sequence numbers, or mint replacement history.
- Recovery must resume only from a verified state that preserves the prior sequence/hash prefix and all previously issued receipts.
- If continuity cannot be established, quarantine the store and require an independently reviewed recovery/rebaseline procedure and explicit risk-owner authorization. Recovery must use a never-before-used immutable `store_id` and fresh bootstrap; the prior chain is retired and cannot be restarted under its old ID. A replacement store is not represented as continuation of the old chain.

### 5.5 Authority verification algorithm

For every publication request, the authority must:
1. Authenticate the audit custodian and verify the snapshot-manifest signature against a pinned trusted key.
2. Check store ID, authority, schema version, retention policy, and snapshot identity against out-of-band configuration.
3. Verify the persisted last-accepted snapshot pin and the non-regression/prefix-extension rules in §5.2.
4. Verify the freshness bound and signed append-receipt/read-barrier lower bound in §5.3.
5. Verify that the snapshot begins at sequence 1, unless a separately reviewed trusted genesis/checkpoint scheme is in force.
6. Verify every event's canonical hash, previous-hash link, exact contiguous sequence, and producer binding.
7. Verify the final event hash equals the manifest high-water hash and the event count matches the declared range.
8. Verify the requested floor and candidate checkpoint sequence/hash against the event at that exact sequence. Sequence zero uses the defined all-zero genesis hash.
9. Confirm snapshot high-water meets the highest sequence required by proposed floor/candidate evidence and all applicable acknowledged receipts.
10. Compute the unanchored suffix from the current verified snapshot high-water minus the checkpoint sequence, after verifying the request-bound barrier, freshness, and prefix extension; enforce the approved numeric suffix policy. The persisted pin is a non-regression lower bound only, never the suffix input.
11. Validate signed approval/denial/revocation evidence required by event type.
12. Record snapshot ID, manifest digest, high-water sequence/hash, pin-before/pin-after, receipt/barrier, age calculation, suffix, verification result, and custodian key ID in publication evidence.

The authority must use a pure verifier over fetched snapshot data. It must not call a helper that reopens the application's local audit file.

### 5.6 Completeness semantics

The custodian's high-water is the highest contiguous event sequence durably accepted by the independent sink. A signed append receipt is returned only after durable atomic commit. A successful lifecycle transition requires the relevant receipt. A signed snapshot represents every accepted event from sequence 1 through its declared high-water without gaps. A checkpoint at sequence N is verified only if the snapshot contains the exact event hash at N and its high-water is at least N.

This proves completeness of the independently accepted stream, not completeness of business actions that a compromised producer never submitted. That residual is controlled and bounded in §8.

## 6. Replication lag, reconciliation, and outage behavior

The independent sink is the authoritative append destination, not an eventually consistent backup.

### 6.1 Normal operation

Lifecycle event acceptance is synchronous with durable sink acknowledgement. The local audit file may be mirrored asynchronously for operational convenience, but it is never used by the authority to establish completeness.

### 6.2 Stable errors

Use stable failure categories, including:
- `AUDIT_REPLICATION_LAG`
- `AUDIT_SNAPSHOT_STALE`
- `AUDIT_SNAPSHOT_REGRESSION`
- `AUDIT_SNAPSHOT_FORK`
- `AUDIT_RECONCILIATION_REQUIRED`
- `ANCHOR_ROLLBACK_DETECTED`
- `PUBLICATION_EVIDENCE_MISMATCH`

Retryable service-unavailable responses may include required sequence, available high-water, snapshot ID, and bounded `Retry-After`; do not expose event contents or sensitive internals.

### 6.3 No unsafe waiting or fallback

- No unbounded polling while holding application or publication locks.
- No publication based on stale, regressed, incomplete, or non-prefix-consistent snapshots.
- No fallback to the application's local audit file.
- No automatic reduction of suffix/freshness limits to make stale evidence pass.
- No automatic rebaseline or checkpoint replacement.
- If the sink is unavailable, inconsistent, behind, or under reconciliation, approval-sensitive operations remain fail-closed. The exact runtime behavior is restated here and is mandatory; it is not delegated to an unspecified "existing runtime policy".
- An asynchronous spool is only a transport retry queue. It is not accepted audit history until a signed durable receipt is returned.

## 7. Publication API, candidate authority, and anchor advancement

The publication service exposes:

`POST /v1/anchors/{store_id}/advancements`

Request fields:
- `request_id`: idempotency identifier scoped to store and authenticated caller.
- `expected_generation`: caller's expected current generation.
- `reason`: bounded, sanitized justification.
- No caller-selected S3 location, candidate version, floor, checkpoint envelope, arbitrary anchor payload, or authoritative audit history.

### 7.1 Floor, candidate, staging, and checkpoint authority (B2)

The authority—not the application caller—selects the floor and candidate evidence:
- Bucket, prefixes, account, region, object naming rules, and expected encryption/retention controls are fixed in independently administered configuration.
- The authority derives/discovers the eligible candidate within those allowlisted sources using a deterministic, reviewed selection rule and reads the exact S3 VersionId it selected.
- The application cannot nominate an arbitrary object, version, prefix, bucket, or staging bundle that causes the authority to exercise broader read access as a confused deputy.
- If a prepared bundle is retained for operational reasons, it must be written only by an explicitly authorized publisher identity into a fixed allowlisted prefix. The authority validates the writer identity, schema, store, candidate identity, exact object version, and binding to the authoritative floor. Any operational reference is informational only and cannot influence source selection, allowlist evaluation, or the exact object/version read by the authority.
- The application identity is denied writes to candidate/floor/staging locations. Tests and actual IAM qualification must demonstrate this.
- The checkpoint envelope is signed by the independently authorized checkpoint producer/approver role. The producer role, signing-key trust root, allowed scope, and verification rules are configured independently. The application cannot sign or substitute the authoritative checkpoint envelope.
- The authority validates the exact envelope signature and its binding to store, authority, sequence/hash, checkpoint ID, candidate identity, and exact S3 VersionId.

### 7.2 Advancement protocol

The authority:
1. Authenticates and authorizes the caller for the configured store and operation.
2. Scopes the request ID to store and caller; rejects conflicting replay.
3. Reads the current anchor strongly consistently.
4. Confirms generation and canonical anchor payload agree.
5. Compares the live anchor with independently retained publication evidence as specified in §7.3.
6. Rejects a stale expected generation.
7. Selects the configured S3 floor and exact eligible candidate version itself.
8. Retrieves and validates the exact candidate envelope and its authorized signature.
9. Obtains, verifies, and durably accepts the fresh signed audit snapshot, receipt/barrier, and monotonic snapshot pin as in §5. The pin acceptance is completed before the publication decision and remains recorded even if publication later fails.
10. Verifies floor and candidate checkpoints against that snapshot, including sequence/hash and suffix policy.
11. Reuses v3 validation rules for generation +1, nondecreasing sequence/timestamps, same-sequence identity consistency, candidate identity, legacy-entry counts, and exact envelope binding.
12. Constructs the next anchor from verified current state and validated evidence.
13. Creates the durable write-ahead publication intent and obtains its separate custodian-witness receipt as required by §16.3; a store may have no other unresolved intent.
14. Performs a conditional DynamoDB write requiring both expected generation and exact previously read anchor payload.
15. Durably records the publication decision and completion evidence in independent retention and obtains the completion witness. It does not advance the snapshot pin again after publication.

The final conditional write remains mandatory. It protects against competing cooperating publishers; the authority boundary protects against application callers bypassing the SDK.

### 7.3 Anchor rollback, deletion, and re-bootstrap protection (B3)

Before every advancement, compare the strongly read live anchor against the latest independently retained successful publication record:
- Store/table/account/namespace identity must match.
- Generation and canonical anchor digest must match the last recorded result.
- The live anchor must not be older, absent, or inconsistent with the publication evidence.
- A mismatch, missing row, lower generation, or unexpected digest is `ANCHOR_ROLLBACK_DETECTED` / `PUBLICATION_EVIDENCE_MISMATCH`; alert and fail closed before any write.

The independent publication record must be append-only/immutable for the evidence-retention period and must include the last accepted anchor generation and canonical digest. It must not be writable or deletable by the application or ordinary publication request path.

Anchor-table controls must include:
- Deletion protection and tightly restricted table/resource administration.
- Protection against unauthorized table replacement, namespace changes, and point-in-time restore to an earlier state.
- Independent monitoring/alerting for table deletion, restore, replacement, row deletion, and administrative policy changes.
- A restore procedure that first compares restored state against independent publication evidence and refuses ordinary operation on mismatch.
- Tests for row deletion, table rollback/restore, and attempted re-bootstrap.

Deleted-row re-bootstrap is prohibited in normal operation. Bootstrap remains create-only and is never a repair path. Any exceptional recovery requires break-glass, two-person approval across the authority and custodian administrative domains, preservation of the old evidence, an independently reviewed recovery plan, explicit risk-owner authorization, and a new auditable decision. No automatic generation reset or silent reuse of a deleted namespace is allowed.

### 7.4 Idempotency and uncertain outcomes

Identical retries with the same scoped request ID return the original recorded outcome. Reuse with different content is rejected. If the DynamoDB write may have succeeded but the response was lost, the authority reads the anchor and reconciles it against the proposed canonical payload and independent publication record before retrying. An ambiguous outcome remains indeterminate until reconciled.

## 8. Integrity, authenticity, suppression, and residual risk (B6)

These properties must not be conflated.

**Integrity:** retained event history has not been modified, reordered, forked, or silently truncated. Enforced through canonical event hashes, contiguous sequences, previous-hash linkage, signed manifests, and immutable retention.

**Completeness of accepted events:** every event acknowledged by the custodian is present in the signed snapshot through its monotonic high-water. Enforced through synchronous durable receipts, monotonic snapshot pinning, prefix-extension checks, and full-chain verification.

**Authenticity:** the event's actor and business assertion are genuine. Producer authentication identifies the workload that submitted the event; it does not prove that a compromised workload told the truth. Consequential decisions require independent signed evidence.

The following event classes require independently verifiable signed decision evidence, bound to the exact store, request/transition ID, subject, scope digest, decision, policy/version, approver identity, issue time, expiry (where applicable), and unique replay-resistant decision ID:
- Approval or authorization grants.
- Denial decisions where the denial changes lifecycle state or blocks a previously permitted action.
- Revocation, cancellation, suspension, and withdrawal of an approval or authorization.
- Changes to approver eligibility, delegation, or approval policy that affect a decision.
- Any override, break-glass, or recovery decision that changes an approval-sensitive state.

The authority verifies signatures against independently administered approver trust roots and checks scope, identity, eligibility, expiry, revocation status, and replay. An approval receipt cannot be repurposed as evidence of denial or revocation, or vice versa. Denial and revocation evidence must be retained and independently verifiable; the design must not protect approvals while allowing their cancellation/revocation records to be suppressed without detection.

**Application suppression limitation:** a fully compromised application process can suppress an event before submitting it. Sink acknowledgement gating protects against implementation faults and partial failures, but is not a security control against a fully compromised producer. The custodian cannot prove that an event it never received should have existed.

The residual risk must be assigned to a named accountable security risk owner before acceptance. That owner must sign an explicit risk acceptance identifying the threat, affected event classes, compensating controls, operational consequences, and review/expiry date. Without signed risk-owner acceptance, F-03-R2 cannot close. If the risk is not acceptable, move the event-producing approval-sensitive transition into an independently administered service as the stronger design; merely replicating the application's log is insufficient.

## 9. IAM, key trust, rotation, compromise, and recovery (B4, B5)

### 9.1 Identity permissions

**Application identity**
- No anchor write, publisher-role assumption, audit-custodian administration, deletion, retention, snapshot-signing, or publication-evidence mutation permissions.
- May submit only authorized audit events and publication requests.
- Cannot write floor, candidate, checkpoint, or staging sources.

**Publication authority identity**
- Read current anchor and configured S3 evidence.
- Conditional write only to the exact anchor item/table scope.
- Read audit snapshots/manifests and verify signatures.
- Write publication evidence and monotonic snapshot pin only to their designated independently protected stores.
- Append structured publication-intent/completion/bootstrap/abandon events through the custodian's dedicated witness interface; cannot append lifecycle events or mutate either chain. The custodian enforces intent uniqueness, one-open-intent, and valid transitions.
- No lifecycle audit-history mutation, custodian administration, IAM/account/table administration, or signing-key administration.

**Audit producer identity**
- Append only to its authorized store and event classes.
- No update/delete, retention, restore, or snapshot-signing administration.

**Audit custodian identity**
- Controls append sequencing, immutable retention, snapshot manifests, and signing operations.
- Must not be assumable by the application or publication authority.

**Publication administrator and custodian administrator**
- Separate privileged identities and operator groups.
- Cross-domain trust, key, retention, and recovery changes require two-person approval as in §3.4.

**Approval-governance identity**
- Maintains approver eligibility/roster policy and authorizes roster/delegation changes under two-person governance/custodian approval.
- Cannot administer the audit custodian, publication authority, checkpoint signer, anchor, or alerting controls.

**Checkpoint/floor publisher identity**
- Writes signed, versioned checkpoint/floor records only to the configured evidence source.
- Cannot write the anchor, lifecycle audit chain, publication witness chain, approver roster, or its own trust roots.

**Evidence/alerting identity**
- Receives audit/publication/administrative telemetry and generates alerts in its independent account.
- Cannot alter source audit, anchor, publication evidence, approval, checkpoint, or custodian records.

**Account/domain/credential matrix (normative)**

| Identity class | Trust domain / account | Credential or key class | Permitted operations | Explicitly prohibited |
|---|---|---|---|---|
| Application workload | Application account | Workload credential | Submit authorized lifecycle events and advancement requests | Anchor writes, admin roles, source/evidence mutation, signing approvals/checkpoints |
| Publication authority | Publication-authority/anchor account | Service identity; authority signing key where required | Read evidence, scoped conditional anchor write and transactional intent-state transition, protected pin/evidence write, append structured witness event | Lifecycle audit append; custodian/admin; trust-root mutation |
| Audit producer | Application account, constrained workload identity | Producer credential | Append authorized event classes through custodian API | Update/delete, retention, snapshots, signing, sequence allocation |
| Audit custodian | Audit-custodian account | Receipt/manifest/witness signing keys | Append sequencing, immutable retention, snapshots/receipts; dedicated witness-chain append | Application/authority role assumption; unilateral cross-domain admin |
| Approval governance / approvers | Approval-governance account | Human hardware-backed approval keys; governance service credential | Sign scoped decisions and roster/policy changes; direct decision ingress | Anchor, audit-store, checkpoint/floor, custodian, alerting administration |
| Checkpoint/floor publisher | Checkpoint/evidence account | Checkpoint/floor signing keys | Sign and publish scoped checkpoint/floor artifacts | Anchor writes, lifecycle/witness mutation, approver-roster administration, self-trust changes |
| Evidence/alerting | Evidence/alerting account | Monitoring/ingestion identity | Independent log ingestion, alerting, evidence retention | Source mutation, trust/authorization changes, anchor or approval actions |
| Organization management/root | Organization management account | Hardware-backed MFA, break-glass credentials | Restricted account-level governance/recovery with independent approval | Routine workloads; unilateral quorum satisfaction; bypass of evidence controls |

This matrix is a required design artifact and must be instantiated with exact account IDs, role names, key IDs, resource scopes, and cross-account trust relationships before qualification. Values are deployment-specific and are not invented in this contract.

Actual identity policies, resource policies, trust policies, SCPs where applicable, and CloudTrail evidence must be reviewed. Policy examples and mocked policy tests are not qualification evidence. Policy examples and mocked policy tests are not qualification evidence.

### 9.2 Signing-key trust root and lifecycle

The publication authority must not trust keys merely because the custodian presents them.

- The initial custodian verification-key fingerprint and allowed key identity are provisioned through an out-of-band trust ceremony approved by both administrative domains.
- The trust root and key-authorization records are stored in independently protected configuration; the application and ordinary publication request path cannot modify them.
- Every receipt and manifest identifies the signing key and algorithm. Only explicitly authorized algorithms and key IDs are accepted.
- Rotation is overlap-based: the new key is independently authorized and distributed before use; old public verification keys remain available for the full retention and audit period of evidence they signed.
- Rotation events are signed/audited and require two-person approval across the authority and custodian domains.
- Revocation records include key ID, effective time, reason, authority, and scope. Historical validity is based on whether evidence was accepted into a verified pinned snapshot before the earliest plausible compromise time; a claimed signing time alone cannot establish pre-compromise validity. Current-use validity additionally applies all revocations/suspensions accepted through the request-bound barrier and compares expiry against trusted current time. The verifier fails closed when either historical or current-use validity cannot be established.
- On suspected compromise, stop accepting evidence under the affected key, quarantine affected snapshots/receipts, preserve forensic material, and require independently approved recovery/reissuance. Do not silently re-sign old evidence and present it as original.
- Break-glass key replacement must use the independent trust ceremony and cannot be authorized solely by the compromised custodian key.

A documented and executed qualification drill must cover normal rotation, overlap, retirement, compromise, revocation, historical verification, and recovery. Key lifecycle is a release gate, not a one-line operational note.

### 9.3 Break-glass

Break-glass procedures must define activation criteria, authorized identities, two-person approval, time limits, session recording, immutable external logging, actions permitted/prohibited, evidence preservation, notification, post-event review, and restoration of normal trust. Break-glass cannot disable rollback checks, bypass signed decision evidence, or authorize ordinary re-bootstrap.

## 10. Audit and publication evidence

Every publication attempt must record:
- Scoped request ID and authenticated caller identity.
- Store and authority identity.
- Previous generation and resulting generation, if successful.
- Previous and resulting canonical anchor digests.
- Floor and candidate checkpoint IDs, selection rationale, and exact candidate VersionId.
- Checkpoint-envelope signer identity/key ID and verification result.
- Audit snapshot ID, manifest digest, high-water sequence/hash, snapshot age, receipt/barrier, suffix, pin-before/pin-after, and custodian signing-key ID.
- Authorization, validation, and persistence outcome.
- Publication service version and deployment identity.
- Failure category and reconciliation/rollback evidence, where applicable.

Append receipts, signed snapshot manifests, publication decisions, snapshot pins, key lifecycle events, and role-assumption/write evidence must be retained outside application-writable storage and outside the publication service's ordinary mutable control plane.

Alert on every anchor write, unexpected bootstrap, direct-write denial, publisher-role assumption, failed signature, sequence gap/fork, conflicting duplicate, replication lag, snapshot staleness/regression, pin mismatch, anchor deletion/restore, key rotation/revocation, break-glass activation, and authority/policy change. Alert destinations must be independent of the application and publication-authority control planes.

## 11. Failure and recovery

Fail closed when:
- The audit custodian cannot be authenticated.
- A snapshot signature/content digest is invalid.
- The snapshot has a gap, fork, truncation, producer-binding mismatch, or invalid high-water.
- The snapshot regresses, fails prefix extension, exceeds age policy, or fails the acknowledged-receipt barrier.
- Required checkpoint sequence/hash is absent.
- The unanchored suffix exceeds policy.
- Required signed approval, denial, or revocation evidence is missing or invalid.
- The anchor differs from independent publication evidence or is absent unexpectedly.
- The S3 floor, candidate, checkpoint envelope, or DynamoDB anchor is unavailable or inconsistent.
- Authorization, key validity, or conditional persistence fails.
- The outcome is ambiguous or reconciliation is required.
- Trusted clock health or configured policy values are unavailable.

Recovery preserves the old anchor, audit snapshots, receipts, publication evidence, snapshot pins, and failed-attempt evidence. It requires an independently reviewed procedure. No reset, silent truncation, automatic rebootstrap, sequence reuse, or fallback to local audit history is allowed.

## 12. Required adversarial and qualification tests

### Unit/contract tests

1. Valid atomic batches append and return verifiable receipts.
2. Batch failure commits no subset; single-event append works when atomic batch support is unavailable.
3. Sequence gaps, wrong previous hashes, malformed events, duplicate keys, and conflicting idempotency replays are rejected.
4. Exact idempotent replay returns the original receipt without a second append.
5. Producer identity, store ID, authority, and schema are included in canonical event hashes and signed receipts/manifests; cross-store splicing is rejected.
6. Snapshot signature, manifest digest, event count, sequence continuity, producer binding, and final hash are verified.
7. Older-but-validly-signed snapshot is rejected after a newer snapshot was accepted.
8. Non-prefix-consistent snapshot and same-sequence/different-hash snapshot are rejected.
9. Stale snapshot cannot understate the unanchored suffix.
10. Snapshot must include every acknowledged receipt/read barrier sequence.
11. Snapshot age and suffix numeric limits are enforced; missing configuration or clock uncertainty fails closed.
12. Sink restore/failover cannot reissue an acknowledged sequence with different content; a behind/conflicting restore is quarantined.
13. Concurrent appends are linearizable against acknowledged receipts/read barriers.
14. Snapshot pin advances only with a durable snapshot-acceptance record, is monotonic across failed publication attempts, and cannot be reset through ordinary APIs.
15. Checkpoint sequence/hash matches the exact event in the snapshot.
16. Authority never opens or reads the application's writable audit file.
17. Lifecycle writer guard fails if a writer bypasses the single sink choke point.
18. Reconciliation-required blocks approval-sensitive use.
19. Local mirror failure after remote commit is reconciled without duplicate append.
20. Sink outage prevents lifecycle transition from being marked audit-complete.
21. Missing/invalid approval, denial, revocation, or override evidence is rejected; evidence cannot be replayed across scope or decision types.
22. Application cannot write candidate/floor/staging objects or nominate arbitrary S3 sources.
23. Checkpoint envelope with unauthorized signer or wrong scope/version is rejected.
24. Direct application PutItem and publisher-role assumption are denied.
25. Anchor row deletion, table rollback/restore, generation regression, and re-bootstrap attempts are detected before any advancement.
26. Conflicting request ID replay across caller/store boundaries is rejected.
27. Ambiguous DynamoDB outcomes reconcile against independent publication evidence before retry.
28. Key rotation, compromise, revocation, historical verification, and break-glass drills exercise fail-closed behavior.

### Integration/qualification tests

- Verify actual sink durability, atomicity, signed receipt, and linearizable barrier behavior.
- Verify immutable retention and read-only authority permissions.
- Verify producer cannot update/delete prior events or administer retention.
- Verify authority cannot mutate audit history or custodian trust.
- Verify authority/custodian administration is separate and cross-domain changes require two-person approval.
- Verify snapshot consistency and prefix extension under concurrent appends.
- Verify sink restore/failover against independently retained sequence/receipt high-water.
- Verify candidate selection and exact S3 VersionId binding; application writes/nominations are denied or irrelevant.
- Verify anchor deletion/restore protection and independent rollback detection.
- Verify key rotation/compromise/revocation and break-glass procedures.
- Verify alert delivery to an independent destination.
- Verify audit and publication evidence remain available after application, authority, and custodian restart.

Mocks may establish logic but do not qualify real storage immutability, IAM isolation, service identity, key custody, or restore semantics. Live AWS qualification is a separate explicitly authorized phase; this contract authorizes no provisioning or deployment.

### Additional adversarial tests required by the round-2 review

29. **Create-only bootstrap:** two concurrent first-bootstrap attempts produce exactly one winner; the losing attempt cannot overwrite the anchor, pin, genesis record, or publication intent.
30. **Bootstrap evidence completeness:** missing, stale, mismatched, or incorrectly signed initial floor, candidate, checkpoint, store/account/table identity, approver roster, or genesis snapshot prevents bootstrap.
31. **Bootstrap crash recovery:** crash after each durable bootstrap step (genesis, initial pin, intent witness, conditional anchor create, completion witness) resumes idempotently or remains quarantined; it never creates a second genesis or silently retries with different content.
32. **Write-ahead publication intent:** crash before the atomic anchor+intent commit leaves an `OPEN` intent and unchanged anchor; crash after commit but before completion is reconciled as the same proposed digest; unrelated anchor content is detected as tampering; commit and intent-state transitions cannot be separated.
33. **External witness rollback:** restoring authority evidence and anchor storage together while the custodian witness remains advanced is detected; deleting or rolling back the pin/evidence store is detected by an independent witness.
34. **Decision evidence direct ingress:** an approval, denial, revocation, or roster change submitted directly by an authorized approver is accepted and verifiable without an application request; application impersonation or forwarding is rejected.
35. **Decision suppression and ordering:** historical validity is evaluated at immutable `accepted_at` against the roster/policy and decision scope then in force; a later revocation or suspension may invalidate current use without rewriting historical validity. Delayed, duplicated, reordered, or unavailable status updates fail closed when the request-bound barrier or freshness bound cannot establish current status.
36. **Approver roster genesis and change:** unsigned initial roster, unilateral roster update, unauthorized delegation, expired eligibility, and replayed roster version are rejected; dual-domain signed roster updates are accepted.
37. **Historical and current-use validity:** at acceptance, verify decision expiry against `accepted_at` and eligibility against the then-applicable signed roster/policy; at use, compare expiry to trusted current time and apply revocations/suspensions through the request-bound barrier. Clock rollback, uncertain time, stale status, or incomplete revocation state fails closed.
38. **Approval enforcement points:** each listed approval-sensitive operation is blocked when independent evidence, current anchor, current verified snapshot, suffix, or reconciliation check is absent or invalid.
39. **Candidate deterministic ordering:** shuffled listing order yields the same candidate; exact ties are resolved only by the specified canonical key; two different contents at the same highest sequence are rejected as a fork.
40. **Invalid newest candidate:** an invalid highest-ranked candidate blocks publication; the authority never silently skips it to publish an older candidate.
41. **Floor lifecycle:** unauthorized floor writes, stale floor, floor/candidate mismatch, and floor not bound to the current anchor are rejected.
42. **Checkpoint signer separation:** application, publisher, or custodian identities cannot mint/replace a checkpoint signature; only the separately authorized checkpoint domain can sign the exact store/sequence/hash/candidate/version scope.
43. **Bundle reference removal:** unexpected or caller-supplied staging/bundle references are rejected because the publication request schema does not accept them.
44. **Key-class coverage:** trust ceremony, rotation overlap, retirement, revocation, compromise quarantine, historical verification, and recovery are exercised independently for custodian, checkpoint, approver, and producer credential/key classes.
45. **Backdated signature after compromise:** evidence first observed after the earliest plausible compromise time is rejected even if its claimed signing time predates compromise; evidence already accepted into a pinned snapshot before compromise remains verifiable under the defined historical policy.
46. **Revocation propagation:** authority rejects a revoked key/approver within the configured maximum propagation interval; inability to refresh revocation state beyond that interval fails closed.
47. **Canonicalization test vectors:** independent implementations produce identical RFC 8785 bytes and domain-separated hashes; duplicate keys, non-NFC strings, unsafe integers, negative zero, floats where integers are required, and alternate encodings are rejected.
48. **Nonce-bound barrier:** replayed, expired, wrong-store, wrong-authority, wrong-request, or pre-request barriers are rejected; a valid post-request barrier binds the random nonce and required high-water.
49. **On-demand snapshot freshness:** snapshot creation after the barrier includes the barrier high-water; unavailable or lagging snapshot generation returns replication lag and never falls back to an older periodic snapshot.
50. **Clock skew:** clock drift beyond the configured bound, backward clock movement, and uncertain time prevent publication and approval-sensitive transitions.
51. **Epoch/store replacement:** sequence reset under an existing store ID is rejected; a new store ID requires fresh bootstrap and an immutable cross-reference to the retired store.
52. **Genesis/import semantics:** an imported legacy audit file cannot be mistaken for custodian-authenticated history; genesis marker and optional legacy archive digest are explicit and independently signed.
53. **Snapshot resource limits:** oversized manifests, excessive segment counts, deep chains, pathological event sizes, and request floods are rate/size limited without accepting partial verification.
54. **Two-person enforcement:** one identity, one session, one compromised admin domain, or the management/root account alone cannot satisfy the cross-domain quorum.
55. **Account-boundary tests:** application, authority, custodian, approver/checkpoint, and evidence/alerting accounts cannot assume one another's administrative roles; organization-management/root recovery paths are tested.
56. **Availability break-glass:** authority/custodian outage never enables a fail-open publication; integrity-preserving emergency operation requires independent evidence and quorum, otherwise approval-sensitive actions remain suspended.
57. **Retention and recovery:** evidence remains verifiable for the approved retention period after key rotation, service restart, account recovery, and restore; premature deletion is detected.
58. **Deployment profile gate:** a single-operator or single-account deployment cannot be reported as satisfying the high-assurance production profile.
59. **Abandon-versus-delayed-write fencing:** race the commit transaction against the conditional `OPEN`→`FENCED_ABANDON_PENDING_WITNESS` transition; exactly one may win. If fencing wins, any delayed/replayed commit request fails permanently even after restart and after a new intent is created. If commit wins, abandonment is rejected. Verify the anchor and intent state change atomically, fence-version mismatch and invalid/missing signed transaction-state proofs are rejected, an abandonment witness requires valid two-domain signatures, witness failure leaves the store fenced and blocked, and no standalone anchor write path exists.

## 13. Acceptance criteria

F-03-R2 remains open until all of the following are evidenced:

- Publication authority and audit custodian are separately administered, with enforced cross-domain two-person approval.
- Sink append, receipts, snapshots, linearizable barriers, and immutable retention are implemented and qualified.
- Monotonic snapshot pinning, prefix extension, freshness, receipt lower bounds, and sink restore/failover protections are implemented and adversarially tested.
- Numeric maximum snapshot age and maximum suffix are approved, recorded, and configured; trusted clock source/skew policy is documented.
- Producer identity/store/authority binding is part of the canonical event hash and signed evidence.
- Candidate/floor selection is authority-controlled; checkpoint signing and S3 write permissions are independently defined and qualified.
- Anchor rollback/deletion/restore is independently detected and protected; ordinary deleted-row re-bootstrap is prohibited.
- Key trust root, rotation, compromise, revocation, historical verification, and break-glass drills pass.
- Consequential approval, denial, revocation, and override event classes require exact-scope independent signed evidence.
- The residual fully compromised-application suppression risk has signed acceptance by the accountable risk owner, or the stronger independent transition service is adopted.
- Lifecycle writers are constrained through one append choke point and guard-tested.
- Approval-sensitive operations fail closed during lag, staleness, regression, fork, or reconciliation.
- Application callers cannot write the anchor or nominate arbitrary evidence sources; only the publication authority can perform the scoped conditional write.
- Existing v3 validation and conditional persistence are enforced.
- Required adversarial tests pass.
- Actual IAM, retention, restore, key custody, and service-boundary qualification passes.
- A named independent security reviewer, independent of the contract authors and implementers, accepts the implementation and qualification evidence.

Passing unit tests, documenting intended IAM permissions, or obtaining an AI document review does not close the finding.

## 14. Scope and implementation boundaries

This document authorizes architecture review and subsequent implementation planning only.

It does not authorize:
- AWS provisioning or account changes.
- IAM role, trust, or policy changes.
- Production audit migration or production anchor writes.
- Service deployment.
- PR merge or conversion from draft.
- Changes to the v3 anchor schema without separate review.

PR #58 remains draft and unmerged. F-03-R1 migration rehearsal remains a separate workstream. No code, tests, IAM, AWS resources, or production state are changed by this contract revision.

## 15. Review traceability and independent-review questions

This revision explicitly addresses the prior review:

| Finding | Contract sections | Required evidence |
|---|---|---|
| B1 — snapshot rollback, stale snapshots, suffix undercount, sink restore | §§5, 6, 11, 12, 13 | Monotonic persisted pin; prefix-extension tests; receipt barrier; freshness/suffix policy; restore/failover non-reuse |
| B2 — floor/candidate/staging authority and checkpoint signing | §§3.1, 7.1, 12, 13 | Authority-derived candidate selection; fixed allowlist; signer binding; denied app writes/nominations |
| B3 — anchor deletion, rollback, re-bootstrap | §§7.3, 10–13 | Independent publication record; deletion/restore protection; fail-closed mismatch; no ordinary re-bootstrap |
| B4 — shared administrative authority | §§3.4, 9, 12, 13 | Separate operator groups; two-person cross-domain changes; independent alerts |
| B5 — key trust, rotation, compromise, revocation | §9.2, §§10–13 | Out-of-band trust ceremony; retained historical keys; rotation/revocation/compromise drills |
| B6 — suppression and decision evidence | §§4.4, 8, 12, 13 | Single choke point; signed approval/denial/revocation evidence; signed risk-owner acceptance or independent transition service |
| B7 — producer identity binding | §§4.1, 4.3, 5.1, 5.5, 12, 13 | Producer/store/authority included in canonical hash and signed manifest/receipt |
| C1 — bootstrap procedure and recovery | §16.1, §§7.3, 11–13 | Create-only bootstrap; fresh store ID on discontinuity; witnessed recovery |
| C2 — decision evidence ingress, trust roots, and enforcement | §16.2, §§3, 9, 12, 13 | Direct custodian ingress; signed roster/decisions; explicit enforcement boundaries |
| C3 — write-ahead intent, witness, pin ordering | §16.3, §§5.2, 7.2, 12, 13 | One pending intent; separate witness chain; deterministic crash recovery |
| C4 — candidate/floor selection and signer | §16.4, §7.1, §§9–13 | Authority-only deterministic selection; independent checkpoint signer |
| C5 — key lifecycle and compromise timing | §16.5, §9.2, §§10–13 | Key-class trust/rotation/revocation; pinned acceptance before compromise |
| C6 — request-bound barrier, clock, and store identity | §16.6, §§5–6, 12–13 | Nonce barrier; current snapshot suffix; trusted clock; fresh store ID |
| C7 — canonical schema and genesis | §16.7, §§4–5, 12–13 | Versioned envelope; canonicalization vectors; untrusted legacy archive |

Additional consistency corrections:
- Atomic batches only; no partial per-event fallback (§4.2).
- Reconciliation-required is explicitly fail-closed for approval-sensitive use (§§4.4, 6).
- Numeric suffix and snapshot-age policy values and trusted clock must be approved/configured before qualification (§5.3).
- Stable transition identity and scoped idempotency are defined (§4.2, §7).
- Request IDs are scoped to caller and store; free-text reasons are bounded/sanitized (§4.2, §7).
- Alert destinations are independent (§§3.4, 10).
- Approval-sensitive runtime behavior is stated explicitly, not deferred to an unspecified existing policy (§6.3).
- Lifecycle writer inventory is enforced through a choke point and guard test (§4.4).

Independent reviewers are asked to:
1. Verify that B1–B7 and the additional consistency corrections are closed at the contract level.
2. Identify any remaining rollback, replay, race, stale-read, restore, confused-deputy, privilege-escalation, or fail-open path.
3. Assess whether the proposed controls are implementable and testable without weakening the existing architecture.
4. Identify any missing evidence or unresolved policy decisions that must block implementation.
5. Confirm that no numeric policy value, trust relationship, signer, administrator, or recovery authority is left ambiguous at implementation time.

**Review disposition requested:** approve the revised contract for implementation planning, request specific changes, or reject it with evidence and required remediation. This submission authorizes no implementation or infrastructure changes.


## 16. Round 3 consolidated normative amendments (C1–C7 and implementation-safety clarifications)

This section is normative and resolves the round-2 review items C1–C7. If earlier wording conflicts with this section, this section controls. The architecture remains a separately administered publication authority, an independent audit custodian, and an independent decision/checkpoint trust domain. These amendments do not authorize implementation or infrastructure changes.

### 16.1 C1 — First-time bootstrap and recovery boundary

Bootstrap is a distinct, create-only ceremony, not an ordinary advancement and never a repair operation.

Before bootstrap, the accountable risk owner and independent reviewer must approve a bootstrap manifest binding: a newly allocated immutable `store_id`; cloud account, region, table and namespace identity; exact anchor key; v3 schema version; configured S3 floor source; exact candidate object and VersionId; candidate digest; checkpoint ID and signer; audit-custodian authority; genesis snapshot/manifest; initial approver-roster version; policy version; and the identities of the two bootstrap approvers. The manifest and all source evidence are retained in the custodian's immutable record.

The sequence is:
1. Allocate a never-before-used `store_id` and verify that the target anchor item, publication-evidence namespace, and snapshot-pin namespace are absent. A pre-existing item or namespace aborts bootstrap; it is not overwritten or adopted.
2. Independently verify the initial floor, exact candidate VersionId, checkpoint signature and scope, account/table identity, genesis chain, and initial approver roster.
3. The custodian commits the genesis event and signed full-history snapshot. The initial snapshot pin is accepted through the same durable acceptance protocol as §5.2; it is not inferred from a caller-provided value.
4. The authority writes a signed bootstrap intent and the custodian records its digest as an external witness before any anchor write.
5. The authority performs a conditional create requiring the anchor item not to exist. The initial anchor is generation 1 and must satisfy the existing v3 validation rules.
6. The authority records completion, including the resulting canonical anchor digest, in its independently retained publication evidence; the custodian appends a completion witness.
7. Independent read-back verifies the exact anchor, pin, genesis snapshot, intent and completion records. The store remains unavailable for approval-sensitive use until this read-back and two-person sign-off succeed.

Any interruption is recovered by inspecting the immutable intent and completion records and reconciling exact digests. It must never create a second genesis, replace an existing anchor, or select new bootstrap evidence during retry. Bootstrap concurrency must have one winner. A losing attempt is rejected and alerted.

An unrecoverable loss of continuity cannot restart sequence/generation under the same `store_id`. Recovery requires a new `store_id`, a fresh bootstrap, and a custodian-signed retirement/cross-reference record binding the new store to the old store's last independently witnessed state. The old store is permanently marked retired; its evidence remains retained. A new store is not represented as cryptographic continuation of the old one.

### 16.2 C2 — Independent decision-evidence ingress and enforcement

Approvers or an independently administered approval service submit signed approval, denial, revocation, cancellation, suspension, override, and approver-roster decisions directly to the audit custodian's decision-ingress endpoint. The application may receive a copy for workflow display but is neither the required transport nor an authority for submitting, changing, delaying, or suppressing the authoritative decision. The custodian authenticates the approver/service identity and records the signed decision before returning a signed acceptance receipt.

Approver trust roots and the eligibility/delegation roster are controlled by a distinct approval-governance domain, separate from the application, publication authority, and audit custodian. The initial roster is a genesis trust statement signed by two distinct bootstrap principals: one authorized approval-governance-domain administrator and one authorized audit-custodian-domain administrator. Neither principal can unilaterally add itself or another approver. Subsequent roster/delegation/policy changes are versioned, signed decisions submitted directly to the custodian and require two-person approval across the approval-governance and custodian domains. Every decision binds the prior roster/policy version and the resulting version

The custodian assigns an immutable `accepted_at` timestamp from its trusted clock when it durably commits a decision. **Historical validity** is evaluated at that acceptance time against the signed roster/policy version then in force: the decision's issuer must have been eligible, and the decision must have been correctly scoped and authenticated when accepted. **Use validity** is evaluated separately at the time an approval-sensitive action is requested, using the authority's trusted clock and the latest verified custodian state through that request's nonce-bound barrier: expiry is compared with current trusted time, and every revocation, suspension, roster change, or policy change accepted by the custodian through the barrier is applied. A later revocation does not rewrite whether a decision was historically valid when accepted, but it may make that decision unusable now. The verifier uses a signed, versioned status index/checkpoint derived from the complete custodian chain; each index includes its covered sequence/hash and proof of continuity. The authority verifies the index against the current verified snapshot and receipt barrier and requires it to cover all accepted decisions and status changes relevant to the requested use. It need not rescan all historical decisions for every request, but it must fail closed if the index is stale, incomplete, or cannot establish historical or current-use eligibility.

The following operations are approval-sensitive: initial authorization/grant; execution or acceptance of a consequential sandbox action; publication/advancement based on an approval checkpoint; override or break-glass transition; and any transition that relies on an approval not known to be revoked, suspended, or expired. Publication authority independently enforces the approval decision before anchor publication. For actions outside the publication flow, the independent enforcement boundary is the separately controlled executor/sandbox host (or a separately administered action-gateway that is the only path to the effect); it verifies the signed, exact-scope decision receipt and current-use status immediately before the action takes effect, and rejects missing, stale, unavailable, mismatched, expired, revoked, or replayed evidence. The application-side check is defense-in-depth only and is not an enforcement boundary. If a consequential action has no independent enforcement component and the application can perform it without that component, this contract provides audit integrity/evidence only for that action; the application remains trusted for enforcement. Such an exception must be explicitly listed in the risk-owner's signed acceptance under §8 and cannot be described as independently enforced. The implementation inventory must name the enforcement component for each approval-sensitive operation.

A denial/revocation accepted by the custodian is authoritative even if the application never mirrors it. The application mirror is a projection only. The custodian's signed decision receipt and chain position are the evidence of acceptance; the contract does not claim to detect an unsubmitted decision that no independent approver or service has issued.

### 16.3 C3 — Write-ahead intent, crash consistency, and third-domain witness

There may be **at most one unresolved publication intent per store**, enforced both by the authority's transactional intent-state store and by the custodian's structured witness-chain state. The authority's intent-state record and anchor item must reside in a transactional data store that supports an atomic transaction over both records (same transaction boundary/region). A new advancement request is blocked until the existing intent is completed, reconciled, or abandoned through the disposition procedure below. The only legal states are `OPEN`, `COMMITTED`, `FENCED_ABANDON_PENDING_WITNESS`, and `ABANDONED`; transitions are conditional and versioned. `OPEN` can transition to either `COMMITTED` or `FENCED_ABANDON_PENDING_WITNESS`, never both. The terminal states cannot be reopened or reset. Every transition produces a signed transaction-state proof containing the intent ID, store ID, prior/result state, prior/result state version, fencing version, transaction ID, and anchor digest where applicable. The custodian verifies this proof against a separately pinned transaction-state signing key before witnessing an intent creation, commit, or abandon transition; it does not accept the authority's unsupported assertion of state. If recovery-time revalidation fails because evidence, policy, revocation, or authorization changed, the authority must not leave an intent pending indefinitely or silently replace it: first atomically fence the intent by conditionally changing `OPEN` to `FENCED_ABANDON_PENDING_WITNESS` and incrementing its fencing version, then append a structured, custodian-witnessed `ABANDON` event with the intent ID, reason, evidence references, and the required signed two-person approval across the publication-authority and audit-custodian administrative domains. The custodian verifies the approval signatures, scope, distinct identities/domains, eligibility, replay resistance, and signed transaction-state proof of the successful fence transition; it also verifies that the intent is still open in its witness-chain state before accepting the abandonment. Only after the witness receipt is verified may the local state become `ABANDONED` and another intent be opened. If witness append or reconciliation fails, the intent remains fenced and the store remains blocked; no write or new intent is allowed. The abandoned intent and fence are immutable; any subsequent attempt uses a new request ID and new intent.

The publication sequence in §7.2 is amended. Snapshot acceptance/pin advancement occurs after full snapshot verification and before publication decision, as §5.2 requires. It is independent of whether the anchor advancement later succeeds. The former §7.2 step 14 wording that appears to advance the pin after publication is superseded: no second or post-publication pin update is performed.

Before the anchor mutation, the authority creates a durable `OPEN` intent-state record and write-ahead publication-intent evidence, then submits a structured intent event to the audit custodian. The event binds store/account/table identity, request ID, intent ID, expected generation and previous anchor digest, proposed next generation and canonical anchor digest, exact floor/candidate/checkpoint identities and VersionId, accepted snapshot ID/high-water/hash/pin, decision-evidence references, policy version, authority build identity, intent-state version, and fencing version. The custodian assigns its witness sequence/hash, verifies the signed `OPEN`-creation proof and that no other intent is open for the store, and returns a signed witness receipt only after durable commit. The authority must not attempt the anchor transaction without that receipt. The intent-state record is in the same transactional store and transaction boundary as the anchor item; separate non-transactional state cannot provide the required fencing guarantee and is prohibited.

The anchor advancement and intent commitment MUST be one atomic transaction: the anchor update conditionally matches the exact expected previous anchor/generation and the intent record conditionally matches `OPEN`, the exact intent ID, and the expected fencing/state version; the transaction writes the proposed anchor and changes the intent state to `COMMITTED` with the resulting digest/generation. A delayed, retried, or restarted writer cannot perform a standalone anchor write and cannot commit if the intent is fenced, abandoned, committed, version-mismatched, or absent. The transaction is the linearization point for the commit-versus-abandon race. If the write response is lost, reconcile by reading both transactionally protected records; matching `COMMITTED` state and proposed anchor means applied, while a fenced/abandoned state means the write is permanently rejected. Never issue a second, different proposed payload under the same intent. After commit, append a structured completion witness binding the intent ID, actual resulting anchor digest/generation, write outcome and witness receipt.

Recovery behavior is deterministic and fenced:
- `OPEN` intent with matching intent witness and anchor still at the exact expected previous value: the same commit transaction may be retried only after revalidating all still-current evidence and policy. No separate anchor write is permitted.
- `COMMITTED` intent and anchor match the proposed digest/generation: treat the commit as applied and complete the witness idempotently.
- `FENCED_ABANDON_PENDING_WITNESS` or `ABANDONED`: every commit transaction fails its state/version condition permanently, even if a delayed request arrives later. Do not retry the anchor write.
- Anchor matches neither expected previous nor proposed value, or intent/anchor state cannot be read consistently: quarantine and raise `PUBLICATION_EVIDENCE_MISMATCH`; do not overwrite.
- Completion or abandonment witness conflicts with transactional state: raise an integrity alert and fail closed. No new intent is permitted until reconciled.

The custodian operates a **separate publication-witness chain** with its own sequence/hash namespace, distinct from the lifecycle audit-event chain and its high-water/suffix calculations. It is append-only and witnesses each bootstrap and publication intent/completion/abandonment in a third trust domain, independent of the anchor table and the authority's evidence/pin stores. Witness events are structured, not digest-only: at minimum they bind store ID, intent ID, event type, prior witness hash, event timestamp, authority identity, and event-specific fields. The custodian validates unique intent IDs, at most one open intent per store, and the legal `OPEN`→`COMMITTED` or `OPEN`→`FENCED_ABANDON_PENDING_WITNESS`→`ABANDONED` transitions; it verifies the signed cross-domain quorum and the signed transactional fence proof for abandonment before appending that witness. Commit and abandon witnesses must include their respective transaction-state proofs, so a delayed witness cannot falsely reorder a completed commit and an abandonment. The publication authority cannot unilaterally assert an abandon event. The dedicated authenticated interface does not grant permission to append lifecycle events or alter either chain. Witnesses are separately identified and must not inflate lifecycle event counts or unanchored suffixes. Restoring the anchor and authority stores together cannot roll back the witness chain. The snapshot pin and publication-evidence store receive the same deletion, restore, immutability, and independent monitoring protections as the anchor. Any loss or regression of these records relative to a witness is a security incident, not an automatic repair opportunity.

### 16.4 C4 — Deterministic candidate/floor selection and checkpoint signer

The publication request schema does not contain a staging-bundle or candidate-reference field. Remove the phrase "untrusted lookup hint" from §7.1: callers cannot nominate a bundle or influence source selection through an untrusted reference.

The authority uses a fixed, version-controlled allowlist of floor and candidate locations and performs selection itself. For a given store, it enumerates all candidate versions in the configured source that pass basic identity/scope filtering, then orders eligible candidates by: (1) highest checkpoint sequence; (2) highest custodian/independent checkpoint issue sequence; and (3) lexicographically smallest canonical candidate identity as a deterministic tie-breaker. The exact ordering tuple and policy version are recorded in the intent. If two candidates at the highest sequence bind different checkpoint hashes, candidate identities, or content digests, the set is a fork and publication is rejected. If the highest-ranked candidate is invalid, expired, improperly signed, or inconsistent, publication is blocked; the authority must not skip it and silently publish an older candidate. A lower candidate is considered only after the invalid newer candidate is explicitly quarantined through an independently recorded disposition and a new selection request is made under a new request ID.

The floor is written only by a dedicated floor-publisher identity in the evidence/checkpoint administrative domain, not by the application or ordinary publisher caller. A floor update is append-only/versioned, signed, and bound to store ID, floor sequence/hash, candidate/checkpoint identity, exact S3 VersionId, policy version and publication-intent/request scope. The floor advances only after the corresponding evidence has been independently accepted and is never lowered in place. The authority verifies the floor against the current anchor and verified audit snapshot before candidate selection; missing, stale, or conflicting floor evidence blocks publication.

The checkpoint producer/signer belongs to the separate evidence/checkpoint domain. It is not the application, publication authority, or audit custodian. Its signing authority is constrained to the exact checkpoint schema and store/scope; it cannot write the anchor, mutate the audit chain, administer approver eligibility, or change the trust roots used to verify its own signatures. Checkpoint content is derived from the independently verified custodian chain and approved decision evidence, not from application-local audit data. The authority validates the checkpoint signature, signer authorization, exact store/authority, sequence/hash, candidate identity, and exact object VersionId.

### 16.5 C5 — Complete key lifecycle and compromise-time semantics

The key-management requirements in §9.2 apply independently to every cryptographic identity class: custodian receipt/manifest/witness signing keys; checkpoint/floor signing keys; approver and roster signing keys; and producer workload credentials or signing keys. Each class has its own trust owner, inventory, authorization scope, rotation schedule, revocation channel, historical verification policy, and compromise drill. No key class inherits trust solely because another domain presented it.

The permitted asymmetric signature suite is ECDSA P-256 with SHA-256 or RSA-PSS with SHA-256 and a minimum 3072-bit modulus. Hash-chain and content digests use SHA-256 with explicit domain separation and versioned purpose labels. Cross-domain signatures must not use a shared HMAC secret. Canonical bytes are signed, not a reserialized object chosen by the verifier. Keys are generated and used in HSM/KMS-backed or equivalently certified non-exportable custody; exportable private-key files and application-held signing secrets are prohibited. Signing operations are restricted to dedicated workload identities and audited; administrators cannot silently invoke a workload signing identity.

A compromise time is represented by the earliest plausible compromise time established by incident evidence, not a signer-asserted signing timestamp. Evidence accepted into a custodian-pinned snapshot before that time remains historically verifiable subject to its original scope and policy. Evidence not already accepted into such a pinned snapshot before the earliest plausible compromise time is not trusted merely because it carries an earlier claimed signing time. It must be quarantined and independently reissued through a new decision/attestation; reissuance must not rewrite the original history.

Revocation records are delivered directly to the custodian and independently replicated to the authority. The maximum revocation-state propagation interval is a required numeric deployment parameter, capped at 60 seconds. If the authority cannot prove it has a revocation checkpoint no older than that interval, it fails closed for affected key/approver classes. Rotation overlap, key retirement, compromise quarantine, revocation, historical verification and recovery drills are required for every key class, not only custodian keys.

### 16.6 C6 — Request-bound barrier, snapshot cadence, clock, and epoch

For each publication request, after authenticating the caller and assigning the scoped request ID, the authority generates a cryptographically random 256-bit nonce and records the challenge-creation time. It sends the nonce, store ID, authority ID, request ID and challenge timestamp to the custodian. The custodian returns a signed barrier binding those fields, the custodian's accepted high-water sequence/hash, and its commit timestamp. The barrier must be generated after the challenge; it is single-use and expires no later than 5 minutes after issuance. A receipt or barrier from an earlier request is not sufficient. The barrier's high-water sequence is the minimum snapshot sequence required for this request.

The custodian's `latest` snapshot operation is on-demand for publication: after issuing the request-bound barrier, it must materialize or identify an immutable snapshot whose high-water includes that barrier. Periodic snapshots may be retained for history but cannot substitute for the request-bound snapshot. If snapshot generation cannot reach the barrier within the configured service deadline, the authority returns `AUDIT_REPLICATION_LAG` and does not use an older snapshot.

The only suffix definition is: current verified snapshot high-water sequence minus the checkpoint sequence, after signature, chain, prefix-extension, request-bound barrier, and freshness checks. The persisted pin is only a non-regression lower bound. All references to "monotonic accepted high-water" as the suffix input are replaced by "current verified snapshot high-water".

Snapshot age is computed from the custodian-signed snapshot creation time and the authority's trusted, synchronized clock. The permitted absolute clock skew is at most 5 seconds. The clock source, synchronization monitoring, maximum snapshot age, challenge lifetime, service deadline and maximum suffix are explicit deployment settings approved by the risk owner. Clock rollback, skew above 5 seconds, loss of trusted time, or an unset policy value fails closed.

A sequence epoch is not added to the v3 anchor schema under this contract. An unrecoverable restore, sequence reset, or genesis replacement requires a new immutable `store_id` and the fresh bootstrap procedure in §16.1. The new store's signed retirement/cross-reference record identifies the old store and its last independently witnessed sequence/hash/generation. The old chain is never restarted or relabeled.

### 16.7 C7 — Canonical schema change and genesis semantics

The producer/store/authority fields required by §4.1 constitute an explicit audit event-schema and hash-chain schema change. They must be versioned as a new event schema and receive a separate schema-change review before implementation. That review must approve the exact canonical envelope, domain-separation labels, compatibility behavior, migration/retention strategy and test vectors. This is not a v3 anchor-schema change; no v3 anchor fields are added here.

Canonical JSON uses RFC 8785 (JCS) over UTF-8. Duplicate object keys and invalid UTF-8 are rejected before canonicalization. Strings must be Unicode NFC; non-NFC strings are rejected rather than silently rewritten. Numeric fields used for sequences, generations, timestamps and counts are non-negative safe integers no greater than 9,007,199,254,740,991; floating-point values, NaN, infinities, negative zero and values outside the permitted field-specific range are rejected. Event hashes are computed as SHA-256 over the domain label `F03-AUDIT-EVENT-v1\0` concatenated with the canonical event bytes. Receipt, manifest, barrier, decision, intent and completion digests use distinct versioned domain labels. Independent implementations must share published positive and negative test vectors.

The custodian starts a new chain at sequence 1 with a signed genesis event. Existing application-local audit history is not silently imported as if it had been custodian-authenticated. If retained for forensic continuity, it is stored as a separately labeled legacy archive whose digest and source metadata are referenced by the genesis event; it is explicitly marked untrusted historical input and does not occupy custodian sequence numbers or satisfy the full-chain verification requirement. The first authoritative snapshot begins at sequence 1 and includes the genesis event. The local mirror adopts sink-assigned sequence numbers and hashes after reconciliation.

### 16.8 Implementation-safety requirements for resource limits, accounts, quorum, and liveness

The target high-assurance deployment uses separate cloud accounts for six trust domains: application workloads; publication authority and anchor; audit custodian; approval governance; checkpoint/evidence production; and evidence/alerting. Approval governance and checkpoint/evidence production are separate trust domains and accounts even though both participate in approval-related workflows. The organization management/root account is an implicit administrator and must be treated as a separate trust root: hardware-backed MFA, no routine workloads, tightly limited break-glass, independent logging, and two-person approval for changes affecting member-account trust, billing/ownership, or recovery. No management-account principal may alone satisfy a cross-domain approval quorum.

Two-person approval is enforced by a signed approval workflow, not a prose requirement or an IAM condition alone. Each required approver signs the exact canonical change digest with a separately held hardware-backed credential. The workflow verifies distinct human identities, distinct administrative domains, role eligibility, policy version and non-replay; both signatures are retained in the custodian chain before the change is applied. A single identity, shared session, delegated common key, or management/root account alone cannot satisfy quorum. The approval-governance, checkpoint/evidence, publication-authority, custodian, and alerting identities are separately inventoried; their account/domain mapping and permitted cross-domain flows must be explicit in the implementation identity matrix.

The high-assurance production profile requires distinct accountable operator groups, an independent risk owner, and a named independent human security reviewer. A single-operator or single-account arrangement may be used only for isolated development with synthetic data; it cannot claim F-03-R2 production qualification or close the finding. No lower-assurance profile silently waives the trust-boundary requirements.

The authority/custodian service objective is 99.9% monthly availability for the approval-sensitive verification path, measured separately from the application. Availability break-glass is not an integrity bypass: during authority/custodian outage, approval-sensitive operations are suspended or queued without being treated as authorized. Integrity-preserving recovery may resume only after independent verification and quorum; no fail-open publication or local-log fallback is permitted.

Before deployment, the risk owner must approve and record finite numeric limits for maximum batch events, maximum event bytes, maximum snapshot bytes/segments, maximum reason length, per-caller and per-store request rates, maximum chain-verification work/deadline, evidence retention period, snapshot age, suffix, and revocation propagation. Defaults are prohibited. The reason field is limited to 1,024 UTF-8 bytes; append batches are limited to 100 events. Other limits must be selected from measured capacity and risk analysis, versioned in policy, and covered by boundary tests. Evidence retention must be at least the applicable legal/contractual retention requirement and must never be shorter than the period during which any retained signature must remain verifiable. The retention value and legal basis must be recorded before qualification.

Full-chain verification remains the normative verification model. An optimization may begin from a previously pinned prefix only when it verifies a cryptographic inclusion/consistency proof from that exact pinned sequence/hash to the current snapshot high-water and verifies every new suffix event. It may not trust an arbitrary segment checkpoint or skip the proof of prefix continuity.

### 16.9 Round-2 review traceability and superseded wording

The round-1 and round-2 review artifacts are retained on the review branch and are identified by their exact file paths and commits in the header and review request. They are not represented as files in the PR branch unless separately copied there. Round 3 must identify the exact contract commit and the exact review artifact commit.

**Normative redline of earlier body text:** (a) §5.4: recovery/sequence discontinuity requires a fresh, never-before-used `store_id`; an epoch or namespace restart under the same ID is prohibited. (b) §5.5 step 10: suffix is calculated from the current verified snapshot high-water minus checkpoint sequence only after request-barrier, freshness, and prefix-extension verification; the accepted pin is a lower bound, not the suffix input. (c) §7.1: caller-supplied staging/bundle references are removed from the request schema and cannot influence selection; any reference is informational and non-authoritative. (d) §7.2: snapshot pin acceptance occurs after snapshot verification and before publication decision; it is not advanced after anchor publication. (e) §9.2: claimed signing time cannot establish validity before compromise; acceptance into a verified pinned snapshot before the earliest plausible compromise time is required for historical trust. (f) §3.3 and §9.1: publication intent/completion/bootstrap/abandon witnesses are written only to the separate witness chain via a dedicated custodian endpoint; this is not lifecycle audit-chain mutation. (g) §16.2: historical decision validity and current-use validity are separate checks; current use applies revocations/suspensions through the request-bound barrier and expiry against trusted current time. (h) §16.3: only one unresolved intent per store is enforced by the authority's transactional state and custodian witness state; commit and abandonment are mutually exclusive atomic transitions, and abandonment permanently fences delayed writes before the required cross-domain approval/witness process completes. (i) §16.8: approval-governance and checkpoint/evidence are separate trust domains/accounts; the full account/domain matrix is required. These replacement rules are normative and control over any inconsistent earlier wording.

### 16.10 Round-3 gates, separated by lifecycle stage

**Gate A — Architecture/design planning:** may proceed when the contract's P1–P6 corrections are incorporated, the audit event-schema review is accepted, trust-domain/account topology and identity matrix are specified, numeric limits and trusted-clock/revocation policies are selected (not yet operationally qualified), and an independent reviewer accepts the design. This gate does not require demonstrations or implementation evidence.

**Gate B — Implementation start:** requires P1 and P2 enforcement semantics, P3 trust-boundary/domain consistency, P4 pending-intent lifecycle, P5 gate sequencing, and P6 superseded-text/traceability corrections to be closed in the contract; the separate schema review and implementation plan must be accepted. Two-person workflow demonstrations, direct-ingress qualification, and recovery tests are implementation/qualification evidence and are not prerequisites to beginning implementation.

**Gate C — Production qualification:** requires operational evidence for the high-assurance account/operator topology; approved and configured numeric limits and trusted clock/revocation bounds; demonstrated two-person workflow; qualified direct decision ingress and roster bootstrap; tested write-ahead intent/witness recovery and all required adversarial tests; and independent human security review of implementation and qualification evidence. Production deployment remains separately authorized. The round-3 AI review is advisory and does not satisfy the human-review gate.



### 16.11 Round-3 P1–P6 correction disposition

| Finding | Contract correction | Status in this revision |
|---|---|---|
| P1 — historical validity vs current-use revocation/expiry | §16.2 distinguishes acceptance-time historical validity from request-time current-use checks; use-time applies revocations/suspensions through the nonce-bound barrier and trusted-current-time expiry. Adversarial tests 35 and 37 cover the distinction. | Addressed |
| P2 — independent enforcement boundary | §16.2 names the separately controlled executor/sandbox host or action gateway as the enforcement point; actions without one are explicitly application-trusted and require risk-owner acceptance. | Addressed |
| P3 — trust-boundary consistency | §3.3, §9.1, §16.2, §16.3, and §16.8 distinguish lifecycle events from a separate publication-witness chain; roster genesis signers and trust domains/accounts are corrected and enumerated. | Addressed |
| P4 — pending intent lifecycle | §16.3 enforces one open intent, atomic commit-versus-fence transitions, permanent fencing of abandoned writes, and structured custodian witnessing with verified cross-domain quorum. | Addressed at contract level; implementation/tests remain required |
| P5 — unreachable gate sequence | §16.10 separates design planning, implementation-start, and production-qualification gates; implementation evidence is no longer a prerequisite to planning/implementation. | Addressed |
| P6 — superseded body text and traceability | Earlier conflicting clauses are corrected directly and §16.9 supplies a normative redline; §15 maps C1–C7. | Addressed |

