# PR #66 P2 N1 remediation — per-connection TLS handshake isolation

**Finding:** P2 N1 — a peer that opened a TCP connection but sent no TLS ClientHello could block the broker's single accept loop and prevent legitimate lifecycle requests, including `fence` and `abandon`, from being accepted.

**Remediation branch:** `security/f03-n3-p2-tls-handshake-isolation`  
**Implementation baseline:** `92191e610d152e80b2b36b5391cc18444daf3a95`

## Change

- The broker no longer wraps the listening socket in TLS.
- The listening socket accepts plain TCP connections and delegates each accepted connection to the existing `ThreadingHTTPServer` worker.
- The handler wraps the accepted socket in the configured server TLS context with `do_handshake_on_connect=False`.
- The worker applies the per-connection socket timeout before calling `do_handshake()`.
- The HTTP streams are initialized only after a successful handshake.
- A stalled or incomplete TLS handshake therefore occupies only its own request worker and times out; it no longer serializes the accept loop.

The client-certificate CA validation, SHA-256 fingerprint allow-list, TLS 1.2 minimum, request schemas, routes, and adapter dispatch are unchanged.

## Regression test

`test_idle_tcp_connection_does_not_block_tls_broker_accept_loop` opens a raw TCP connection and sends no TLS ClientHello, then makes a legitimate pinned-client `fence` request. The request must succeed while the idle peer remains connected.

The existing TLS configuration test now inspects the server's TLS context rather than expecting the listening socket itself to be an `SSLSocket`.

## Security and operational limits

- This addresses the reproduced single-accept-loop availability failure.
- The idle peer is bounded by the per-connection handshake timeout.
- This does not replace deployment network restrictions, rate limiting, connection quotas, or resource monitoring.
- No AWS resources, IAM policies, credentials, deployments, or live DynamoDB state are changed.
- No merge is authorized by this remediation.

## Required verification

Run the focused broker tests and the full PR CI against the exact remediation head. An independent reviewer must verify the socket lifecycle, timeout behavior, and regression test before P2 N1 is closed.
