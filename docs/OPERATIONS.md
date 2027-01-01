# Operations and security boundaries

Blood 0.0.30 is pre-alpha and its TLS bindings have not been independently
audited. This library is experimental and is not a production SLA or an
exactly-once, globally consistent quota authority. A green fixture does not
remove upstream or datastore constraints.

## Configure the authoritative datastore

- Use dedicated or explicitly isolated Redis/Valkey capacity with
  `maxmemory-policy noeviction`; never treat quota/policy keys as expendable
  cache. Set a measured maxmemory budget with capacity headroom and alert before
  reaching it; configure persistence, backups and recovery objectives with the
  operator. The library does not manage Redis configuration or backups.
- Bound caller-controlled admission surfaces *before* passing identifiers to
  the library. TTL bounds retention but does not bound the total number of
  distinct live identities. Derive authenticated, canonical tenant scopes and
  opaque identities as described in [API contract](API_CONTRACT.md); reject
  unknown arbitrary tenant IDs or account creation floods at the application
  edge. Partition environments; use a dedicated database/server or trusted
  distinct scopes. An attacker able to create unbounded valid identities can
  exhaust memory even under a small per-key limit.
- Measure live key counts and `used_memory`, peak RSS, memory headroom,
  `evicted_keys`, server errors/OOM/rejected calls, admission/denial/error rates
  and p95/p99, Redis availability and policy integrity. Estimate capacity using
  real key lengths, policies, request patterns and expected active identities,
  not just the size of a few hot keys. Metrics use a closed set of six labels;
  do not put actor identifiers, secrets or raw Redis errors into logs or metrics.
- Use distinct runtime/read-only/operator credentials over authenticated,
  hostname-verifying TLS with trusted roots and bounded connection/read/write
  timeouts. For a dedicated Sentinel discovery connection configure appropriate
  upstream RESP decoder limits as well; topology-specific shape limits apply
  after decoding. No insecure transport fallback. The app owns connection
  pooling, DNS, deadlines and cancellation. Upstream service timeout limits are
  not an overall request deadline.

## Least privilege and write failures

Validate trust/authorization for scope, identity, policy and administrative
intent independently of the library. Restrict command/key ACLs to specific
purpose and tenant. Admission uses EVALSHA and EVAL only on a genuine NOSCRIPT,
with GET/PTTL/TIME and SET/INCRBY; read-only inspection uses EVALSHA_RO and
EVAL_RO with read permissions, not mutation permission. Dynamic policy
configuration and exact DEL reset require separate administrator permissions.
Use selectors and escaped ACL patterns as in
[dynamic policy privileges](DYNAMIC.md#state-ownership-and-privileges) and
[static reset](RESET.md). No SCAN/KEYS, FLUSH, CONFIG, or broad administrator
permissions are needed by the runtime.

A normal quota denial does not write. An oversized/invalid policy or
indeterminable admission fails closed. Never automatically replay a mutating
operation after a timeout, disconnect, protocol error, OOM or other ambiguous
failure. Single-script multi-budget admission is atomic against interleaved
calls and predictable ACL errors are preflighted, but an unexpected Redis
runtime write failure can partially charge budgets: Lua does not roll back
previous writes. Fail the protected action, investigate/reconcile, and do not
blindly refund or delete counters. Operator reset is also a mutation whose
reply can be lost; retrying it may delete new legitimate quota.

The upgrade fixture deliberately places an owned server into noeviction OOM
after seeding valid state, checks an attempted fresh admission fails without
script replay or eviction, then restores memory and verifies a subsequent
independent request succeeds. It does not prove that all write-failure
positions are lossless.

## Outage, failover, restore

1. On unexpected unavailable/error rates, state loss, eviction, rollback or an
   untrusted topology transition, stop protected requests (fail closed), stop
   automated quota state changes, and alert an operator. Do not grant access
   through a local counter or fail-open fallback.
2. Verify authenticated primary identity and known-valid datastore state.
   Topology discovery/ROLE is point-in-time observation, not fencing. A MOVED,
   ASK, transport failure or ambiguous script outcome is terminal for that
   attempt. Do not direct a client to an untrusted endpoint or retry the same
   uncertain charge. Establish trusted routing for subsequent attempts.
3. Assess persistence, replication and any potentially lost or partial charges.
   Ordinary Redis asynchronous replication and failover can lose acknowledged
   writes; WAIT does not make Redis strongly consistent. Existing missing static
   or dynamic-counter state cannot reveal whether it expired legitimately or
   was lost. Missing/malformed dynamic policies are distinct failures, not
   invitations to recreate them automatically.
4. Restore/reconcile state with a deliberate recovery policy. If you cannot
   demonstrate continuity of previously charged budgets, keep affected
   admission unavailable until an operator establishes acceptable new quota
   windows/reconciles durable usage. Revision does not defend against restoring
   a stale but otherwise valid policy record. Do not use reset as general outage
   recovery; it can create headroom and requires explicit authorization.
5. Resume admissions on a trusted verified client only after recovery checks
   succeed. Observe failures and counts. Document what continuity is and is not
   known.

The [persistence and reconnect evidence](RECOVERY.md) exercises real v1–v4
state on an owned AOF-backed process, a permanently stale client, a read-only
replica, a committed write whose reply times out, and an intentionally restored
older AOF snapshot. An owned replication relay is severed; after manual
promotion and persisted old-primary restart, both nodes report ROLE master
yet expose divergent prior charges. ROLE alone is not fencing. It verifies controlled native restart and later independent
requests, not lossless storage, host/power-failure durability or fencing.
A correctly formed older policy/counter can look valid, and a lost static
quota can look fresh. Follow the documented caller-owned connection lifecycle
and reconciliation policy rather than automatically retrying or reopening
admission after rollback.

This procedure intentionally does not automate loss detection or cross-primary
coordination. If the use case requires an absolute never-exceed cap across
failovers/restore, use a datastore and admission protocol that actually provides
that stronger consistency contract; do not make that claim about this library.

[Redis eviction policies](https://redis.io/docs/latest/reference/eviction/) ·
[Redis replication documentation](https://redis.io/docs/latest/operate/oss_and_stack/management/replication/) ·
[Redis WAIT](https://redis.io/docs/latest/commands/wait/) ·
[Blood security status](https://github.com/anomalyco/blood/security)
