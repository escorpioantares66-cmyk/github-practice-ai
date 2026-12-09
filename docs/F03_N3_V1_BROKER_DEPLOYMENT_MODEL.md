# F-03 N3 v1 Broker Deployment Model

**Status:** v1 deployment contract; no infrastructure has been provisioned or changed.

## 1. Topology decision

v1 uses **one broker workload per `(authority, store_id)`**. A broker process is pinned to exactly one configured `store_id`; it does not multiplex stores or authorities. A deployment needing another store uses a separately configured broker workload, workload identity, execution role, certificate-scope registry, and publisher/custodian registry pair. Multi-store routing is out of scope and requires a separate architecture/security review.

The publisher has read-only DynamoDB access and calls the broker over a private network path using a dedicated mTLS client certificate. The broker alone receives its transaction-writer workload identity and owns the fixed lifecycle transaction adapter.

## 2. Supported production entry point

The only supported production composition path is:

```python
from stage2_sdk_ai.publication_intent_security import (
    create_production_broker_server_from_config,
)

server = create_production_broker_server_from_config(
    config=load_broker_owned_configuration()
)
try:
    server.serve_forever()
finally:
    server.server_close()
```

`load_broker_owned_configuration()` represents the deployment's protected configuration loader; it is not a repository API or environment-variable fallback.

The factory accepts settings only. It loads separate publisher/custodian public-key registries and the certificate-scope registry, constructs the native Ed25519 verifier, creates broker-owned AWS clients and the transaction adapter, builds the trusted-floor/candidate validator, preflights the audit-verifier role, validates the audit mount, and binds only after successful validation.

The lower-level `create_broker_server(...)` constructor accepts an arbitrary validator callback. It is retained for deterministic tests and controlled internal composition only. Direct production use is unsupported because a permissive callback could bypass production audit/floor composition. Production launchers must not call it directly.

## 3. Identity and credential boundaries

| Workload | Identity/capability | Must not receive |
|---|---|---|
| Publisher | Read-only DynamoDB identity; dedicated mTLS client certificate/private key | Broker role credentials, audit-verifier credentials, publisher/custodian private signing keys |
| Broker | Dedicated short-lived workload identity and broker execution role; fixed lifecycle API | Publisher/custodian private signing keys; bootstrap authority |
| Audit verifier | Separately assumed read-only role with external ID; exact S3 floor/checkpoint reads and anchor GetItem | Broker transaction-writer credentials or mutation permissions |
| Bootstrapper | Separately governed bootstrap principal, used only for genesis/recovery | Runtime publisher/broker credentials |

Publisher and custodian private signing keys remain independently governed outside the broker. The broker loads only public verification keys. The audit verifier is assumed separately for each audit-history check; broker transaction-writer credentials are not passed into its S3/DynamoDB clients.

## 4. Network, mount, and process controls

- Keep the listener private; admit only the intended publisher workload path through deployment network controls. Network placement does not replace mTLS and certificate fingerprint pinning.
- Run publisher and broker as separate workloads with separate process, filesystem, secret, metadata-service, and workload-identity boundaries. A shared privileged host or shared secret mount invalidates the isolation claim.
- Mount `SANDBOX_APPROVALS_DIR` read-only in the broker's mount namespace. It must contain the authoritative `audit.jsonl` and pre-existing `.audit.lock`.
- Startup checks the most-specific Linux mount entry in `/proc/self/mountinfo` for the `ro` mount option for the directory and both audit files; it rejects symlinked files and fails closed if mount information is unavailable or any relevant mount is writable. This is defense in depth; deployment-level read-only volume configuration and host/mount-namespace isolation remain mandatory.
- Apply bounded connection workers and handshake/request timeouts. Apply deployment-level CPU, memory, connection, and network rate limits.
- Keep TLS identities, public-key registries, scope registry, broker settings, and verifier-role external ID in workload-specific protected configuration. Never put secrets or private keys in the repository.

## 5. Configuration and startup invariants

The factory requires the exact settings defined by `_PRODUCTION_SETTINGS` in `publication_intent_security.py`, plus `SANDBOX_APPROVALS_DIR`. The broker configuration pins one `store_id`, anchor/intent tables, checkpoint bucket/object keys, verifier role ARN/external ID, audit freshness/suffix limits, TLS identity, both proof registries, and the certificate-scope registry.

Startup fails before binding if a setting, registry, key, TLS identity, AWS client, verifier-role assumption, audit file, lock file, or read-only mount check is missing or invalid. The publisher certificate must be explicitly scoped to the configured `(authority, store_id)` pair. All lifecycle operations authorize against that exact scope.

## 6. Non-goals and qualification boundary

This model does not establish effective IAM permissions, deployed role trust, actual workload/host isolation, private-network reachability, independent key custody, or real DynamoDB transaction semantics. Those require separately authorized Q1–Q4 qualification. No AWS provisioning, IAM attachment/change, credential operation, bootstrap, deployment, live testing, or production enablement is authorized by this document.
