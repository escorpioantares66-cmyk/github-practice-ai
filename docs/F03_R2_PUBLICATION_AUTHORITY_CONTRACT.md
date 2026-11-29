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

The application team must not administer this boundary. The publication authority has read-only access to retained history and snapshot metadata; it has no permission to rewrite/delete events, alter retention, administer signing keys, or change the custodian's recovery controls.

### 3.4 Administrative separation

The publication authority and audit custodian must not share a single administrator capable of independently changing both trust domains.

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
- If continuity cannot be established, require an independently reviewed recovery/rebaseline procedure and explicit risk-owner authorization. A new epoch/namespace must be explicit and must not be represented as continuation of the old chain.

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
10. Compute the unanchored suffix from the monotonic accepted high-water and enforce the approved numeric suffix policy.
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
- If a prepared bundle is retained for operational reasons, it must be written only by an explicitly authorized publisher identity into a fixed allowlisted prefix. The authority validates the writer identity, schema, store, candidate identity, exact object version, and binding to the authoritative floor. The reference is an untrusted lookup hint, never an authority to choose a source.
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
9. Obtains and verifies a fresh signed audit snapshot, receipt/barrier, and monotonic pin as in §5.
10. Verifies floor and candidate checkpoints against that snapshot, including sequence/hash and suffix policy.
11. Reuses v3 validation rules for generation +1, nondecreasing sequence/timestamps, same-sequence identity consistency, candidate identity, legacy-entry counts, and exact envelope binding.
12. Constructs the next anchor from verified current state and validated evidence.
13. Performs a conditional DynamoDB write requiring both expected generation and exact previously read anchor payload.
14. Durably records the publication decision and evidence references in independent retention and advances the snapshot pin without losing recoverability.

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
- No audit-history mutation, custodian administration, IAM/account/table administration, or signing-key administration.

**Audit producer identity**
- Append only to its authorized store and event classes.
- No update/delete, retention, restore, or snapshot-signing administration.

**Audit custodian identity**
- Controls append sequencing, immutable retention, snapshot manifests, and signing operations.
- Must not be assumable by the application or publication authority.

**Publication administrator and custodian administrator**
- Separate privileged identities and operator groups.
- Cross-domain trust, key, retention, and recovery changes require two-person approval as in §3.4.

Actual identity policies, resource policies, trust policies, SCPs where applicable, and CloudTrail evidence must be reviewed. Policy examples and mocked policy tests are not qualification evidence.

### 9.2 Signing-key trust root and lifecycle

The publication authority must not trust keys merely because the custodian presents them.

- The initial custodian verification-key fingerprint and allowed key identity are provisioned through an out-of-band trust ceremony approved by both administrative domains.
- The trust root and key-authorization records are stored in independently protected configuration; the application and ordinary publication request path cannot modify them.
- Every receipt and manifest identifies the signing key and algorithm. Only explicitly authorized algorithms and key IDs are accepted.
- Rotation is overlap-based: the new key is independently authorized and distributed before use; old public verification keys remain available for the full retention and audit period of evidence they signed.
- Rotation events are signed/audited and require two-person approval across the authority and custodian domains.
- Revocation records include key ID, effective time, reason, authority, and scope. The verifier distinguishes compromise before/after signing time and fails closed when validity cannot be established.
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
32. **Write-ahead publication intent:** crash before anchor CAS leaves a pending intent and unchanged anchor; crash after CAS but before completion is reconciled as the same proposed digest; unrelated anchor content is detected as tampering.
33. **External witness rollback:** restoring authority evidence and anchor storage together while the custodian witness remains advanced is detected; deleting or rolling back the pin/evidence store is detected by an independent witness.
34. **Decision evidence direct ingress:** an approval, denial, revocation, or roster change submitted directly by an authorized approver is accepted and verifiable without an application request; application impersonation or forwarding is rejected.
35. **Decision suppression and ordering:** a revocation accepted before a decision's custodian acceptance time invalidates it; a later revocation follows the defined effective-time policy; delayed, duplicated, reordered, and unavailable revocation feeds fail closed within the configured propagation bound.
36. **Approver roster genesis and change:** unsigned initial roster, unilateral roster update, unauthorized delegation, expired eligibility, and replayed roster version are rejected; dual-domain signed roster updates are accepted.
37. **As-of validity:** expiry and revocation are evaluated against the custodian's immutable acceptance timestamp; authority wall-clock changes cannot resurrect expired/revoked evidence.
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


| C1 — bootstrap/genesis | §§5.2, 7.3, 16.1, 17.5 | Create-only bootstrap; initial-pin exception; immutable store registry |
| C2 — decision ingress and enforcement | §§8, 16.2, 17.1–17.2 | Direct signed decision ingress; historical/current validity; independent action enforcement |
| C3 — write-ahead witness | §§7.2, 16.3, 17.3–17.4 | Separate witness chain; intent-before-CAS; completion/abandon recovery |
| C4 — candidate/floor selection | §§7.1, 16.4, 17.5 | Issue sequence, duplicate-version tie, fork, quarantine quorum, floor state |
| C5 — key lifecycle | §§9.2, 16.5, 17.5 | All key classes; witnessed compromise time; current-use revocation |
| C6 — barrier/clock/store | §§5.3, 16.6, 17.1, 17.5 | Nonce barrier; refresh on retry; Unix seconds; new store ID |
| C7 — schema/genesis | §§4.1, 16.7, 17.5 | Versioned canonical schema, genesis and legacy archive separation |
| P1 — historical/current validity | §§16.2, 17.1, 17.8 | accepted_at roster check separated from barrier-time revocation/expiry |
| P2 — independent enforcement | §§8, 16.2, 16.8, 17.2, 17.8 | Named enforcer per operation or explicit risk-owner acceptance of application trust |
| P3 — trust-boundary consistency | §§3.4, 9.1, 16.2–16.8, 17.3 | Six operational domains; separate lifecycle/witness chains; QES and identity matrix |
| P4 — pending-intent lifecycle | §§7.2, 16.3, 17.4, 17.8 | One open intent; witnessed abandon; fresh barrier after retry |
| P5 — gate order | §§13, 16.10, 17.6 | Planning, implementation-start and production-qualification gates |
| P6 — superseded wording | §§5.3–5.5, 7.1–7.2, 9.2, 16.9, 17.7 | Explicit redline of every identified contradiction |
| M1–M7 / L1–L6 | §§5, 7, 9, 12–13, 16, 17.5 | QES, barrier, candidates/floor, status index, compromise authority, cutover, registry, bootstrap, availability, timestamps, linear-chain proof, S3 bounds |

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

Approver trust roots and the eligibility/delegation roster are controlled by a distinct approval-governance domain, separate from the application, publication authority, and audit custodian. The initial roster is a genesis trust statement signed by two distinct bootstrap principals: one authorized authority-domain administrator and one authorized custodian-domain administrator. Neither principal can unilaterally add itself or another approver. Subsequent roster/delegation/policy changes are versioned, signed decisions submitted directly to the custodian and require two-person approval across the governance and custodian domains. Every decision binds the prior roster/policy version and the resulting version.

The custodian assigns an immutable `accepted_at` timestamp from its trusted clock when it durably commits a decision. Expiry and revocation are evaluated as of this recorded acceptance time and against the signed roster/policy version applicable at that time. The verifier uses a signed, versioned status index/checkpoint derived from the complete custodian chain; each index includes its covered sequence/hash and proof of continuity. The authority must verify that index against the current verified snapshot and receipt barrier. It need not rescan all historical decisions for every request, but it must fail closed if the index is stale, incomplete, or cannot prove the relevant approver's eligibility and revocation state.

The following operations are approval-sensitive and must be enforced by the publication authority before anchor publication and by the application/service boundary before the corresponding business transition is committed: initial authorization/grant; execution or acceptance of a consequential sandbox action; publication/advancement based on an approval checkpoint; override or break-glass transition; and any transition that relies on an approval not known to be revoked, suspended, or expired. The application-side check is not a substitute for the authority's independent check. Where an action is executed outside the publication flow, its independently signed decision receipt must be verified at that action's independent enforcement boundary. Missing, stale, unavailable, or mismatched decision evidence blocks the action.

A denial/revocation accepted by the custodian is authoritative even if the application never mirrors it. The application mirror is a projection only. The custodian's signed decision receipt and chain position are the evidence of acceptance; the contract does not claim to detect an unsubmitted decision that no independent approver or service has issued.

### 16.3 C3 — Write-ahead intent, crash consistency, and third-domain witness

The publication sequence in §7.2 is amended. Snapshot acceptance/pin advancement occurs after full snapshot verification and before publication decision, as §5.2 requires. It is independent of whether the anchor advancement later succeeds. The former §7.2 step 14 wording that appears to advance the pin after publication is superseded: no second or post-publication pin update is performed.

Before the conditional anchor write, the authority must durably create a write-ahead publication-intent record in its protected evidence store and submit the intent digest to the audit custodian for append-only witnessing. The intent binds store/account/table identity, request ID, expected generation and previous anchor digest, proposed next generation and canonical anchor digest, exact floor/candidate/checkpoint identities and VersionId, accepted snapshot ID/high-water/hash/pin, decision-evidence references, policy version, and authority build identity. The custodian returns a signed witness receipt only after durable commit. The authority must not attempt the anchor write without that receipt.

Then the authority performs the conditional anchor write. After success, it records a completion record binding the intent ID, actual resulting anchor digest/generation, write outcome and witness receipt; the custodian appends a completion witness. If the write response is lost, the authority reads the anchor and reconciles it against the exact intent digest before deciding whether the write succeeded. It must never issue a second, different proposed payload under the same intent.

Recovery behavior is deterministic:
- Intent witnessed, anchor still equals the expected previous value: the write did not take effect; retry the same conditional write only after revalidating all still-current evidence and policy.
- Intent witnessed, anchor equals the proposed digest/generation: treat the write as applied and complete the record idempotently.
- Anchor matches neither expected previous nor proposed value: quarantine and raise `PUBLICATION_EVIDENCE_MISMATCH`; do not overwrite.
- Completion witness exists but anchor is behind or differs: raise rollback/tamper alert and fail closed.

The custodian's append-only witness chain is a third-domain witness for each bootstrap and publication intent/completion, independent of both the anchor table and the authority's evidence/pin stores. Restoring the anchor and authority stores together cannot roll back the custodian witness. The snapshot pin and publication-evidence store receive the same deletion, restore, immutability, and independent monitoring protections as the anchor. Any loss or regression of these records relative to the custodian witness is a security incident, not an automatic repair opportunity.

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

The target high-assurance deployment uses separate cloud accounts for: application workloads; publication authority and anchor; audit custodian; approval/checkpoint governance; and evidence/alerting. The organization management/root account is an implicit administrator and must be treated as a separate trust root: hardware-backed MFA, no routine workloads, tightly limited break-glass, independent logging, and two-person approval for changes affecting member-account trust, billing/ownership, or recovery. No management-account principal may alone satisfy a cross-domain approval quorum.

Two-person approval is enforced by a signed approval workflow, not a prose requirement or an IAM condition alone. Each required approver signs the exact canonical change digest with a separately held hardware-backed credential. The workflow verifies distinct human identities, distinct administrative domains, role eligibility, policy version and non-replay; both signatures are retained in the custodian chain before the change is applied. A single identity, shared session, delegated common key, or management/root account alone cannot satisfy quorum.

The high-assurance production profile requires distinct accountable operator groups, an independent risk owner, and a named independent human security reviewer. A single-operator or single-account arrangement may be used only for isolated development with synthetic data; it cannot claim F-03-R2 production qualification or close the finding. No lower-assurance profile silently waives the trust-boundary requirements.

The authority/custodian service objective is 99.9% monthly availability for the approval-sensitive verification path, measured separately from the application. Availability break-glass is not an integrity bypass: during authority/custodian outage, approval-sensitive operations are suspended or queued without being treated as authorized. Integrity-preserving recovery may resume only after independent verification and quorum; no fail-open publication or local-log fallback is permitted.

Before deployment, the risk owner must approve and record finite numeric limits for maximum batch events, maximum event bytes, maximum snapshot bytes/segments, maximum reason length, per-caller and per-store request rates, maximum chain-verification work/deadline, evidence retention period, snapshot age, suffix, and revocation propagation. Defaults are prohibited. The reason field is limited to 1,024 UTF-8 bytes; append batches are limited to 100 events. Other limits must be selected from measured capacity and risk analysis, versioned in policy, and covered by boundary tests. Evidence retention must be at least the applicable legal/contractual retention requirement and must never be shorter than the period during which any retained signature must remain verifiable. The retention value and legal basis must be recorded before qualification.

Full-chain verification remains the normative verification model. An optimization may begin from a previously pinned prefix only when it verifies a cryptographic inclusion/consistency proof from that exact pinned sequence/hash to the current snapshot high-water and verifies every new suffix event. It may not trust an arbitrary segment checkpoint or skip the proof of prefix continuity.

### 16.9 Round-2 review traceability and superseded wording

The round-1 and round-2 review artifacts are retained on the review branch and are identified by their exact file paths and commits in the header and review request. They are not represented as files in the PR branch unless separately copied there. Round 3 must identify the exact contract commit and the exact review artifact commit.

The following earlier statements are superseded by this section: (a) pin advancement after publication in §7.2; (b) any non-request-bound receipt/barrier as sufficient freshness evidence in §5.3; (c) any implication that periodic snapshots can satisfy the per-request barrier; (d) any "new epoch/namespace" under the same store ID in §5.4; (e) any suggestion that the caller supplies a bundle/staging reference in §7.1; (f) any reliance on signer-claimed signing time to determine pre-compromise validity in §9.2; and (g) any implicit use of local audit history as the genesis of the custodian chain.

### 16.10 Round-3 acceptance gates

The three sequential gates in §17.6 control and replace any conflicting timing implication in §13. Planning approval requires accepted schema review, approved topology/identity matrix and enforcement map, and risk-owner-approved numeric policy; it does not require implementation demonstrations. Implementation start requires P1–P6 closure. Production qualification requires demonstrated workflows, adversarial tests, recovery/key drills, actual account/IAM boundaries, and acceptance of implementation evidence by a named independent human security reviewer. The round-3 AI review is advisory and does not satisfy the human-review gate.



## 17. Round-3 consolidated normative corrections (P1–P6)

This section is normative and resolves the round-3 conditions. Where any earlier body sentence or §16 wording differs, the specific rules below control. The identified obsolete sentences are redlined in §17.7; implementers must not follow them.

### 17.1 P1 — Historical validity and current-use validity

Two independent evaluations are mandatory:

1. **Historical acceptance validity:** determine whether a decision was valid when the custodian durably accepted it. Verify signature, exact scope, approver eligibility, delegation, roster and policy version as of immutable custodian-assigned `accepted_at`. This establishes historical validity only.
2. **Current-use validity:** immediately before every approval-sensitive action or publication, evaluate all revocations, suspensions, withdrawals, roster/delegation and policy changes accepted by the custodian through the current request-bound barrier, and compare expiry against trusted current time. A revocation accepted after `accepted_at` but before the barrier blocks use. Historical validity never makes expired or revoked evidence usable.

Historical validity applies to audit interpretation. Current-use validity applies to grants, consequential actions, publication, override, break-glass and recovery. The publication authority checks before anchor publication; the independent action enforcer checks immediately before the business effect. Both bind decision ID, exact scope, request/transition ID, policy version and barrier. Tests 35 and 37 are replaced accordingly: test historical validity separately from later revocation, expiry and current-use authorization. Clock rollback cannot resurrect evidence.

The custodian signs a versioned status index bound to exact lifecycle sequence/hash and policy version. Derivation is deterministic. The authority independently recomputes it or performs reproducible, risk-owner-approved spot checks. A stale, incomplete, unsigned, non-reproducible or inconsistent index fails closed; the index is an acceleration structure, not a new trust root.

### 17.2 P2 — Independent enforcement boundary and explicit residual

The implementation plan must name an independent enforcement component for each approval-sensitive operation. Publication/anchor advancement is enforced by the publication authority. Consequential sandbox or external actions require a separately administered executor/sandbox host that verifies current-use decision validity immediately before the effect and cannot be bypassed by the application process. The application-side check is defense in depth, not an enforcement boundary.

Where no independent enforcer exists, F-03-R2 protects audit integrity only for that operation; the application remains trusted to enforce approval. This residual must be explicitly accepted in a signed risk-owner record identifying the operation, threat, consequence, compensating controls, owner and review/expiry date before implementation planning. Otherwise move the operation behind an independent enforcer before production qualification. Missing evidence, enforcer outage, or failed verification blocks the action.

### 17.3 P3 — Trust-domain and witness-chain consistency

The high-assurance topology has six distinct operational domains/accounts: (1) application workloads; (2) publication authority plus anchor, pin and publication-evidence stores; (3) audit custodian; (4) approval governance; (5) checkpoint/floor evidence; and (6) independent evidence/alerting. The organization management/root plane is a seventh implicit trust root, has no routine workloads and cannot alone satisfy quorum. Approval governance, checkpoint evidence and alerting remain separate domains with distinct operator groups and role trust.

The publication authority's pin and publication-evidence stores reside in its own account. The custodian maintains two separate append-only chains: the lifecycle audit chain and the publication-witness chain. The witness chain has its own sequence, hash, retention, signing key and recovery high-water. Intent, completion, abandon, bootstrap and recovery witnesses do not increment lifecycle sequence, satisfy lifecycle receipt barriers, or inflate the unanchored lifecycle suffix. The authority submits narrowly scoped witness digests but has no permission to write either chain; the custodian validates, appends and signs.

| Identity | Domain | Credential | Allowed authority | Prohibited authority |
|---|---|---|---|---|
| Application workload | Application | Producer credential | Authorized lifecycle append and publication request | Anchor/floor write, approval decision, trust administration |
| Publication authority | Authority | Authority workload identity | Evidence verification, scoped conditional anchor write, own pin/evidence stores, witness request | Lifecycle/witness chain mutation, approver/custodian administration |
| Audit custodian | Custodian | Receipt/manifest/barrier/witness keys | Sequence lifecycle events, sign receipts/snapshots, append witness chain | Anchor write, approval governance |
| Approver / approval service | Approval governance | Hardware-backed decision/roster key | Exact-scope decision and roster signatures | Anchor write, audit mutation, self-authorization |
| Checkpoint signer / floor publisher | Checkpoint/evidence | Checkpoint/floor key | Scoped checkpoint/floor signatures | Anchor write, audit mutation, roster changes |
| Quorum Enforcement Service (QES) | Approval governance | Non-exportable change-executor credential | Verify quorum and apply exact approved change digest | Approver signing, unilateral roster/policy change |
| Evidence collector | Evidence/alerting | Ingestion identity | Receive immutable evidence and alerts | Mutate source systems or authorize publication |

The QES is the only component permitted to apply cross-domain IAM, role-trust, retention or recovery changes subject to the two-person rule. It verifies two distinct eligible human signatures over the exact canonical change digest, policy/roster version, target, expiry and nonce, then applies only that digest using credentials neither approver holds. It emits a signed result to the custodian witness chain and independent alerting. If compromised or unavailable, governed changes stop; no approver or administrator may apply them directly.

### 17.4 P4 — Single open intent and witnessed abandon

At most one unresolved intent may exist per store. Every authority instance must reconcile it before creating another. If recovery finds the expected prior anchor, retry only the identical payload after obtaining a fresh barrier/snapshot and revalidating current revocation, roster, candidate, floor and policy. If revalidation fails, create a signed abandon/supersede disposition binding intent ID, reason, prior/proposed digests and current evidence position. It requires the same two-domain approval as other recovery actions and a custodian witness; it never deletes or rewrites the original intent. A replacement uses a new request ID and is permitted only after the abandon witness. A second authority or restarted authority follows the same rule.

### 17.5 M1–M7 and L1–L6 — Implementation-safety definitions

- **Quorum enforcement (M1):** QES resides in approval governance and applies only the exact jointly signed change. If QES is compromised, quarantine its identity and halt governed changes pending independent recovery. If unavailable, queue changes; no direct approver execution.
- **Barrier lifetime (M2):** the barrier is single-use, nonce-bound, and expires no later than five minutes after issuance. The maximum barrier-to-CAS interval is the lesser of remaining barrier lifetime and the risk-owner-approved deployment limit. Every retry or revalidation obtains a fresh barrier and on-demand snapshot.
- **Candidate ordering (M3):** custodian assigns a signed monotonic checkpoint-issue sequence per store, distinct from lifecycle and witness sequences. At the highest checkpoint sequence, multiple S3 versions with identical canonical content digest and checkpoint identity are duplicate representations; select the earliest immutable VersionId under a documented byte-order rule and record all duplicates. Different content, identity or checkpoint hash at that sequence is a fork. The lexicographic tie-break applies only to identical-content duplicates. Only objects outside the configured account/store/prefix namespace may be excluded before candidacy; every invalid in-scope candidate blocks publication until witnessed quarantine.
- **Quarantine/floor (M4):** quarantine requires a signed disposition approved by the risk owner and two people from distinct governance/evidence domains, binding exact VersionId, digest, reason, evidence and expiry. Floor progression is PROPOSED → EVIDENCE_ACCEPTED → PUBLISHED → ANCHOR_CONFIRMED. Only the floor publisher advances it. Between anchor CAS and floor confirmation, only the exact witnessed intent permits the known in-flight mismatch; no later publication starts until confirmation or witnessed recovery.
- **Status index (M5):** custodian signs a deterministically derived index bound to exact chain sequence/hash and policy version; authority recomputes or reproducibly spot-checks it.
- **Compromise time (M6):** earliest plausible compromise time is determined by the independent incident commander and accountable risk owner, recorded with evidence and custodian witness. Evidence accepted after the authority's last pinned snapshot but before that compromise time is not grandfathered; quarantine and independently reissue it.
- **Existing approvals (M7):** pre-custodian approvals have no independent receipt and are invalid for new approval-sensitive use after cutover. Require fresh direct-ingress approval. A genesis attestation may describe legacy history but cannot convert old approvals into current authorization. The v3 legacy-entry count remains computed only from the v3-defined legacy source; an untrusted archive count/digest is metadata and cannot replace verified custodian event counts.
- **Store registry (L1):** custodian maintains an append-only active/retired store-ID registry and prevents reuse. Retirement invalidates outstanding approvals for new use; they must be reissued against a new store.
- **Bootstrap pin (L2):** first bootstrap may create the initial pin only after signed genesis and all initial evidence verify, within the same witnessed create-only bootstrap and before anchor creation. A missing pin on an existing store fails closed.
- **Revocation availability (L3):** five-minute barrier, five-second clock skew, sixty-second revocation propagation, 100-event batch and 1,024-byte reason are upper bounds; the risk owner may tighten them. Revocation-feed freshness is approved separately from the 99.9% availability objective. If revocation state exceeds its freshness bound, affected actions suspend even if availability SLO is met.
- **Timestamp representation (L4):** persisted event timestamps are non-negative integer seconds since the Unix epoch. Sub-second inputs use a specified floor-to-second conversion; legacy ISO/floating-point values require a versioned conversion rule and test vectors.
- **Linear chain proof (L5):** incremental verification checks every event after the exact pinned sequence/hash through the current high-water. No Merkle proof is implied. For a checkpoint below the pin, retain its accepted sequence hash or verify the chain path from genesis.
- **S3 enumeration (L6):** candidate listing is bounded by risk-owner-approved maximum pages, versions, bytes and elapsed time. Delete markers are never valid candidates; an unexpected marker at an authoritative key blocks selection. In-scope malformed or invalid candidates cannot be silently skipped.

### 17.6 P5 — Achievable sequential acceptance gates

The gates are sequential and distinct:

1. **Planning approval:** accept the separate audit event-schema review; approve the six-domain topology, identity matrix and per-operation enforcement map; approve numeric limits, trusted clock, revocation freshness and availability consequences. No implementation evidence is required.
2. **Implementation start:** close P1–P6 in the contract; approve the historical/current validity split, independent enforcement or explicit application-trust residual, separate witness chain, one-open-intent recovery and conflict-free normative text. This authorizes implementation work only; it does not authorize AWS provisioning, IAM changes, deployment or production migration.
3. **Production qualification:** demonstrate implementation and adversarial tests, direct decision ingress, QES, independent action enforcement, write-ahead recovery, store registry, candidate/floor state machines, key lifecycle, restore drills, actual account/IAM boundaries, retention and revocation freshness. A named independent human security reviewer must accept implementation evidence, and the risk owner must sign residual-risk decisions. AI review is advisory and cannot satisfy human review.

### 17.7 P6 — Explicit redline of superseded body text

The following earlier body statements are deleted and replaced; they must not be implemented:

- §7.2 step 14's post-publication pin advancement is replaced by §5.2 snapshot-pin acceptance before the publication decision and write-ahead intent/witness before anchor CAS.
- Any non-request-bound receipt/barrier in §5.3 is replaced by the single-use nonce-bound barrier in §16.6 and current-use checks in §17.1.
- Any implication that periodic snapshots satisfy a per-request barrier is deleted; the request requires an on-demand snapshot after its barrier.
- Any new epoch/namespace under the same store ID in §5.4 is deleted; unrecoverable continuity loss requires retirement and a never-before-used store ID.
- The §7.1 untrusted staging/bundle lookup hint is deleted; caller-supplied bundle or candidate references are rejected.
- §9.2 signer-claimed signing-time validity is replaced by historical acceptance validity and current-use validity in §§17.1 and 17.5.
- Any implication that the authority writes lifecycle audit history is deleted; authority witnesses are submitted to a separate custodian witness chain and the custodian remains its sole writer.
- Any suffix calculation using the persisted pin or monotonic accepted high-water is deleted; suffix uses the current verified snapshot high-water minus checkpoint sequence.
- Any reliance on local application audit history as custodian genesis is deleted; the custodian starts with its own signed genesis event and any legacy archive remains untrusted.

### 17.8 Required additional adversarial tests

59. Historical/current validity: a decision valid at accepted_at but revoked before the current barrier is unusable; historical record remains valid; expiry cannot be reversed by clock rollback.
60. Independent enforcement: compromised application cannot execute a consequential action without executor/sandbox-host verification; operations without an enforcer require signed application-trust risk acceptance.
61. Witness isolation: witness events do not change lifecycle sequence, receipt barrier or suffix; authority cannot mutate either custodian chain.
62. Single open intent: concurrent/restarted authorities cannot create a second intent; pending intent is reconciled first.
63. Witnessed abandon: failed revalidation requires two-domain-approved custodian-witnessed abandon before replacement; original intent remains immutable.
64. Barrier retry: expired barrier blocks CAS; every retry/revalidation obtains a fresh nonce, barrier and on-demand snapshot.
65. Candidate semantics: identical-content versions resolve deterministically; same-sequence different content forks; invalid newest blocks; only out-of-scope objects may be excluded.
66. Quarantine/floor: unilateral quarantine is rejected; floor state transitions are enforced; only exact witnessed in-flight intent permits temporary floor/anchor divergence.
67. Status index: signed-but-false, stale, unsigned or non-reproducible index is rejected by authority recomputation.
68. Compromise-time decision: compromise time requires incident commander/risk-owner decision and witness; post-pin evidence requires reissue.
69. Legacy cutover: pre-custodian approval cannot authorize post-cutover action without fresh direct-ingress evidence; archive metadata cannot alter v3 legacy count.
70. Store registry: reused IDs are rejected; retirement invalidates outstanding approvals; new store requires signed cross-reference.
71. Bootstrap pin: initial pin only with verified genesis/create-only bootstrap; missing pin on existing store fails closed.
72. Revocation availability: stale revocation feed suspends affected actions even when monthly availability target is met; tighter limits are enforced.
73. Timestamp conversion: Unix-second representation and legacy conversion match vectors; ambiguous, fractional or overflow values reject.
74. Linear-chain verification: every post-pin event is checked; below-pin checkpoint uses retained sequence hash or genesis path, never an implied Merkle proof.
75. S3 bounds: excess pages/versions/bytes/time fail closed; delete markers and invalid in-scope candidates are not ignored.
76. QES isolation: approvers do not hold change credentials; QES applies only jointly signed digest; compromise/unavailability halts changes.

