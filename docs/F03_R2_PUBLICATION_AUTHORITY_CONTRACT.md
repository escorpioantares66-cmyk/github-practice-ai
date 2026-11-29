# F-03-R2: Independent Monotonic Anchor Publication Authority

**Status:** Revised engineering contract submitted for independent review  
**PR:** #58 (must remain draft and unmerged)  
**Design baseline:** `faca4dbc876b4b49902e77f9f61b72847a008723`  
**Prior contract:** `7cfcc72d296329c2990d7cb27f68e93444f774d7`  
**Review addressed:** `docs/F03_R2_INDEPENDENT_DESIGN_REVIEW.md`, commit `6f82efd1735072894770d26152fe54501c04167e`  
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
