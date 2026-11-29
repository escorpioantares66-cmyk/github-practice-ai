# F-03-R2: Independent Monotonic Anchor Publication Authority

**Status:** Finalized design contract submitted for independent review  
**PR:** #58 (remains draft and unmerged)  
**Design baseline inspected:** `faca4dbc876b4b49902e77f9f61b72847a008723`  
**Decision:** Replace caller-held publisher credentials with a separately administered publication authority.  
**Audit evidence decision:** The authority verifies against a separately administered, read-only audit-history copy. The application's writable audit file is not an authority verification source.

## 1. Purpose and security objective

The existing DynamoDB SDK validates proposed anchor advancement and uses conditional writes. A principal with `dynamodb:PutItem` can nevertheless issue a direct unconditional write and bypass those SDK checks.

This contract establishes a narrow publication authority that independently verifies the evidence and enforces monotonic advancement. Application callers may request advancement but cannot construct or persist the trusted anchor.

The authority's audit-history source must be independently administered and read-only to the authority. A local application log, caller-uploaded log, or asynchronously copied file without a completeness protocol is insufficient.

## 2. Existing implementation facts

At the inspected baseline:

- `sandbox_approval.py` appends JSONL audit events under a file lock and fsyncs each append. Each event has a sequence, previous hash, event fields, and SHA-256 hash.
- `audit_checkpoint_integrity.py` verifies checkpoints against the local audit file. Its current verifier does not accept an independently supplied audit snapshot.
- `audit_checkpoint_store.py` verifies the S3 floor, reads the exact candidate S3 VersionId, and compares the floor with a strongly consistent DynamoDB anchor.
- `external_monotonic_anchor.py` enforces v3 generation, sequence, timestamp, identity, candidate-pin, and checkpoint-envelope rules.
- `dynamodb_monotonic_anchor.py` performs the DynamoDB persistence operations. Its SDK-level condition is not a security boundary against a direct caller holding PutItem.

The publication authority must reuse the v3 validation rules but must not call a verifier that silently reads the authority's local copy of the application's writable log.

## 3. Decision and trust boundaries

Implement a dedicated publication service in a separately administered security boundary.

### 3.1 Application caller

May:
- Submit a narrowly scoped advancement request.
- Read its request status and resulting publication evidence, subject to authorization.

Must not:
- Hold `dynamodb:PutItem` or equivalent anchor-write permission.
- Assume the publication service execution role or publisher role.
- Select arbitrary S3 buckets, object keys, or candidate versions.
- Supply authoritative audit history or an arbitrary anchor payload.
- Modify the independently retained audit copy, its retention policy, or its replication controls.

### 3.2 Publication authority

May:
- Authenticate and authorize callers.
- Read the current anchor using a strongly consistent read.
- Read the configured S3 floor and exact candidate version.
- Read the independently administered audit-history copy.
- Verify audit completeness, integrity, and required authenticity evidence.
- Apply the existing v3 validation rules.
- Perform the narrowly scoped conditional anchor write.
- Emit publication evidence to independent retention.

Must not:
- Accept arbitrary DynamoDB writes.
- Treat caller-provided generations or anchor JSON as authoritative.
- Treat the local application audit file as independent evidence.
- Bootstrap over an existing anchor.
- Automatically reset, repair, or rebaseline after an integrity failure.

### 3.3 Audit custodian

A separately administered audit-ingestion and retention boundary controls:
- Append acceptance and sequence allocation.
- Immutable audit-history retention.
- Snapshot creation and signing.
- Replication receipts and status.
- Audit-source identity, retention, and recovery controls.

The application team must not administer this boundary. The publication authority has read-only access to retained history and snapshot metadata; it has no permission to rewrite or delete events or change retention.

### 3.4 Independent administrator

Controls publication-service deployment, role trust, authorization policy, audit-custodian administration, and break-glass recovery. These responsibilities must not collapse into the application runtime identity.

## 4. Audit-history architecture

The independent audit sink is the authoritative committed event history for publication verification. The application's local `audit.jsonl` may remain a local operational mirror, but it is not a trust source for the publication authority.

The initial implementation should use an authenticated append API and immutable, ordered event storage. It must preserve the current event semantics and hash-chain format unless a separately reviewed schema change is approved.

### 4.1 Event envelope

Each accepted event consists of:

- `store_id` and audit `authority`.
- `seq`: sink-assigned, one-based sequence number.
- `previous_hash`: hash of the immediately preceding accepted event, or 64 zeroes for the first event.
- Existing event fields: action, approval ID, actor, event time, scope digest, and details.
- `hash`: SHA-256 of the canonical event object excluding the hash field.
- Authenticated producer identity and event-schema version, carried in the signed ingestion envelope or immutable ingestion metadata.

Canonical serialization must be deterministic and byte-for-byte specified. Duplicate JSON keys, non-finite numbers, malformed encodings, unknown schema versions, invalid sequence values, and invalid hashes must be rejected.

The sink assigns sequence numbers and validates the previous hash. A producer must not be allowed to choose an arbitrary sequence or reset the chain.

### 4.2 Append API

The audit custodian exposes a narrowly scoped operation:

`POST /v1/audit-stores/{store_id}/events`

Request:
- A bounded ordered batch of event bodies.
- A stable idempotency key for each event, derived from store identity and the event's stable transition identity.
- Authenticated workload identity through mutually authenticated transport or an equivalently strong workload credential.
- No caller-selected sequence number or previous hash is authoritative; the sink assigns and validates these.

Sink behavior:
1. Authenticate the producer and authorize it for the specified store and event classes.
2. Canonicalize and validate each event.
3. Serialize appends for a store.
4. Assign the next contiguous sequence and previous hash.
5. Persist the complete batch durably before acknowledging it.
6. Reject gaps, conflicting duplicates, invalid event transitions where the sink has policy for them, and attempts to replace prior events.
7. Return a signed append receipt.

A batch is all-or-nothing. If the sink cannot guarantee atomic batch acceptance, the API must return per-event durable outcomes and the client must reconcile each event by idempotency key before continuing. It must never guess whether an event was committed.

Exact replay of an already accepted idempotency key and identical event content returns the original receipt. Reuse of that key with different content is a security conflict and is rejected.

### 4.3 Signed append receipt

The sink signs a canonical receipt containing at least:

- Receipt schema version and signing-key ID.
- Store ID and authority.
- Accepted sequence number or contiguous sequence range.
- Previous and resulting head hashes.
- Event hash or batch digest.
- Idempotency key(s).
- Sink commit timestamp.
- Durable commit outcome and receipt ID.

The publication authority trusts only configured audit-custodian verification keys. Key rotation must retain old verification keys for the full evidence-retention period and must itself be independently audited.

A receipt proves that the custodian durably accepted the identified event(s). It does not, by itself, prove that the event's business assertions were true.

### 4.4 Commit ordering and local mirror

A lifecycle transition is not reported as successfully audited or eligible for subsequent approval-sensitive use until the independent sink has acknowledged durable acceptance.

Required ordering:
1. The application prepares the event from the validated transition.
2. The event is submitted to the independent sink.
3. The sink durably appends it and returns its signed receipt.
4. The application persists/reconciles its local record and local audit mirror.
5. The transition is marked audit-complete only after the required durable evidence is available.

If the sink commits but the response is lost, the client retries with the same idempotency key and identical content; it must receive the original receipt rather than append a duplicate.

If the sink accepts the event but the local mirror write fails, the independent event remains committed. The local mirror is repaired from the sink by exact sequence and hash; no new event is fabricated. The operation remains in a reconciliation-required state until local state and independent evidence are consistent.

If the sink is unavailable or rejects an event, the lifecycle operation fails closed. It must not report success based solely on a local append. There must be no asynchronous-only replication path that permits a lifecycle operation to become successful before independent durable acknowledgement.

The implementation must audit every lifecycle event writer. No alternate code path may mark a transition complete while bypassing the independent sink.

## 5. Snapshot and verification interface

The authority requires a consistent, immutable view of the audit stream. It must not assemble a snapshot from independently changing objects without a manifest binding them together.

### 5.1 Snapshot API

The audit custodian exposes:

`GET /v1/audit-stores/{store_id}/snapshots/latest`

and, for reproducible review:

`GET /v1/audit-stores/{store_id}/snapshots/{snapshot_id}`

The response contains:
- Immutable snapshot ID.
- Store ID, authority, and event-schema version.
- First sequence (must be 1 for a full-history snapshot).
- Committed high-water sequence.
- Hash at the high-water sequence.
- Event count.
- Canonical content digest.
- Snapshot creation time.
- Retention/immutability policy identifier.
- Signing-key ID and custodian signature.
- Ordered event records, or immutable segment references plus cryptographic proofs sufficient to reconstruct and verify the complete chain from sequence 1 through the declared high-water mark.

For the initial implementation, prefer a complete bounded snapshot of the current audit stream. If segmentation is necessary, each segment must have contiguous sequence boundaries, previous/next hash linkage, a content digest, and inclusion in the signed manifest. No unverified gaps or omitted ranges are allowed.

### 5.2 Authority verification algorithm

For every publication request, the authority must:

1. Authenticate the audit custodian and verify the snapshot-manifest signature against a pinned trusted key.
2. Check store ID, authority, schema version, retention policy, and snapshot identity against out-of-band configuration.
3. Verify that the snapshot begins at sequence 1, unless a separately reviewed trusted genesis/checkpoint scheme is in force.
4. Verify every event's canonical hash, previous-hash link, and exact contiguous sequence.
5. Verify the final event hash equals the manifest high-water hash and that the event count matches the declared range.
6. Verify the requested floor and candidate checkpoint sequence/hash against the event at that exact sequence. Sequence zero must use the defined all-zero genesis hash.
7. Confirm the snapshot high-water sequence is at least the highest sequence required by the proposed floor/candidate evidence.
8. Apply the configured maximum unanchored-suffix/freshness policy using the snapshot high-water mark and the checkpoint sequence.
9. Validate any signed approval receipts or other event-specific authenticity evidence required by the event type.
10. Record the snapshot ID, manifest digest, high-water sequence/hash, verification result, and custodian key ID in the publication decision evidence.

The authority must use a pure verifier over the fetched snapshot data. It must not call a helper that reopens the application's local audit file.

### 5.3 Completeness semantics

Completeness is defined precisely as follows:

- The audit custodian's high-water mark is the highest contiguous event sequence durably accepted by the independent sink.
- A signed append receipt is returned only after the corresponding event is durably committed.
- A successful lifecycle transition requires the relevant append receipt; local-only events are not committed audit events.
- A signed snapshot represents every accepted event from sequence 1 through its declared high-water mark, without gaps.
- A checkpoint at sequence N is verified only if the snapshot contains the exact event hash at N and the snapshot high-water mark is at least N.
- Events after N are an unanchored suffix. They are counted from the snapshot high-water mark and must satisfy the explicitly configured suffix policy.
- The authority records the immutable snapshot used for its decision. Events accepted after that snapshot are later events and are evaluated in the next verification/publication cycle.

This establishes completeness of the independently accepted audit stream. It does not prove that a compromised application emitted every event that should have existed. That residual authenticity/completeness-of-business-actions limitation is addressed in Section 8.

## 6. Replication lag and outage behavior

The independent sink is the authoritative append destination, not an eventually consistent backup.

### 6.1 Normal operation

Lifecycle event acceptance is synchronous with durable sink acknowledgement. The local audit file may be mirrored asynchronously for operational convenience, but that mirror is never used by the publication authority to establish completeness.

### 6.2 Lag detection

For every publication, compare:
- Required checkpoint sequence/hash.
- Snapshot high-water sequence/hash.
- Any configured minimum source receipt or transition receipt.

If the snapshot high-water sequence is below the required checkpoint sequence, or the expected event/hash is absent, publication must be rejected.

### 6.3 API outcome

Use a stable failure category such as:

`AUDIT_REPLICATION_LAG`

Return a retryable service-unavailable response (HTTP 503) with:
- Required sequence.
- Available high-water sequence.
- Snapshot ID, if one exists.
- A bounded `Retry-After` value where appropriate.

Do not expose event contents or sensitive internal details in the response.

The caller may retry the same publication request ID after the sink catches up. The authority must fetch and verify a fresh snapshot. It must not reuse a stale snapshot merely because the request ID is unchanged.

### 6.4 No unsafe waiting or fallback

- No unbounded polling while holding application or publication locks.
- No publication based on a stale or incomplete snapshot.
- No fallback to the application's local audit file.
- No automatic reduction of the suffix limit to make a stale snapshot pass.
- No automatic rebaseline or checkpoint replacement.
- If the sink is unavailable, inconsistent, or behind, publication is rejected and approval-sensitive operations remain fail-closed according to the existing runtime policy.

An asynchronous spool may be used only as a transport retry queue. It must not be treated as accepted audit history until the sink returns its durable signed receipt.

## 7. Publication API and advancement protocol

The publication service exposes one narrowly scoped operation:

`POST /v1/anchors/{store_id}/advancements`

Request fields:
- `request_id`: unique idempotency identifier.
- `expected_generation`: caller's expected current generation.
- `reason`: bounded non-empty justification.
- Optional reference to a prepared publication bundle, if the bundle is held in a separately controlled staging location.

The request must not contain an arbitrary anchor item, caller-selected generation to persist, arbitrary S3 location, or authoritative audit history.

The authority:
1. Authenticates and authorizes the caller for the configured store.
2. Reads the current anchor strongly consistently.
3. Confirms generation and canonical anchor payload agree.
4. Rejects a stale expected generation.
5. Reads the configured S3 floor and exact pinned candidate VersionId.
6. Retrieves and validates the exact candidate envelope.
7. Fetches and verifies a fresh signed audit snapshot from the independent custodian.
8. Verifies floor and candidate checkpoints against that snapshot, including sequence/hash and suffix policy.
9. Reuses the v3 validation rules for generation +1, nondecreasing sequence/timestamps, same-sequence identity consistency, candidate identity, legacy-entry counts, and exact envelope binding.
10. Constructs the next anchor from verified current state and validated evidence.
11. Performs a conditional DynamoDB write requiring both the expected generation and exact previously read anchor payload.
12. Records the result and its evidence references in independent retention.

The final conditional write remains mandatory. It protects against competing cooperating publishers; the authority boundary protects against application callers bypassing the SDK.

### 7.1 Idempotency and uncertain outcomes

- Identical retries with the same request ID return the original recorded outcome.
- Reuse of a request ID with different content is rejected.
- If the DynamoDB write may have succeeded but the response was lost, the authority must read the anchor and reconcile it against the proposed canonical payload and publication record before retrying.
- An ambiguous outcome is reported as indeterminate until reconciled. It must never be reported as a definite failure or success without evidence.

### 7.2 Bootstrap

Bootstrap is separate from advancement:
- Create-only.
- Existing rows are never overwritten.
- Requires independently reviewed initial floor, candidate, audit snapshot, account/table identity, and bootstrap authorization.
- Creates generation 1 in a new namespace only where explicitly approved.
- Cannot be invoked as an automatic recovery path.

## 8. Integrity, completeness, authenticity, and residual threat model

These properties must not be conflated.

**Integrity:** the retained event chain has not been modified, reordered, or silently truncated. Enforced through canonical event hashes, sequence continuity, previous-hash linkage, signed manifests, and immutable retention.

**Completeness of accepted events:** every event acknowledged by the audit custodian is present in the signed snapshot through its high-water mark. Enforced through synchronous durable append receipts, sink-assigned contiguous sequence numbers, and full-chain snapshot verification.

**Authenticity:** the event's actor and business assertion are genuine. The sink's producer authentication proves which workload submitted an event; it does not prove that a compromised workload told the truth. Event types that authorize consequential actions must carry independently verifiable evidence, such as signed approver receipts bound to the exact request/scope/decision. The authority must validate those receipts against separately controlled verification keys and policy.

**Completeness of business actions:** a compromised application might suppress an event before submission. The sink cannot prove that an event it never received should have existed. The design therefore requires all approval-sensitive state transitions to be gated on sink acknowledgement and requires independent signed decision evidence for approvals. If resistance to a fully compromised application process is required, the event-producing transition itself must move into an independently administered service; merely replicating the application's log is not sufficient.

The design is intended to resist compromised application callers and prevent them from altering the retained audit history or directly writing the anchor. It does not by itself guarantee safety after full compromise of both the publication authority and its privileged execution identity. That stronger threat requires a second independent attestation authority or storage that enforces advancement outside the publication authority's control.

## 9. IAM and administrative controls

**Application identity**
- No anchor write permission.
- No publisher-role assumption.
- No audit-custodian administration, deletion, retention, or snapshot-signing permissions.
- May submit only authorized audit events and publication requests.

**Publication authority identity**
- Read current anchor.
- Conditional write to the exact anchor table.
- Read configured S3 floor/candidate objects.
- Read audit snapshots and manifests.
- Verify custodian signatures.
- No audit-history write/delete or retention administration.
- No IAM, account, or table administration.

**Audit producer identity**
- Append only to its authorized store and event classes.
- No update/delete/list-retention-policy or snapshot-signing administration.
- Must be distinct from the audit custodian administrator.

**Audit custodian identity**
- Controls append sequencing, immutable retention, snapshot manifests, and signing keys.
- Must not be assumable by the application or publication service.

**Independent administrator**
- Controls role trust, policy changes, service deployment, key rotation, and break-glass recovery under independent approval.

IAM identity policies, resource policies, trust policies, SCPs where applicable, and actual CloudTrail evidence must be reviewed. Policy examples are not qualification evidence.

## 10. Audit and publication evidence

Every publication attempt must record:
- Request ID and authenticated caller identity.
- Store and authority identity.
- Previous generation and resulting generation, if successful.
- Previous and resulting canonical anchor digests.
- Floor and candidate checkpoint IDs and exact candidate VersionId.
- Audit snapshot ID, manifest digest, high-water sequence/hash, and custodian signing-key ID.
- Verified checkpoint sequence/hash and computed unanchored suffix.
- Authorization, validation, and persistence outcome.
- Publication service version and deployment identity.
- Failure category and reconciliation evidence, where applicable.

Append receipts, signed snapshot manifests, publication decisions, and role-assumption/write evidence must be retained outside application-writable storage and outside the publication service's ordinary mutable control plane.

Alert on every anchor write, unexpected bootstrap, denied direct write, publisher-role assumption, failed signature, sequence gap, conflicting duplicate, replication lag, snapshot inconsistency, and authority/policy change.

## 11. Failure and recovery

Fail closed when:
- The audit custodian cannot be authenticated.
- A snapshot signature or content digest is invalid.
- The snapshot has a gap, fork, truncation, or invalid high-water mark.
- Required checkpoint sequence/hash is not present.
- Replication lag exceeds the required checkpoint.
- The unanchored suffix exceeds policy.
- Required signed approval evidence is missing or invalid.
- The S3 floor, candidate, or DynamoDB anchor is unavailable or inconsistent.
- Authorization or conditional persistence fails.
- Publication outcome is ambiguous.

Recovery must preserve the old anchor, audit snapshots, receipts, and failed-attempt evidence. It requires an independently reviewed procedure. No reset, silent truncation, automatic rebootstrap, or fallback to local audit history is allowed.

## 12. Required adversarial and qualification tests

### Unit/contract tests
1. Valid contiguous batches append and return verifiable receipts.
2. Sequence gaps, wrong previous hashes, malformed events, duplicate keys, and conflicting idempotency replays are rejected.
3. Exact idempotent replay returns the original receipt without a second append.
4. Snapshot signature, manifest digest, event count, sequence continuity, and final hash are verified.
5. Missing, truncated, forked, reordered, or altered history is rejected.
6. Checkpoint sequence/hash must match the exact event in the snapshot.
7. Snapshot high-water below required checkpoint returns `AUDIT_REPLICATION_LAG`.
8. Suffix above configured policy is rejected.
9. Authority never opens or reads the application's writable audit file.
10. Local mirror failure after remote commit is reconciled without duplicate append.
11. Sink outage prevents a lifecycle transition from being marked audit-complete.
12. Missing or invalid signed approval evidence is rejected.
13. Direct application PutItem and publisher-role assumption are denied.
14. Forged, stale, replayed, or concurrent advancement requests cannot bypass validation or conditional persistence.
15. Ambiguous DynamoDB outcomes are reconciled before retry.

### Integration/qualification tests
- Verify actual sink durability and signed receipt behavior.
- Verify immutable retention and read-only authority permissions.
- Verify application producer cannot update/delete prior events or administer retention.
- Verify publication authority cannot mutate audit history.
- Verify snapshot consistency under concurrent appends.
- Verify replication-lag behavior, recovery, and idempotent retry.
- Verify actual IAM and cross-account policies, not only mocked policy documents.
- Verify audit evidence remains available after application and publication-service restart.

Mocks may establish logic but do not qualify real storage immutability, IAM isolation, or service identity. Live AWS qualification is a separate, explicitly authorized phase; this contract authorizes no provisioning or deployment.

## 13. Acceptance criteria

F-03-R2 remains open until:
- The publication authority is implemented and separately administered.
- The independent audit custodian and append/snapshot interfaces are implemented.
- Lifecycle success requires durable sink acknowledgement.
- Signed receipts and immutable, complete snapshots are verified.
- The authority verifies from the independent snapshot without reading the application log.
- Replication lag, suffix policy, and outage behavior fail closed.
- Application callers have no direct anchor-write capability.
- Only the publication authority can write the anchor.
- Existing v3 validation and conditional persistence are enforced.
- Required adversarial tests pass.
- Actual IAM, retention, and service-boundary qualification passes.
- Independent security review accepts the evidence.

Passing unit tests or documenting intended IAM permissions does not close the finding.

## 14. Scope and implementation boundaries

This document authorizes architecture review and subsequent implementation planning only.

It does not authorize:
- AWS provisioning or account changes.
- IAM role, trust, or policy changes.
- Production audit migration or production anchor writes.
- Service deployment.
- PR merge or conversion from draft.
- Changes to the v3 anchor schema without separate review.

PR #58 remains draft and unmerged. F-03-R1 migration rehearsal remains a separate workstream.

## 15. Independent design-review questions

Reviewers are asked to issue evidence-based findings on:

1. Whether the audit custodian is sufficiently independent from the application and publication authority.
2. Whether synchronous durable append acknowledgement is correctly integrated with every lifecycle transition.
3. Whether signed receipts, idempotency, and sink-assigned sequence numbers prevent gaps, forks, and ambiguous duplicate writes.
4. Whether the signed snapshot manifest and full-chain verification establish completeness through the declared high-water mark.
5. Whether the snapshot/suffix semantics are safe under concurrent event appends.
6. Whether event authenticity and suppression by a compromised application are accurately bounded and adequately controlled for the stated threat model.
7. Whether the publication authority can independently verify all required checkpoint and approval evidence without reading application-writable files.
8. Whether IAM separation, immutable retention, key rotation, monitoring, and recovery are enforceable and testable.
9. Whether any race, replay, rollback, confused-deputy, or fail-open path remains.
10. Whether the acceptance criteria are sufficient to close F-03-R2 after implementation and qualification.

**Review disposition requested:** approve the architecture, request specific changes, or reject it with evidence and required remediation. No implementation or infrastructure changes are included in this design submission.
