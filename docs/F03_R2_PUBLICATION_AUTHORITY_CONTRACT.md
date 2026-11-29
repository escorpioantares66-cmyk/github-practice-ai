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


### 3.4 Administrative separation and authoritative trust topology

The high-assurance design has **seven distinct operational security domains/accounts**: (1) application workloads; (2) publication authority, anchor table, pin and authority-local publication evidence; (3) audit custodian; (4) approval governance; (5) checkpoint and floor evidence; (6) independent evidence collection and alerting; and (7) consequential-action execution (executor/sandbox host). The organization management/root plane is an eighth, implicit trust root. It has no routine workloads, cannot satisfy quorum by itself, and is subject to hardware-backed MFA, independent logging and two-person control over member-account trust and recovery. These seven domains and the management/root plane are the sole authoritative topology throughout this contract. No account consolidation may be represented as satisfying the high-assurance profile.

The publication authority and audit custodian must not share an administrator capable of independently changing both trust domains. Each domain has distinct privileged identities, accountable operator groups, key custody and recovery. No individual may unilaterally change two domains' role trust, verification-key roots, retention or recovery controls.

**Change-class quorum matrix**

| Change class | Required independent approvals | Applying component |
|---|---|---|
| Application workload identity, producer scope or application policy | Application domain + approval-governance domain | Application-domain target adapter |
| Publication authority role, anchor table, pin store or publisher policy | Authority domain + approval-governance domain; custodian approval if custodian trust/data is affected | Authority-domain target adapter |
| Custodian append, snapshot, signing, retention or recovery controls | Custodian domain + approval-governance domain; authority approval if authority trust is affected | Custodian-domain target adapter |
| Approver roster, delegation, approval policy or quorum policy | Approval-governance domain + custodian domain | Approval-governance target adapter |
| Checkpoint signer, floor publisher, candidate source or floor policy | Checkpoint/floor domain + approval-governance domain; authority approval for authority trust changes | Checkpoint/floor target adapter |
| Evidence collection, alerting, retention or monitoring | Evidence/alerting domain + approval-governance domain; affected source domain also approves source-side changes | Evidence-domain target adapter |
| Action executor, sandbox host, execution policy or action credentials | Action-execution domain + approval-governance domain; application domain also approves interface changes | Action-execution target adapter |
| Cross-domain trust or organization management/root recovery | Every affected domain plus two distinct approval-governance approvers; management/root alone never counts | Each affected domain's target adapter |

Every approver signs the exact canonical change digest, target, change class, policy/roster version, expiry and nonce using an individually held hardware-backed credential. The required domain set is derived from the matrix, not selected by the requester. Two signatures from the same person, session, key or administrative domain do not satisfy quorum.

A compromised or unavailable approval orchestrator must not acquire cross-domain mutation privileges. Each target domain independently verifies the required signatures and applies only its own scoped changes through a domain-local adapter with domain-scoped credentials. The orchestrator only coordinates and records; it holds no target write credentials. An independent evidence-domain detector compares every applied change with its approved digest and alerts on mismatch.

**Emergency containment:** a separately authorized incident commander may invoke a pre-provisioned deny-only path to disable or restrict a compromised credential, role, endpoint or execution capability. This path may reduce privilege but cannot grant privilege, restore access, change trust roots or perform publication. It creates an immediate custodian-witnessed and independently alerted record and receives retrospective review by the normal quorum. If the custodian is unavailable, the deny-only action is logged to the independent evidence domain and reconciled before normal operation resumes.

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

Canonical event bytes use RFC 8785 JSON Canonicalization Scheme over UTF-8. Reject duplicate keys, invalid UTF-8, non-NFC strings, non-finite/floating-point values where integers are required, negative zero, unsafe integers and unknown schema versions. Sequence, generation, timestamp and count fields are non-negative safe integers no greater than 9,007,199,254,740,991. Hashes use SHA-256 with explicit versioned domain-separation labels; receipts, manifests, barriers, decisions, checkpoint-issue receipts, intents and witnesses use distinct purpose labels. The producer/store/authority envelope is a versioned audit event/hash-chain schema change and requires separate schema review and independent test vectors before implementation. Genesis is a custodian-signed sequence-1 event; application-local history is only an untrusted legacy archive and never custodian genesis.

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

Approval, denial, revocation, suspension, withdrawal, roster/delegation and approval-policy decisions are submitted directly to the custodian by the authorized approver or independent approval service; the application cannot originate, forward as the signer, or suppress the custodian acceptance. The custodian authenticates the signer, verifies exact scope and policy version, assigns immutable accepted_at from its trusted clock, appends to the lifecycle chain and returns a signed receipt. Initial approver-roster genesis is approved by the required governance and custodian trust domains through an out-of-band ceremony; neither initial administrator can add itself. Subsequent roster changes are versioned, signed direct submissions binding prior and resulting roster/policy versions. The custodian cutover marker is defined in §15.3; pre-custodian approvals cannot authorize new use after that marker.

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


### 5.3 Freshness, request-bound barriers and acknowledged-receipt lower bound (B1)

For every publication request, after authenticating the caller and assigning its scoped request ID, the authority generates a cryptographically random 256-bit nonce. The custodian returns a signed, single-use barrier binding nonce, store ID, authority ID, request ID, challenge time, custodian accepted high-water sequence/hash and custodian commit time. The barrier must be issued after the challenge and expires no later than five minutes after issuance. A barrier from another request, action, store or authority is invalid. Every retry, recovery or revalidation obtains a new nonce and barrier.

The custodian's on-demand snapshot operation runs after the barrier and must materialize or identify an immutable snapshot whose high-water includes the barrier sequence. Periodic snapshots cannot substitute. If the snapshot cannot reach the barrier within the configured service deadline, return AUDIT_REPLICATION_LAG (HTTP 503); never fall back to an older snapshot.

For each publication:
- The selected snapshot high-water must be at least the barrier sequence and every acknowledged receipt required by the request.
- The snapshot must not exceed the configured maximum age.
- The unanchored suffix is the current verified snapshot high-water minus the checkpoint sequence, after signature, chain, prefix-extension, receipt-barrier and freshness checks. The pin is a non-regression lower bound, not the suffix input.
- A stale snapshot must never understate the suffix or make an old anchor appear fresh.

For consequential action execution, the action executor obtains its own fresh, single-use barrier bound to the exact action request. At the moment of effect, the barrier age must not exceed the approved revocation freshness bound, capped at 60 seconds. The five-minute publication barrier limit does not apply to action execution. The executor independently checks the latest status index/revocation state through that barrier and expiry against its trusted clock.

Maximum snapshot age, maximum suffix, publication barrier lifetime, action barrier age, revocation propagation, trusted clock source and clock-skew policy are explicit numeric deployment settings approved by the risk owner. Five minutes for publication barrier, 60 seconds for action/revocation freshness and five seconds maximum absolute clock skew are upper bounds; the risk owner may tighten them. Unset policy, stale revocation feed, clock uncertainty, rollback or skew above five seconds fails closed. Revocation freshness is separate from the 99.9% monthly availability objective; stale revocation state suspends affected actions even if the availability objective is met.

The custodian's latest operation must be linearizable relative to acknowledged append receipts or expose a signed barrier proving every append committed before the barrier is included. The snapshot must not be older than configured maximum age. No limit may be silently relaxed during an outage. If the required barrier/receipt sequence is absent or freshness cannot be proven, reject; never accept stale snapshot fallback.





### 5.3.1 Trusted-clock and barrier-age protocol (planning completion)

**Clock sources and trust:** each custodian, publication-authority and action-executor runtime must use an authenticated time service backed by at least two independently administered sources. The implementation records source identity, last successful synchronization, measured offset, uncertainty and synchronization state. A local monotonic clock (not wall-clock time) measures elapsed time from barrier receipt to use; wall-clock timestamps are for signed evidence and cross-system correlation, not the sole age calculation.

**Acceptance limits:** the deployment's trusted-time policy must specify the source configuration, polling/holdover policy, maximum uncertainty, maximum offset and alert thresholds. The contract ceilings are absolute offset/skew of five seconds and barrier age of 300 seconds for publication or 60 seconds for consequential action; the risk owner may set tighter limits. The runtime must establish the time-health state at barrier receipt and re-check it immediately before effect/publication. Barrier age is computed conservatively as signed issuance-to-receipt uncertainty plus monotonic elapsed time; uncertainty is added, never subtracted. The trusted clock must be capable of detecting wall-clock rollback independently of monotonic elapsed time.

**Fail-closed conditions:** loss of both authenticated sources beyond approved holdover, uncertainty/offset above policy, monotonic clock reset or discontinuity, wall-clock rollback, source disagreement beyond policy, or missing time-health telemetry invalidates the barrier and blocks the governed operation. Restart/reboot invalidates outstanding barriers. No barrier age is reset by retry, queueing, process restart or conversion between wall and monotonic time. A fresh nonce/barrier is required after any invalidation.

**Evidence:** record clock-health state and source identifiers with barrier receipt, action/publication decision and denial. Emit alert to the independent evidence domain on threshold breach, rollback, source loss or attempted operation under uncertain time. Qualification must test source loss, rollback, reboot, monotonic discontinuity, excessive uncertainty, spoofed source and recovery; recovery requires healthy synchronization continuously for the risk-owner-approved stabilization interval before governed operations resume.


### 5.4 Sink restore, failover, and sequence non-reuse (B1)

The custodian must prevent backup restore/failover from reusing any acknowledged sequence for different content. Preserve sequence allocator/high-water and accepted idempotency/receipt index in a recovery domain independent of the restorable event-store image. Before serving writes after restore/failover, reconcile recovered stream against independently retained maximum acknowledged sequence/hash and receipt history. If behind or conflicting, quarantine read-only; do not accept appends, reset sequence or mint replacement history.

Recovery resumes only from a verified state preserving prior sequence/hash prefix and all issued receipts. If continuity cannot be established, retire the old store ID and allocate a never-before-used ID from the append-only custodian registry. Require fresh create-only bootstrap and a signed cross-reference to the retired store's last witnessed sequence/hash/generation. Store IDs are never reused; retirement invalidates outstanding approvals for new use, which must be reissued. A new store ID is not represented as continuation of the old chain. An epoch/namespace reset under an existing store ID is prohibited.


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
10. Compute the unanchored suffix from the current verified snapshot high-water minus the checkpoint sequence and enforce the approved numeric suffix policy.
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


### 7.1 Floor, candidate, and checkpoint authority (B2)

The authority—not the application caller—selects floor and candidate evidence:
- Bucket, account, region, prefixes, object naming rules, encryption and retention controls are fixed in independently administered configuration.
- The request schema contains no staging-bundle, candidate-reference or caller-selected source field. Any such field is rejected.
- The authority enumerates every in-scope candidate version within risk-owner-approved bounds. Only objects outside the configured account/store/prefix namespace may be excluded before candidacy. An in-scope malformed, expired, unsigned, wrong-scope or inconsistent object is invalid and cannot be silently filtered.
- S3 delete markers are never candidates; an unexpected delete marker at an authoritative key blocks selection.
- The custodian allocates a signed, monotonic checkpoint-issue sequence per store when a checkpoint submission is accepted. The sequence is external signed metadata bound to the checkpoint's canonical digest, signer, store and acceptance receipt; it is not embedded in checkpoint content. Re-issuing byte-identical checkpoint content therefore does not change its content digest, but receives a distinct issue-sequence receipt.
- Candidate ordering is: highest checkpoint sequence; then highest custodian-issued checkpoint-issue sequence; then, only for byte-identical content and identical checkpoint identity, earliest immutable S3 VersionId under a documented byte-order rule. Different content digest, checkpoint identity or checkpoint hash at the same highest checkpoint sequence is a fork and blocks publication. The identity tie-break never resolves a content fork.
- An invalid newest in-scope candidate blocks publication. It may be excluded only after a witnessed quarantine disposition and a new selection request under a new request ID.
- Quarantine binds exact VersionId, digest, reason, evidence and expiry. It requires the accountable risk owner or formally appointed alternate, plus two different human approvers: one eligible approver from approval governance and one from the checkpoint/evidence domain. None may be the candidate producer, floor publisher or authority operator for that candidate. The candidate producer, floor publisher and publication authority cannot quarantine unilaterally.
- A dedicated floor-publisher identity and key are separate from the checkpoint signer identity and key. The checkpoint signer signs checkpoint content; the floor publisher signs floor transitions. Neither may write the anchor, mutate lifecycle history, administer approver eligibility or change its own trust root.
- Floor state is PROPOSED → EVIDENCE_ACCEPTED → PUBLISHED → ANCHOR_CONFIRMED. The floor publisher alone advances floor state. A floor is bound to store, sequence/hash, candidate identity, exact S3 VersionId, checkpoint issue receipt, policy version and publication intent. Only the exact witnessed in-flight intent permits temporary floor/anchor divergence between CAS and confirmation; no later publication starts until confirmation or witnessed recovery.
- The authority validates exact envelope signature, signer authorization, store/authority scope, checkpoint sequence/hash, checkpoint-issue receipt, candidate identity and exact S3 VersionId.



### 7.2 Advancement protocol and fenced publication intent

The authority:
1. Authenticates and authorizes the caller; scopes request ID to store and caller and rejects conflicting replay.
2. Reconciles any existing intent. The custodian—not an individual authority process—enforces at most one OPEN intent per store.
3. Reads the current anchor strongly consistently and confirms generation and canonical payload agree.
4. Compares the live anchor with the latest custodian-witnessed completion record under §7.3.
5. Rejects a stale expected generation.
6. Selects the configured floor and exact eligible candidate version itself under §7.1.
7. Retrieves and validates the exact candidate envelope, separate checkpoint signature and checkpoint-issue receipt.
8. Generates a fresh 256-bit request nonce, obtains a single-use request-bound custodian barrier and an on-demand signed snapshot after that barrier. It verifies the snapshot and advances the pin before making the publication decision under §5.
9. Verifies floor/candidate checkpoints against the current verified snapshot, decision status, suffix policy and current-use approval state.
10. Applies existing v3 validation rules for generation +1, nondecreasing sequence/timestamps, same-sequence identity consistency, candidate identity, legacy-entry counts and exact envelope binding.
11. Constructs the next anchor from verified current state and validated evidence.
12. Obtains a custodian-witnessed intent and active fencing token. The intent binds store/account/table, request ID, expected generation and prior anchor digest, proposed generation and canonical digest, exact floor/candidate/checkpoint/VersionId, checkpoint-issue receipt, accepted snapshot/high-water/hash/pin, decision references, policy version and authority build. The custodian creates the sole OPEN intent and writes its fencing guard item before acknowledging.
13. Performs one DynamoDB transaction containing (a) a condition check that the custodian-controlled guard item remains OPEN with the exact intent ID and fencing token, and (b) the conditional anchor write requiring expected generation and exact previously read anchor payload. The guard item is in the same account and region as the anchor table so both conditions participate in the same atomic transaction. The authority can condition-check/read it but cannot create, update or delete it; only the custodian's scoped role can transition its state.
14. After confirming the resulting anchor, asks the custodian to mark the intent APPLIED and append a completion witness. The custodian independently reads the anchor and requires exact proposed generation/digest before changing OPEN to APPLIED.

**Fence and abandon race:** the custodian's guard item is the linearization point. To abandon while the anchor remains at the exact expected prior value, the custodian executes one atomic transaction in the anchor account/region that (a) condition-checks the anchor's exact prior generation and digest and (b) changes the guard from OPEN to ABANDONED for that intent/fence token. The authority's anchor-write transaction condition-checks the same guard item. Exactly one operation wins: if the anchor write wins, the abandon transaction's prior-anchor condition fails; if abandonment wins, every delayed/resumed writer's guard condition fails. A process-local lease, timeout or in-memory lock is not a substitute. The custodian alone enforces the one-open-intent invariant and allocates monotonically increasing fencing tokens.

A deterministic safety failure (current-use revocation, expired barrier or invalid candidate) may be abandoned without two-domain approval only when the custodian atomically verifies the exact prior anchor and changes OPEN to ABANDONED as above. The authority signs the reason; the custodian witnesses the transition. If the anchor is ambiguous, differs from both prior and proposed values, or cannot be read consistently, no unilateral abandon is permitted: quarantine and require two-domain recovery approval.

Recovery is deterministic:
- OPEN intent + anchor equals exact prior value: retry only the identical proposed payload, with a fresh barrier/snapshot and full current-use revalidation, while the fence remains OPEN.
- OPEN intent + anchor equals exact proposed digest/generation: custodian marks APPLIED and appends completion witness idempotently.
- ABANDONED intent + anchor equals exact prior value: terminal safe-abandon state; a new request may begin only after the custodian records the closed intent.
- ABANDONED intent + anchor equals the abandoned proposed digest/generation: raise PUBLICATION_EVIDENCE_MISMATCH, quarantine and alert; never treat as ordinary success.
- Any other anchor state, guard/fence mismatch, duplicate OPEN intent or missing witness is quarantined and fails closed.
- APPLIED intent + anchor behind or different from completion digest is a rollback/tamper incident.

The final transaction protects against competing publishers; the custodian-controlled fence prevents a paused or stale authority process from applying an abandoned intent.



### 7.3 Anchor rollback, deletion, and re-bootstrap protection (B3)

Before every advancement, compare the strongly read live anchor against the latest **custodian-signed completion witness**, not merely the authority-local publication-evidence record:
- Store/table/account/namespace identity must match.
- Generation and canonical anchor digest must match the latest completed publication witness.
- The live anchor must not be older, absent or inconsistent with the witness.
- A mismatch, missing row, lower generation or unexpected digest is ANCHOR_ROLLBACK_DETECTED / PUBLICATION_EVIDENCE_MISMATCH; alert and fail closed before any write.
- Authority-local publication evidence and pin are useful cross-checks, but are not the independent rollback authority. The custodian witness chain and its separately retained evidence-domain copy are the external comparison source.

Anchor controls include deletion protection, restricted administration, protection against unauthorized replacement/restore, independent monitoring, and restore verification against the latest custodian completion witness. Deleted-row re-bootstrap is prohibited. Only initial bootstrap may create the first anchor and initial pin, after signed genesis, initial floor/candidate/checkpoint, store/account/table identity, initial approver roster and all bootstrap evidence are verified and independently witnessed. The initial pin is the sole missing-pin exception and must be created before the create-only anchor operation; a missing pin on an existing store always fails closed. Bootstrap requires the quorum for the affected domains in §3.4 and a custodian-witnessed bootstrap intent/completion. A missing anchor or pin on an existing store is an incident, never a bootstrap exception.

Any exceptional recovery requires preserved old evidence, a new request/store identity where continuity cannot be proven, two-domain recovery approval, explicit risk-owner authorization and a custodian-witnessed decision. Store IDs are allocated from an append-only custodian registry of active and retired IDs and may never be reused. Retirement invalidates outstanding approvals for new use; approvals must be reissued against the new store. The retirement/cross-reference record binds the old store's last witnessed sequence/hash/generation and the new store's genesis.


### 7.4 Idempotency and uncertain outcomes

Identical retries with the same scoped request ID return the original recorded outcome. Reuse with different content is rejected. If the DynamoDB write may have succeeded but the response was lost, the authority reads the anchor and reconciles it against the proposed canonical payload and independent publication record before retrying. An ambiguous outcome remains indeterminate until reconciled.


## 8. Integrity, authenticity, suppression, and residual risk (B6)

**Integrity** means retained event history has not been modified, reordered, forked or silently truncated. It is enforced through canonical event hashes, contiguous sequences, previous-hash linkage, signed manifests and immutable retention.

**Completeness of accepted events** means every event acknowledged by the custodian is present in the signed snapshot through its monotonic high-water. It is enforced through durable receipts, monotonic snapshot pinning, prefix-extension checks and full-chain verification.

**Authenticity** means the event's actor and business assertion are genuine. Producer authentication identifies the workload that submitted an event; it does not prove that a compromised workload told the truth. Consequential decisions require independent signed evidence.

Grants, denials that change lifecycle state, revocations, cancellations, suspensions, withdrawals, approver eligibility/delegation/policy changes, overrides, break-glass and recovery decisions require independently verifiable signed evidence bound to exact store, request/transition ID, subject, scope digest, decision, policy/version, approver identity, issue time, expiry and unique replay-resistant decision ID.

**Historical validity** is evaluated at immutable custodian-assigned accepted_at: was signature, exact scope, approver eligibility, delegation, roster and policy version valid when the custodian durably accepted the decision? **Current-use validity** is separately evaluated immediately before each approval-sensitive action/publication: re-evaluate every revocation, suspension, withdrawal, roster/delegation/policy change accepted by the custodian through a fresh request-bound barrier, and evaluate expiry against trusted current time. A later revocation does not rewrite historical validity, but blocks every subsequent use. Historical validity never makes expired or revoked evidence usable.

Approval-sensitive operations include initial grant, consequential sandbox/external action, anchor publication, override, break-glass and recovery. Publication authority checks before anchor publication. A separately administered action executor/sandbox host checks current-use validity immediately before the business effect and cannot be bypassed by application code. Application-side checks are defense in depth only. Each action-enforcement request obtains a fresh single-use barrier; at the effect boundary the barrier must be no older than the approved revocation freshness bound, capped at 60 seconds. Publication may use its separate request-bound barrier, capped at five minutes. Authority and executor use a trusted synchronized clock with absolute skew no greater than five seconds; clock uncertainty or rollback fails closed. The executor verifies barrier signature, nonce, request/action scope, current status index and decision expiry using its trusted clock. If revocation feed exceeds its approved freshness bound, affected actions suspend even if the 99.9% monthly availability objective is met.

Where an operation has no independent enforcer, F-03-R2 protects audit integrity only; the application remains trusted to enforce approval. A named risk owner must sign a residual-risk record identifying operation, threat, consequence, compensating controls, accountable owner and review/expiry date **before planning approval**. Otherwise the operation must move behind an independent enforcer before production qualification. Missing, stale, unavailable or mismatched evidence blocks action.

The custodian signs a deterministic, versioned status index bound to exact lifecycle sequence/hash and policy version. The authority and action executor independently recompute it or perform reproducible, risk-owner-approved spot checks. It is an acceleration structure, not a trust root; stale, incomplete, unsigned or non-reproducible indexes fail closed.

**Application suppression limitation:** a fully compromised application can suppress an event before submission. The custodian cannot prove an event it never received should have existed. The risk owner must explicitly accept this residual or move the event-producing transition to an independent service.

**Custodian compromise residual:** a fully compromised custodian—not merely a stolen signing key—could fabricate forward lifecycle events, barriers, snapshots, status indexes, issue receipts and witness records. Monotonic pins detect regression but do not prove forward evidence truthful. The risk owner must explicitly accept this residual. Compensating controls: independently recompute event chains/status indexes in the evidence domain; stream signed receipts, manifests, barriers, checkpoint-issue receipts and witness records to immutable evidence-domain storage; alert on sequence, timing, signer, policy and cross-source divergence; keep custodian administration/keys separately controlled; rehearse recovery from evidence-domain copies. If unacceptable, split custodian signing, sequencing and retention across independently administered witnesses before production qualification.

The risk owner signs acceptance for application suppression and custodian compromise where applicable, naming threats, affected event classes, compensating controls, operational consequences and review/expiry date. AI review is not risk acceptance.




### 8.1 Signed revocation/status-index protocol and consistency (planning completion)

The status index is a deterministic, signed derived view—not an independent authorization source. Its envelope must contain: schema/version; store and authority IDs; exact request/action ID and barrier nonce; lifecycle high-water sequence and hash; roster and policy versions; decision ID; subject and scope digest; decision state (active, revoked, suspended, withdrawn, expired or unknown); accepted_at and relevant expiry; index generation; issued_at and expires_at; signer key ID and algorithm; and canonical content digest. Entries must distinguish historical acceptance state from current-use state and preserve the source event IDs/sequences for each transition.

**Consistency requirement:** for publication, the index must be derived from the exact verified snapshot/high-water already accepted under §5. For action enforcement, the executor obtains its action-specific barrier, then reads a signed index that covers that barrier's lifecycle sequence/hash and all accepted revocation/roster/policy events through that point. The index high-water may be later, but it must be a verified prefix extension of the barrier; forked, regressed, mismatched or unproven indexes are rejected. The read must be linearizable to the custodian barrier, or the index must be independently recomputed from the immutable chain through the barrier. A cache is allowed only when the signed index's age, high-water and request binding satisfy the approved freshness policy; caches cannot bypass the action barrier age limit.

**Verification and use:** the verifier checks signature/key status, canonical digest, schema, store/authority, request/action binding, nonce, lifecycle high-water/hash, roster/policy versions, decision identity/scope, state transitions, issued/expiry times, and trusted-clock health. It recomputes current-use status from accepted events through the barrier where necessary. Unknown, conflicting, incomplete, stale, unsigned, non-reproducible or unbound status is treated as denied. The executor checks expiry at effect time and denies if revoked, suspended, withdrawn, policy/roster no longer eligible, or expired. Revocation acceptance must become visible to action barriers within the approved propagation limit (≤60 seconds); failure to prove that bound suspends affected actions. The index signature and source-event references are retained in the independent evidence domain.

**Schema and qualification:** define exact field types, canonical serialization, signature algorithm, key rotation/revocation, index construction, consistency semantics and cache behavior in the separately reviewed schema package before implementation. Tests must include conflicting status transitions, stale cache, a revocation accepted just before/after barrier, index fork/rollback, roster/policy changes, expiry during queueing, missing source events, index signature compromise, and custodian/index disagreement. The index cannot authorize an action on its own.


## 9. IAM, key trust, rotation, compromise, and recovery (B4, B5)


### 9.1 Identity and permission matrix

| Identity / component | Domain | Credential and inputs | Allowed authority | Prohibited authority |
|---|---|---|---|---|
| Application workload | Application | Producer credential | Submit authorized events and scoped advancement requests | Anchor/guard/floor writes, approvals, trust administration |
| Publication authority | Authority | Workload identity; signed snapshots, barriers, decisions and candidate evidence | Verify evidence; conditional anchor transaction; write authority-local pin/evidence | Lifecycle/witness mutation; guard-state mutation; custodian or trust administration |
| Audit producer | Application | Scoped append credential | Append authorized event classes | Update/delete, retention, restore, snapshot signing |
| Audit custodian | Custodian | Receipt/manifest/barrier/witness keys; scoped cross-account guard role | Sequence lifecycle events; sign receipts/snapshots/barriers; own witness chain; create/close intent guard; enforce one OPEN intent | Anchor writes, approval governance, application administration |
| Approver / approval service | Approval governance | Individual hardware-backed decision/roster key | Sign exact-scope decisions, roster changes and quorum approvals | Anchor, guard or audit mutation; unilateral application of privileged changes |\n| Quorum coordinator | Approval governance | Orchestration-only identity with no target write credentials | Collect signatures, verify request completeness, dispatch to target adapters and record workflow status | Any target-domain mutation, credential assumption, approval signing or policy change |
| Bootstrap approvers | Approval governance plus affected target domain | Individual credentials under normal quorum policy | Approve exact genesis/bootstrap manifest and initial trust roots | Self-approval; direct anchor write |
| Checkpoint signer | Checkpoint/floor evidence | Checkpoint signing key | Sign canonical checkpoint content | Floor transitions, anchor, audit, roster or trust administration |
| Floor publisher | Checkpoint/floor evidence | Separate floor-publisher key | Sign floor-state transitions and exact candidate binding | Checkpoint signing, anchor, audit, roster or trust administration |
| Action executor / sandbox host | Action execution | Domain-local execution identity; fresh custodian barrier, status index, decision evidence, trusted clock | Enforce current-use validity immediately before consequential effect | Approval issuance, audit mutation, anchor writes, application-controlled bypass |
| Risk owner | Independent accountable role | Authenticated human identity and signed risk decision | Accept explicitly bounded residual risks and approve planning policy | Direct workload signing, evidence mutation or self-approval |
| Incident commander | Independent incident role | Authenticated incident identity | Determine earliest plausible compromise time jointly with risk owner; invoke deny-only containment | Restore privilege, alter evidence, unilaterally rebaseline |
| Evidence collector / detector | Evidence/alerting | Read-only ingestion identity | Receive immutable copies; recompute/compare digests; alert on divergence | Mutate source systems, authorize publication or approve own changes |
| Target-domain change adapter | Each affected target domain | Domain-scoped non-exportable credential; required signed approvals | Apply only changes independently verified for that domain and exact digest | Cross-domain write credentials; approval signing; policy/roster self-change |

The action executor is a seventh operational domain, not an application subcomponent. Risk owner, incident commander and bootstrap approvers are explicit accountable identities; they do not collapse into an administrator role. Checkpoint signer and floor publisher are separate identities and keys.

The authority pin and publication-evidence stores reside in the authority account. The anchor guard item is in the same account and region as the anchor table to permit an atomic DynamoDB transaction, but its state is controlled only by the custodian's narrowly scoped cross-account service role. The authority may condition-check/read the guard item but cannot create, update or delete it. The custodian can condition-check the anchor and atomically change guard state to ABANDONED, but cannot write the anchor. The action executor is in its own account/domain and has no application-assumable role.

No component has cross-domain mutation credentials. The quorum coordinator has no target write credentials. Each target-domain adapter independently verifies signatures, identity distinctness, required domain set, canonical change digest, nonce, expiry and policy version before applying its domain-local change. An independent evidence-domain detector compares the applied change with the approved digest and alerts on any difference. Compromise/unavailability of a target adapter halts governed changes in that domain; only deny-only emergency containment may proceed.

Actual identity policies, resource policies, trust policies, SCPs where applicable, transaction conditions, guard-table permissions and CloudTrail/equivalent evidence must be reviewed. Mocked policy tests are not qualification evidence.



### 9.2 Signing-key trust root and lifecycle

The publication authority must not trust keys merely because the custodian presents them.

- Initial custodian, checkpoint, floor-publisher, approver/roster and producer key fingerprints/identities are provisioned through an out-of-band trust ceremony approved by affected administrative domains.
- Each key class has a distinct owner, inventory, scope, rotation schedule, revocation channel, historical-verification policy and compromise drill. No class inherits trust from another.
- The permitted asymmetric suite is ECDSA P-256 with SHA-256 or RSA-PSS with SHA-256 and a minimum 3072-bit modulus. Hash-chain/content digests use SHA-256 with explicit versioned domain separation. Cross-domain signatures do not use shared HMAC secrets.
- Keys are generated/used in HSM/KMS-backed or equivalently certified non-exportable custody. Signing operations are restricted to dedicated workload identities and audited; administrators cannot silently invoke workload signing identities.
- Every receipt, manifest, barrier, decision, checkpoint-issue receipt, witness and approval identifies signing key and algorithm. Only explicitly authorized algorithms/key IDs are accepted.
- Rotation is overlap-based. New keys are independently authorized before use; old public keys remain available for the retention period of evidence they signed.
- Revocation is submitted directly to the custodian and independently replicated to the authority, action executor and evidence domain. The maximum propagation bound is 60 seconds for action enforcement; stale revocation state suspends affected actions.
- Historical validity uses custodian accepted_at and the then-current roster/policy. Current-use validity uses fresh barrier state and trusted current time. A signer-claimed signing time never overrides these checks.
- Earliest plausible compromise time is determined jointly by the independent incident commander and risk owner, recorded with evidence and custodian-witnessed. Evidence accepted after the last pinned snapshot but before that compromise time is not grandfathered; quarantine and independently reissue it.
- Suspected compromise stops acceptance under the affected key, quarantines affected evidence, preserves forensic material and requires independently approved recovery/reissuance. Old evidence is never silently re-signed as original.
- Break-glass key replacement requires the independent trust ceremony and cannot rely solely on the compromised key.

A documented qualification drill covers normal rotation, overlap, retirement, revocation, compromise, historical verification and recovery for every key class.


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

Append receipts, signed snapshot manifests, barriers, status indexes, publication decisions, intent/completion/abandon/bootstrap/recovery witnesses, checkpoint-issue receipts, snapshot pins, key lifecycle events, governance approvals and role-assumption/write evidence must be retained outside application-writable storage. The custodian witness chain is independently copied to the evidence/alerting domain. Authority-local publication evidence is a cross-check; the latest custodian completion witness is the rollback comparison authority.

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
35. **Decision suppression and ordering:** a decision valid at immutable custodian accepted_at remains historically valid; a revocation accepted after accepted_at but before a fresh current-use barrier blocks subsequent use. Delayed, duplicated, reordered or unavailable revocation state fails closed within the configured propagation bound.
36. **Approver roster genesis and change:** unsigned initial roster, unilateral roster update, unauthorized delegation, expired eligibility, and replayed roster version are rejected; dual-domain signed roster updates are accepted.
37. **Historical/current-use validity:** historical signature, scope, roster and policy eligibility are evaluated at immutable accepted_at; revocation, suspension, withdrawal, roster/delegation/policy changes and expiry are re-evaluated at each fresh request-bound use barrier and trusted effect-time clock. Clock rollback cannot resurrect evidence.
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

### Round-four adversarial tests


59. **Delayed writer after abandon:** pause authority A after intent receipt; custodian B atomically checks prior anchor and changes guard OPEN→ABANDONED; resume A; its transaction condition on guard fails and anchor remains unchanged.
60. **Write wins abandon race:** race anchor transaction against custodian abandon transaction; exactly one wins. If write wins, abandon cannot mark ABANDONED and custodian completes APPLIED. If abandon wins, delayed write fails.
61. **Custodian-only open-intent enforcement:** two authorities concurrently request intents for one store; custodian accepts one OPEN intent and rejects the other, regardless of process-local locks.
62. **Abandoned intent mismatch:** if an ABANDONED intent's proposed digest appears in anchor, raise PUBLICATION_EVIDENCE_MISMATCH, quarantine and alert; never treat it as ordinary success.
63. **Ambiguous abandon:** if anchor is neither exact prior nor proposed, unilateral abandon is rejected; two-domain recovery approval and quarantine are required.
64. **Target-side quorum:** compromise/bypass of coordinator cannot apply a change; each target adapter independently checks required domain signatures and exact digest.
65. **Coordinator privilege:** orchestration identity has no target write privileges; attempted mutation of any target domain is denied.
66. **Digest substitution:** target adapter rejects a change whose applied digest differs from the two signed approvals.
67. **Independent detective control:** evidence-domain detector identifies a target change without matching approved digest and emits an immutable alert.
68. **Deny-only emergency containment:** incident commander can disable/restrict a compromised credential while coordinator is unavailable; privilege grant/restore is denied; event is witnessed/alerted and retrospectively reviewed.
69. **Enforcer barrier age:** action barrier older than the approved bound (never greater than 60 seconds) at effect time blocks action, even if valid when issued.
70. **Enforcer clock:** skew above five seconds, rollback, loss of trusted time or stale revocation feed blocks action; publication's separate barrier cap does not relax action enforcement.
71. **Seven-domain isolation:** each operational domain cannot assume another's administrative role; management/root alone cannot satisfy quorum.
72. **Identity matrix completeness:** executor, risk owner, incident commander, bootstrap approvers, checkpoint signer and separate floor publisher each have distinct identities/permissions and no prohibited privileges.
73. **Chain assignment:** every event class is written only to its designated chain/store under §15.2; no record is omitted or ambiguously dual-counted.
74. **Checkpoint issue sequence:** custodian assigns issue sequence as signed external receipt metadata bound to canonical checkpoint digest; identical content has the same content digest but a new issue receipt; content forks at same checkpoint sequence reject.
75. **Custodian compromise:** simulate custodian fabrication of forward events/barriers/snapshots; evidence-domain copies/recomputation/monitoring detect configured inconsistencies; residual is recorded for risk owner.
76. **Gate approvers:** planning and implementation-start gates cannot pass without required independent role approvals; AI reviewer cannot satisfy human-review requirements.
77. **Risk owner alternate:** quarantine is blocked if neither named risk owner nor formally appointed alternate is available; candidate producer or authority cannot substitute.
78. **Cutover marker:** pre-custodian approvals remain unusable until a custodian-signed, witnessed cutover marker records store, policy/roster version, accepted snapshot, barrier, time and effective transition ID.
79. **Traceability:** findings map to amended body sections; no row points to removed appendix/non-existent section; Markdown table renders as one contiguous table.
80. **Clean normative contract:** no operative rule depends on precedence between amendment appendices; §§16–17 do not exist and all normative rules reside in §§1–15.
81. **Bootstrap quorum:** genesis, initial roster, initial pin, floor and anchor create require quorum from §3.4 and a custodian-witnessed bootstrap record.
82. **Custodian evidence copy:** evidence-domain copies of signed receipts, manifests, barriers, checkpoint-issue receipts and witness records are independently retained and compared to custodian outputs.




### Trusted clock and status-index adversarial tests (planning completion)

83. **Clock source independence:** one authenticated source fails or disagrees; runtime remains healthy only if remaining sources satisfy approved policy; otherwise governed operations fail closed.
84. **Clock rollback/monotonic age:** wall clock rollback, monotonic discontinuity, restart or lost time-health state invalidates outstanding barrier; barrier age cannot be reduced or reset.
85. **Clock uncertainty boundary:** offset/uncertainty at the approved limit is accepted only if policy explicitly allows equality; beyond the limit denies publication/action; telemetry and independent alert emitted.
86. **Signed status-index binding:** wrong store/authority/action/nonce, lifecycle high-water/hash, roster/policy version, decision scope, signer or canonical digest is rejected.
87. **Status-index consistency:** index must cover barrier high-water and be a verified prefix extension; stale cache, fork, rollback, missing revocation event or non-linearizable read denies action.
88. **Revocation timing:** revocation accepted before barrier is reflected and blocks; revocation after barrier is subject to explicit propagation bound and new barrier before any subsequent effect; stale-feed uncertainty denies.
89. **Expiry during queueing:** a decision valid at barrier but expired at effect time is denied using trusted current time.
90. **Index recomputation:** independently computed status index differs from signed index; index is rejected, alert raised and no action occurs.


## 13. Acceptance criteria and sequential gates

F-03-R2 remains open until all production-qualification evidence is accepted. Three sequential gates control:

**Gate 1 — Planning approval.** Approved by the accountable security risk owner and an independent architecture/security reviewer who is not an author or implementer. Requires acceptance of the separately reviewed event-schema change; seven-domain topology and identity matrix; chain-assignment table; per-operation enforcement map; numeric limits, trusted clock and revocation freshness; custodian-compromise residual; and any application-trust residual. Any application-trust risk acceptance required by §8 must be signed before this gate. No implementation evidence is required.

**Gate 2 — Implementation-start approval.** Approved by the accountable security risk owner and a named independent human security reviewer, neither of whom may be the implementation lead. Requires R1–R7 closure in the body; verified fencing design and atomic transaction semantics; target-side quorum with no cross-domain coordinator credentials; complete identity/domain matrix; action-enforcer freshness/clock rules; chain assignment and checkpoint-issue flow; corrected tests and traceability; and conflict-free normative text. This authorizes implementation work only; it does not authorize AWS provisioning, IAM changes, deployment, production migration or production writes.

**Gate 3 — Production qualification.** Requires demonstrated implementation/adversarial tests; direct decision ingress; target-side approval enforcement; independent action execution; guard fencing/race tests; store registry; candidate/floor state machines; key lifecycle; custodian/evidence-domain restore drills; actual account/IAM boundaries; retention; and revocation freshness. A named independent human security reviewer, independent of authors and implementers, must accept the evidence. The risk owner signs all residual-risk decisions. AI review is advisory and cannot satisfy any human-review gate.

Required production criteria also include:
- Sink append, receipts, snapshots, barriers and immutable retention are implemented and qualified.
- Monotonic pinning, prefix extension, freshness, receipt lower bounds and restore/failover protections pass adversarial tests.
- Numeric snapshot-age, suffix, resource and revocation limits are approved and configured.
- Candidate/floor selection, checkpoint signing and exact VersionId binding are qualified.
- Anchor rollback/deletion/restore is detected using the custodian completion witness and evidence-domain copy.
- Key trust, rotation, compromise, revocation, historical verification and break-glass drills pass for every key class.
- Application callers cannot write anchor/guard or nominate arbitrary evidence sources.
- Approval-sensitive operations fail closed during lag, staleness, regression, fork, revocation-feed staleness or reconciliation.
- Actual IAM, retention, restore, key custody and service-boundary qualification passes.

Passing unit tests, documenting intended permissions or obtaining an AI document review does not close the finding.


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


## 15. Review traceability and authoritative record assignment

### 15.1 Review traceability

| Finding | Amended body sections | Required evidence |
|---|---|---|
| B1 — snapshot rollback/freshness/restore | §§5–6, 11–13 | Monotonic pin, prefix extension, receipt barrier, current snapshot suffix, restore non-reuse |
| B2 — candidate/floor authority | §§3, 7, 9, 12–13 | Deterministic selection, exact VersionId, separate checkpoint/floor keys, quarantine |
| B3 — anchor deletion/rollback | §§7, 10–13 | Custodian completion witness, evidence-domain copy, fail-closed restore |
| B4 — administrative separation | §§3, 9, 12–13 | Seven-domain topology, target-side quorum, no shared administrator |
| B5 — key lifecycle | §§8–10, 12–13 | Every key class inventoried, rotated, revoked and drilled |
| B6 — suppression/decision evidence | §§4, 8, 12–13 | Direct signed ingress, current-use checks, signed risk acceptance or independent transition |
| B7 — producer binding | §§4–5, 12–13 | Producer/store/authority in canonical event and signed evidence |
| C1–C7 — round-2 corrections | §§3–10, 12–13 | Bootstrap, direct ingress, witness, candidate, keys, barriers, canonical schema and genesis |
| P1 — historical/current validity | §§5, 8, 12 | Acceptance-time history separated from current-use revocation/expiry |
| P2 — independent enforcement | §§8–9, 12 | Named action executor or signed residual-risk acceptance |
| P3 — trust-domain consistency | §§3, 9–10 | One seven-domain topology and complete identity/permission matrix |
| P4 — pending intent | §§7, 9–12 | Custodian-enforced single OPEN intent and atomic fence/abandon race |
| P5 — gate order | §§13–15 | Three sequential gates with accountable approver roles |
| P6 — superseded wording | §§3–15 | One clean body; no amendment appendices or precedence rules |
| R1 — abandon/delayed-write race | §§7, 9, 12 | Custodian-owned guard, atomic race and stale-writer rejection |
| R2 — quorum privilege concentration | §§3, 9, 12 | Target-side adapters, no coordinator write credentials, independent digest detector |
| R3 — identity/domain completeness | §§3, 9, 12 | Seven domains and complete actor/credential/permission matrix |
| R4 — revocation freshness at effect | §§8–9, 12 | Action barrier ≤60 seconds, trusted executor clock and stale-feed denial |
| R5 — chain assignment/checkpoint issue sequence | §§7, 10, 12, 15.2 | Record-assignment table and custodian-signed external issue receipt |
| R6 — redline/traceability accuracy | §§12, 15 | Tests 35/37 corrected; one contiguous accurate traceability table |
| R7 — custodian trust/gate approvers | §§8, 13, 15 | Custodian-compromise risk acceptance, evidence-domain controls, gate role approvals |
| Trusted clock and barrier-age protocol | §§5.3–5.3.1, 8, 12–13 | Authenticated independent time sources; monotonic barrier age; loss/rollback/uncertainty fail closed |
| Signed status-index protocol and consistency | §§8.1, 12–13 | Signed action-bound index covers barrier high-water; independent verification/recomputation and revocation tests |

### 15.2 Authoritative chain and store assignment (R5)

Every record type has exactly one authoritative write destination. Replicas are evidence copies, not alternate authorities.

| Record type | Authoritative chain/store | Writer / signer | Sequence and verification |
|---|---|---|---|
| Lifecycle events, approvals, denials, grants, revocations, suspensions, withdrawals, roster/delegation/policy changes, cutover marker | Custodian lifecycle chain | Custodian accepts direct signed submissions; approver signs decision payload | Lifecycle sequence; signed receipt; status index bound to sequence/hash |
| Publication intent, completion, abandon, bootstrap, recovery, store retirement/registry, quarantine disposition, compromise-time determination, key lifecycle and cross-domain governance-change evidence | Custodian publication/governance witness chain | Custodian alone appends; source actors sign payloads | Independent witness sequence/hash; excluded from lifecycle suffix |
| Two-person approval signatures and target-domain change result | Custodian governance witness chain | Each human signs; target adapter signs applied result; custodian witnesses | Witness sequence; binds canonical change digest and required domain set |
| Checkpoint content | Checkpoint/floor evidence store | Checkpoint signer | Checkpoint sequence in signed content |
| Checkpoint issue acceptance | Custodian witness chain as signed external receipt metadata | Custodian assigns sequence after validating submission | Per-store issue sequence binds checkpoint digest/signer/store; not embedded in checkpoint bytes |
| Floor proposal and transitions | Checkpoint/floor evidence store; signed transition digest mirrored to custodian witness chain | Separate floor publisher | Floor sequence/state; exact VersionId and intent binding |
| Snapshot manifests, append receipts, barriers and status indexes | Custodian signed artifacts; evidence-domain immutable copy | Custodian | Each artifact binds lifecycle sequence/hash and policy version as applicable |
| Anchor, pin and authority-local publication evidence | Authority account stores | Publication authority writes anchor/pin/evidence; custodian guard permission is separate | Anchor generation; pin high-water; completion cross-checked to custodian witness |
| Intent guard item | Guard table in authority account/region, controlled by custodian | Custodian service role only | Per-store fence token and OPEN/APPLIED/ABANDONED state; authority condition-checks only |
| Independent copies, detector findings and alerts | Evidence/alerting domain | Read-only collector/detector | Immutable receipt/manifest/witness copies and detector-signed alerts |

Lifecycle sequence, publication-witness sequence, checkpoint sequence, checkpoint-issue sequence, floor sequence, anchor generation and fencing token are distinct counters. They must never be conflated or substituted. Witness, registry, governance and quarantine records do not increment lifecycle sequence or affect lifecycle suffix.

### 15.3 Cutover definition

The custodian cutover event is a signed lifecycle-chain marker binding store ID, schema version, initial roster/policy version, initial accepted snapshot ID/high-water/hash, initial pin, direct-ingress endpoint identity, trusted timestamp and effective transition ID. The marker is also referenced by a custodian witness record and independently copied to the evidence domain. Pre-custodian approvals have no receipt and are invalid for new use after this marker; fresh direct-ingress approvals are required. A legacy archive/genesis attestation cannot convert pre-cutover approvals into current authorization.

### 15.4 Gate decision records

Gate 1 and Gate 2 decisions are signed by the roles named in §13 and recorded in the custodian governance witness chain with exact contract commit, evidence digests, conditions, approvers and decision time. Gate 3 records the independent human reviewer's acceptance of implementation/qualification evidence. No gate is satisfied by an AI review.
