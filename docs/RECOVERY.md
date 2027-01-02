# Persistence, reconnect and recovery evidence

This is an experimental library, not a durable admission or exactly-once
service. Redis/Valkey is the only quota authority. The application and
operator own persistence, trusted endpoint selection, connection lifecycle,
readiness, backups and outage reconciliation. Follow [operations](OPERATIONS.md)
and [topology](TOPOLOGY.md); these tests do not certify production use.

## Owned native fixture

With a pinned Blood native toolchain and owned test Redis/Valkey executables:

```sh
blood build load_probe.recovery.main --release -o build/recovery-probe --frozen
python3 tests/integration/recovery-integration.py --backend "$REDIS_SERVER" \
  --cli "$REDIS_CLI" --binary "$PWD/build/recovery-probe"
```

The script creates dedicated randomly authenticated loopback-only processes
and temporary directories. It never connects to an existing service or
reads real customer data. Only synthetic keys and credentials are used. The
probe requires a loopback hostname, fixture-format random credentials and
bounded timeouts, and verifies the process ID before running its operations.

1. A native client seeds actual v1 fixed, v2 continuous, v3 sliding and v4
   dynamic policy/counter bytes with TTLs and revisions. With AOF enabled,
   appendfsync `always`, no eviction, and an acknowledged write, the owned
   Redis process is killed and restarted from its real persisted files.
   The older stopped-process AOF files are copied into a temporary snapshot.
   The test checks exact values, unchanged policy persistence/revision and
   exact absolute expiry deadlines (PEXPIRETIME), not merely nonextended
   remaining TTLs. AOF durability under a controlled process death on
   the test filesystem is not power-loss or host-failure durability.
2. A previously connected native Client object remains open across the
   process restart. Its next call returns Unavailable and marks the Client
   closed; another call on the same object fails locally, without sending
   a script to the new server. A fresh trusted connection for a *different*
   request honors the existing count and dynamic revision. Script cache is
   cold after the restart; the fixture counts only one EVALSHA and, on
   genuine NOSCRIPT, one permitted EVAL per initially cold script. Warm
   inspection is read-only and does not mutate prior rate/sliding bytes.
3. More real native debits, policy revisions and new keys are persisted.
   The fixture shuts down and deliberately rolls back the data directory to
   the older authentic AOF copy. The library can read the valid older
   revision and counter, but **cannot infer** that a newer state once
   existed. A missing static quota appears fresh; a missing dynamic policy
   returns InvalidState and is not recreated. This is a limitation test,
   not an automated recovery recipe. Missing static state would also be
   indistinguishable from eviction/loss or legitimate expiry.
4. A separate owned read-only replica replicates fixture state. Native ROLE
   validation rejects it and a direct mutation returns Unavailable without
   routing/replay or changing either node's counters. A replica may answer
   a read and still be stale; it is not a quota authorization authority.
   Its real replication traffic traverses an owned loopback byte relay. The
   fixture cuts that stream, rejects reconnects and verifies both nodes
   report isolation. A further native debit is acknowledged on the old
   primary but the isolated replica retains older quota. The fixture manually
   stops the isolated old primary, promotes the owned replica with REPLICAOF
   NO ONE, then restarts the old primary from its own separately persisted
   AOF. Separate native clients reconnect and observe ROLE
   master on **both** nodes, yet their read-only snapshots show divergent
   counts (5 old-primary versus 2 promoted-node). No admission is attempted
   on the stale promoted node. This is an explicitly controlled manual
   promotion, not the separate Sentinel fixture or automatic failover
   orchestration. It demonstrates that unreplicated charges need not reach
   a promoted node and that ROLE alone is not fencing. Never infer that the
   library can detect these stale valid counters or automatically fall back
   to the old primary.
5. A loopback relay forwards a real successful script write to the actual
   datastore, then withholds the response beyond the native read timeout.
   The client closes and the same object cannot dispatch a second charge;
   stored count shows the ambiguous write actually happened. A newly
   established trusted connection for a different request shares that
   count and the exact original expiry deadline. The relay holds the socket
   open until the native caller finishes and all bounded relay handlers are
   joined before verifying observed commands. The fixture also connects to
   the trusted loopback DNS name
   `localhost`. This does not test arbitrary external DNS.

Use the exact Redis and Valkey releases and Blood revision in CI for evidence;
do not infer managed-service, arbitrary platform, restart durability or
partition correctness from loopback tests. Existing [topology](TOPOLOGY.md)
tests are the evidence for same-slot routing, wrong-owner response and
controlled Sentinel promotion, not generic MOVED/ASK reshard handling,
replica fencing or preservation of unreplicated writes.

## Safe caller-owned connection lifecycle

The pinned [Blood Redis client](https://github.com/anomalyco/blood/tree/v0.0.30/pkg/redis)
has synchronous command I/O and one connection per Client. It does not
provide automatic reconnect, redirect routing or a quota-specific pool.
Use a dedicated client (or exclusive lease from a bounded caller-owned
pool) per in-flight operation, not concurrent sharing. Do not mix
other pipeline, Pub/Sub or transaction state into a quota client. Runtime
keys must belong to the trusted primary/slot authority.

Prefer `connect_verified` with explicit CA roots and a trusted endpoint
identity. It rejects disabled TLS and requires each connect/read/write
timeout in 1–60,000 ms. The pinned upstream TLS adapter supports TLS 1.3,
not TLS 1.2 or client-certificate mTLS, and the Blood wrapper is unaudited.
Follow the [security policy](../SECURITY.md); a TLS fixture is not an audit.
The plain loopback recovery test above uses isolated synthetic credentials,
not real transport security. Never fall back to plaintext.

Upstream connection setup computes a monotonic deadline shared across
TCP address attempts and startup TLS/Redis handshake. However its
`std.sys.Dns.resolve(host)` call has no explicit deadline parameter: an
external DNS lookup is not itself guaranteed to return within the connect
timeout. Bound resolver access/caller work separately; use trusted
certificate identities, not unverified response-provided addresses.
Read/write budgets are individual transport deadlines, not a single
end-to-end API request deadline. A zero upstream timeout can mean unbounded
work; supply positive, bounded values deliberately. An application-level
deadline or cancellation must not turn an uncertain write into a retry.

The following is a caller-side policy, **not a new library API**:

- Bound admission concurrency, pool size and acquisition wait; reject
  overload rather than creating unbounded connections.
- Establish and authenticate a trusted direct primary connection, using
  trusted routing and endpoint identity. Use separate read-only/operator
  credentials and clients. Check readiness/known state before reopening
  after any failure. Never use a topology reply as an instruction to connect.
- Lease one healthy client exclusively, outside any MULTI or pipeline.
  Execute the protected operation exactly once through the library. Treat
  normal quota denial as a denial, typed error as unavailable, and never
  execute the protected action on either failure.
- Release a known healthy client when its single operation completes.
  On I/O, timeout, protocol error, ambiguous mutation or uncertain topology,
  discard/close that client rather than returning it to the pool. The
  upstream client closes after framing/I/O failure; it may remain open after
  a Redis server error, but reestablish trusted readiness on topology/state
  errors before any new admission. Do not infer that an ambiguous write
  was not applied. Do not retry a current request on another connection,
  issue a blind refund, or fallback to local quota.
- Reconnect with bounded backoff for a *later independent request* only,
  against a trusted endpoint, after capacity and readiness checks.
  Circuit breaking/health checks may limit repeated unsuccessful attempts;
  they must not allow access while the authoritative quota is unavailable.
- Sentinel discovery and ROLE are point-in-time observations with
  caller-owned endpoint allowlists; they do not fence an isolated old primary.
  MOVED/ASK and wrong-node errors terminate that attempt. Resolve trusted
  ownership before later operations; cross-slot admission cannot be
  emulated by independent writes. Avoid routing quota peeks to stale replicas.

## When persistent state was lost or rolled back

Configure Redis persistence and backups to a measured acceptable durability
objective. AOF and noeviction are not a proof of continuity: replication
can lose acknowledged writes, a backup can be older, an operator can delete
state, and ordinary expiry can be indistinguishable from lost quota state.

If state loss or rollback is suspected, stop admissions and automated
mutation, keep affected routes fail-closed and alert an operator. Verify
datastore identity, authoritative primary, persistence/recovery evidence,
policy revision and continuity of charged state. A valid old counter or
revision may not be recognizable as stale by this library. Missing dynamic
policy configuration must not be silently recreated. Do not trust a fresh
static counter to imply the identity had no prior charges. Reconcile against
an independently trusted usage/recovery record if required; otherwise
deliberately establish acceptable new quota windows under operator
authorization before resuming. If the use case requires lossless, strict,
global quota across partitions, process or host failures, choose an
admission datastore/protocol with an appropriate stronger consistency
guarantee.

References: [Redis persistence](https://redis.io/docs/latest/operate/oss_and_stack/management/persistence/),
[replication safety](https://redis.io/docs/latest/operate/oss_and_stack/management/replication/),
and the pinned [Blood client limitations](https://github.com/anomalyco/blood/tree/v0.0.30/pkg/redis).
