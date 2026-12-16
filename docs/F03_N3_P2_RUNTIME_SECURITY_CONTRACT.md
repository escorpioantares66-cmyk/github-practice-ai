# F-03 N3 P2-3/P2-4 Runtime Security Contract

**Status:** Proposed contract; failing tests are the executable acceptance criteria.  
**Target:** Draft PR #68, based on PR #66's current head.  
**Security posture:** Fail closed. No production keys, AWS credentials, or live resources belong in this repository.

## 1. Security boundaries and trust roles

The broker is the sole runtime component authorized to perform intent-table and anchor-table mutations. It owns verification logic and loads only public verification keys. Private signing keys remain outside the broker and are controlled by their respective authorities.

Two independent trust domains are mandatory:

- **Publisher registry:** public keys authorized to sign publisher transition proofs.
- **Custodian registry:** public keys authorized to sign independent custodian witnesses.

The registries are separately configured, separately loaded, and separately governed. A key ID or public-key fingerprint must not be accepted in both roles. A publisher key cannot satisfy the custodian role, and vice versa. Missing, malformed, duplicate, unknown, revoked, expired (if validity bounds are configured), wrong-algorithm, or wrong-role entries reject verification.

The broker must never accept a boolean verification result, caller-supplied verifier callback, or caller-selected trust registry as proof of authenticity.

## 2. Canonical signed transition-proof format

The proof object has exactly these top-level fields:

```json
{
  "schema_version": 2,
  "claims": {
    "action": "commit",
    "authority": "sandbox",
    "store_id": "store-1",
    "intent_id": "intent-1",
    "expected_generation": 4,
    "transition_version": 1,
    "fencing_token": 1,
    "anchor_sha256": "<64 lowercase hex>",
    "proposed_anchor_sha256": "<64 lowercase hex>",
    "issued_at": 1790000000,
    "nonce": "unique-operation-nonce"
  },
  "publisher_signature": {
    "alg": "Ed25519",
    "kid": "publisher-key-2026-01",
    "signature": "<base64url-no-padding>"
  },
  "custodian_signature": {
    "alg": "Ed25519",
    "kid": "custodian-key-2026-01",
    "signature": "<base64url-no-padding>"
  }
}
```

The proof envelope is schema version 2. The `claims` object has exactly the eleven fields shown above. Registry and certificate-scope documents remain schema version 1. The action must be one of `commit`, `fence`, or `abandon`. Claim types are strict: booleans are not integers; IDs follow the existing broker ID grammar; digests are lowercase SHA-256 hex; timestamps are integer Unix seconds; nonce is a non-empty valid ID.

Both signers sign the same canonical claims bytes, but use different domain-separation prefixes:

- Publisher: UTF-8 bytes of `F03-N3-PUBLISHER-TRANSITION-PROOF-V1\n` followed by canonical claims JSON.
- Custodian: UTF-8 bytes of `F03-N3-CUSTODIAN-TRANSITION-WITNESS-V1\n` followed by canonical claims JSON.

Canonical JSON is UTF-8, sorted object keys, compact separators `(',', ':')`, no NaN/Infinity, and no ASCII escaping. Signatures are standard Ed25519 signatures encoded as unpadded base64url. The envelope algorithm must be exactly `Ed25519`; no algorithm negotiation or fallback is allowed.

The broker verifies each signature independently using its corresponding registry. The `kid` must resolve to an active key in the correct registry. The same key material may not be registered under both roles. Both signatures must validate against the identical canonical claims object.

## 3. Freshness, scope, replay, and state binding

The broker and transaction adapter retain the existing proof-age limit (60 seconds by default) and trusted clock requirements. Reject future-issued proofs, expired proofs, malformed nonces, and invalid claims before any mutation.

For every transition, compare all security-relevant claims against durable intent state and the requested operation: action, authority, store, intent, expected generation, transition version, fencing token, expected-anchor digest, and proposed-anchor digest. Authority is copied from the durable intent record; it is not caller-selectable at transition time. Do not treat a valid signature as authorization to change scope.

Replay behavior remains bounded by the existing durable state machine and stored proof identity. A replay is acceptable only where the existing idempotent transition semantics explicitly permit the exact same proof; a different proof or changed claims cannot reuse the operation.

## 4. Trust registry document format

Each registry is a separate UTF-8 JSON document:

```json
{
  "schema_version": 1,
  "role": "publisher",
  "keys": [
    {
      "kid": "publisher-key-2026-01",
      "alg": "Ed25519",
      "public_key": "<base64url-32-byte-public-key>",
      "status": "active"
    }
  ]
}
```

The custodian document uses `"role": "custodian"` and its own independently governed key set. Exact schema validation is required; duplicate JSON object keys, duplicate key IDs, duplicate public-key material within or across roles, invalid base64url, non-32-byte public keys, unknown status values, and role mismatch reject loading. Only `active` keys verify. Revoked keys remain explicitly represented as `"status": "revoked"` and never verify.

Registry content is supplied through broker-owned configuration (for example, separately mounted read-only files or separately managed secret/configuration references). Registry paths and contents must not be accepted from HTTP requests. No private key material is stored in either registry.

## 5. Production startup (P2-3)

There must be one documented production composition path. It must construct, rather than accept arbitrary caller-provided verification callbacks:

1. the publisher registry loader and native Ed25519 publisher verifier;
2. the independently configured custodian registry loader and native Ed25519 custodian verifier;
3. the trusted S3 floor/candidate validator using broker-owned configuration and the required read-only S3 client;
4. the DynamoDB transaction adapter wired to those verifiers;
5. the separately assumed read-only audit verifier role, which executes `verify_sandbox_audit_log_from_s3` against the mounted audit chain, exact S3 checkpoint version, trusted floor, and monotonic anchor before an intent reservation;
6. the broker server with the mandatory certificate-scope registry.

The composition path is `create_production_broker_server_from_config(config=...)`. It takes settings only (no adapter, client or callback) and returns a bound server; the caller runs `serve_forever()`. This is the only supported production entry point. The lower-level `create_broker_server(...)` constructor accepts an arbitrary validator callback and is retained for deterministic tests and controlled internal composition only; direct production use is unsupported. The caller must load the dictionary from broker-owned configuration. Exactly these keys are required: `host`, `port`, `server_cert_file`, `server_key_file`, `client_ca_file`, `publisher_registry_file`, `custodian_registry_file`, `scope_registry_file`, `aws_region`, `anchor_table`, `intent_table`, `checkpoint_bucket`, `checkpoint_key`, `trusted_floor_key`, `store_id`, `max_future_skew_seconds`, `audit_verifier_role_arn`, `audit_verifier_external_id`, `audit_max_age_seconds`, `audit_max_unanchored_suffix`. `SANDBOX_APPROVALS_DIR` must be an absolute path to a read-only mounted directory containing the authoritative `audit.jsonl` file and pre-existing `.audit.lock` file. On Linux, startup resolves the path and checks the most-specific mount entry in `/proc/self/mountinfo` for the per-mount `ro` option; missing/unreadable mount information, no matching mount, or a writable mount fails closed. This is a namespace-level startup guard, not a substitute for read-only container/bind-mount configuration or host-isolation qualification. The verifier role trust policy must name the broker execution role ARN (not the publisher or underlying workload principal), require the verifier-specific external ID, and grant only the three read actions described above. The broker execution role may assume only the exact configured verifier role ARN. To avoid a circular CloudFormation dependency, choose stable `BrokerExecutionRoleName` and `AuditVerifierRoleName` values first; create the verifier-role stack using the predictable broker execution-role ARN, then create the broker-role stack using the verifier-role ARN output.

The scope registry file has this exact shape: `{"schema_version": 1, "certificates": [{"sha256": "<64 hex>", "scopes": [{"authority": "...", "store_id": "..."}]}]}`. Intent records without a stored authority are refused.

Startup must fail before binding/listening if any registry, key, dependency, S3/DynamoDB/STS client, table name, trust-store setting, TLS identity, client CA, scope configuration, verifier role/external ID, audit freshness/suffix policy, or read-only audit-log mount is absent or malformed. Startup must successfully preflight assumption of the verifier role before binding the listener. Every open-intent authorization then assumes the verifier role again for fresh temporary credentials and requires a successful audit-history policy result before reservation; verifier failure or policy rejection produces no mutation. There is no test callback, permissive validator, or environment-free fallback in the production factory. Test-only construction may remain available but must be clearly separate from the production entry point.

## 6. Certificate-to-scope authorization (P2-4)

A client certificate fingerprint authorizes an explicit set of `(authority, store_id)` pairs. A certificate allow-list alone is insufficient.

The scope registry is broker-owned configuration, with exact schema and normalized SHA-256 certificate fingerprints. Each certificate entry contains one or more explicit authority/store pairs. Empty scopes, duplicate entries, malformed fingerprints, unknown fields, and ambiguous mappings reject loading.

Authorization is required on all four lifecycle operations:

- `open`: authorize the authenticated client certificate for the request's authority and store before validation or reservation. Persist the authority and store scope on the durable intent record.
- `commit`, `fence`, `abandon`: authorize the authenticated certificate against the authority and store persisted on the intent record. Do not trust an authority supplied by the caller, proof claims, or a request body to redefine the stored scope.
- Every denial occurs before any transaction/mutation call. Denied operations produce zero mutation calls.
- The mTLS certificate fingerprint must be derived from the authenticated TLS peer certificate, not from a request header or JSON field.

The v1 deployment model is **one broker instance per `(authority, store_id)`**. The configured `store_id` pins the trusted checkpoint validator to one store; v1 does not multiplex multiple stores or authorities through one broker process. Each instance has one broker workload identity, one broker execution role, one separately assumed audit-verifier role, one publisher/custodian registry pair, one certificate-scope registry, and one mTLS listener. Multi-store or shared-broker routing is out of scope for v1 and requires a separate architecture/security review.

## 7. Required adversarial acceptance tests

The test suite must demonstrate:

- valid publisher and custodian Ed25519 signatures over identical claims succeed;
- wrong-role keys, reused key material, unknown/revoked key IDs, malformed registries, duplicate keys, invalid signature encoding, altered claims, and invalid signatures fail closed;
- registry loading fails for absent or malformed configuration;
- production startup fails before listener creation when any trusted dependency or scope registry is absent;
- a certificate mapped to one scope cannot open or transition another scope;
- commit/fence/abandon use the durable stored authority and store scope, not caller-supplied values;
- unauthorized requests produce zero adapter mutation calls;
- no request-supplied certificate identity or registry can override authenticated/configured values;
- existing canonicalization, freshness, fencing, durable replay, and checkpoint validation regressions remain covered;
- raw mTLS HTTP requests containing Transfer-Encoding or duplicate Content-Length are rejected before lifecycle dispatch; a body-reader test rejects truncated bodies.

## 8. Evidence and non-claims

The verifier role template is `infra/monotonic-anchor/publication-intent-audit-verifier-role.yaml`; it grants only exact-object S3 reads and anchor-table `GetItem`, with trust restricted to the broker workload principal plus external ID. The broker's normal transaction-writer credentials are not supplied to the audit verifier.\n\nUnit tests and CI establish code behavior only. They do not prove independent key custody, registry administration separation, workload identity isolation, certificate issuance governance, host/network isolation, or effective AWS permissions. Those remain independent review and deployment-qualification gates.

## 9. HTTP request framing

The broker accepts a single bounded request body framed only by exactly one valid `Content-Length` header. It rejects every `Transfer-Encoding` header, duplicate or comma-combined Content-Length values (even if identical), non-ASCII/non-decimal lengths, zero-length bodies, oversized bodies, and truncated bodies. Framing failures close the connection before JSON parsing or lifecycle dispatch. Chunked transfer coding is not supported. A future reverse proxy/load balancer must preserve this contract and must not normalize ambiguous framing into a different body.

## 10. Audit mount enforcement

The production factory requires `SANDBOX_APPROVALS_DIR`, `audit.jsonl`, and `.audit.lock` each to resolve to Linux mounts whose most-specific mount entries (including any stacked entries at the same path) in `/proc/self/mountinfo` are marked `ro`. Symlinked audit/lock files, missing/unreadable mount metadata, no matching mount, or any writable mount causes startup to fail before binding. The deployment must still declare the volume/bind mount read-only and isolate the broker's mount namespace, process, and host from publisher workloads. The runtime check cannot defend against a privileged host operator or a process able to remount the volume.

This draft contract does not authorize AWS provisioning, IAM changes, live qualification, deployment, or merging.
