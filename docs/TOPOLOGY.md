# Explicit topology compatibility

Blood 0.0.30's pinned Redis package is a single-connection client. This library does not implement generic Cluster routing or a Sentinel failover client. It exposes slot-validation and trusted discovery helpers so an application can select its own authenticated, verified connection, retaining fail-closed behavior and no replay on ambiguous responses.

## Cluster (same-slot, caller routed)

Existing quota keys do not change. A trusted application can place related scopes under the same Redis hash tag, for example `{tenant}:api` and `{tenant}:organization`. Derive tenant identifiers in your authorization layer; never copy a client-controlled hash tag into a privileged shared budget.

```blood
let budgets = [
    blood_ratelimit.Budget {
        scope: "{tenant}:api", identity: opaque_actor,
        policy: .Fixed(blood_ratelimit.FixedPolicy { limit: 10, window_ms: 60_000 }), weight: 1
    },
    blood_ratelimit.Budget {
        scope: "{tenant}:organization", identity: opaque_tenant,
        policy: .Sliding(blood_ratelimit.SlidingPolicy { limit: 100, window_ms: 60_000 }), weight: 1
    }
]
let slot = blood_ratelimit.cluster_slot_all(budgets)?
// Application selects its trusted, verified direct connection for slot.
let result = blood_ratelimit.consume_all_cluster(mut node_client, budgets)?
```

- `cluster_slot(budget)` and `cluster_slot_all(budgets)` are pure calculations over exact validated existing key bytes, using Redis CRC16-XMODEM and its first-brace hash-tag rule. `cluster_slot_all` rejects duplicate/cross-slot budgets locally as InvalidPolicy; no I/O.
- `consume_all_cluster` and `peek_all_cluster` check the slot before invoking the atomic transition. Peek is not permission to execute the protected action.
- `cluster_slot_dynamic(scope, policy_id, identity)` verifies the dynamic policy and per-actor counter keys colocate on one slot. Use the existing dynamic API against the chosen primary; same-slot is necessary, not a permission to connect.
- The caller owns a topology map derived from trusted configuration/discovery and keeps connections authenticated and certificate/hostname verified. Use database 0 for Cluster. A wrong owner, resharding MOVED/ASK or other server error returns Unavailable. Do not automatically connect to a redirected address or replay any ambiguous mutation. Resolve before the next independent operation. A cross-slot combined operation cannot be emulated by independently debiting keys without losing atomicity.
- Do not silently insert tags into legacy scopes; that changes stored keys. Plan tagged scope migrations explicitly.

[Redis Cluster same-slot requirements](https://redis.io/docs/latest/manual/scaling/). No cross-slot transaction or automatic failover guarantee.

## Sentinel (trusted candidate, caller owned)

```blood
let trusted_endpoints = [
    blood_ratelimit.SentinelEndpoint { host: "db-a.example", port: 6379 },
    blood_ratelimit.SentinelEndpoint { host: "db-b.example", port: 6379 }
]
let candidate = blood_ratelimit.discover_sentinel_primary(mut sentinel_client, "quota-prod", trusted_endpoints)?
// Match candidate against your own node-to-TLS identity mapping and open a
// separately authenticated, verified direct connection for that exact endpoint.
blood_ratelimit.observe_primary(mut node_client)?
```

Read-only discovery uses an established authenticated Sentinel connection. Its response must match 1–16 exact trusted endpoint pairs supplied by the caller; conservative DNS/IPv4 spellings only, not IPv6, URI forms, control characters, or aliases. Names are bounded ASCII. Invalid caller configuration returns InvalidPolicy; unknown, malformed or unallowlisted response returns InvalidState; command/transport failures return Unavailable. No host resolution or automatic connection, no credentials from a reply. Restrict Sentinel credentials to the discovery subcommand; use independently authorized datastore clients.

`observe_primary` requires a valid ROLE master reply (bounded replica metadata) on a direct node connection at that instant. It is not quorum, fencing or a write guarantee. Application owns readiness and connection lifecycle. Fail closed on uncertainty; never replay an ambiguous operation or fall back to an old primary. Policy and quota loss or backup rollback is an operational event requiring reconciliation.

The fixture deliberately shuts down its owned primary after quota replication is observed, checks trusted discovery and ROLE on the newly promoted replica and verifies the prior observed quota plus one subsequent admission, including cold script cache. It does not prove unreplicated writes survive, lossless failover, partition safety or production guarantees.

## Bounded load verification

A standalone native soak uses four independent clients against a fresh owned loopback datastore. A 120-second test per backend verifies one warmed EVALSHA per call, exact 1,000 mixed fixed/rate/sliding admissions, stored counters/TTL and zero evictions. It samples native call latency rather than process startup. Figures from synthetic fixtures are not production SLAs or cross-language performance benchmarks.
