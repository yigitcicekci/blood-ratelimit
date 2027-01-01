# Optional bounded exact sliding-window log

The existing `SlidingPolicy` and v3 keys remain an approximate weighted
two-bucket counter. The exact option is deliberately more expensive and is
intended for small budgets where an exact rolling total matters more than
constant-size state. Exactness means exact whole-unit membership in
`(Redis_NOW_ms - window_ms, Redis_NOW_ms]` on this authoritative datastore;
it does not imply durable or globally consistent accounting across data loss,
failover, clock failure or multiple writers outside this library.

```blood
let policy = blood_ratelimit.ExactSlidingPolicy { limit: 50, window_ms: 60_000 }
let decision = blood_ratelimit.consume_exact_sliding(mut client, trusted_scope, opaque_actor, policy, 3)?
if !decision.allowed {
    // Ordinary denial; retry_after_ms is informational and not a reservation.
}
let snapshot = blood_ratelimit.peek_exact_sliding(mut client, trusted_scope, opaque_actor, policy, 3)?
// Trusted, separately authorized operator only:
let outcome = blood_ratelimit.reset_exact_sliding(mut admin_client, trusted_scope, opaque_actor, policy)?
```

- Limit: 1–1,024 whole units. Window: 1–86,400,000 milliseconds.
  Weight: 1–limit. Scope and identity use the unchanged bounded opaque
  identity rules (1–64 and 1–128 UTF-8 bytes).
- `consume_exact_sliding` returns the existing `QuotaDecision`; the
  read-only `peek_exact_sliding` returns `BudgetDecision` without modifying
  state or expiry. A normal denial also never modifies state or expiry.
- An event at precisely the open left edge no longer contributes. The right
  edge includes new requests at the current millisecond. Equal-millisecond
  admitted events merge their weights; there is no per-request identity stored.
- Remaining is actual post-admission or inspected/denied quota. Reset is time
  until the newest live admission expires, zero when empty. Retry on denial
  is time until enough cumulative oldest weight expires (strictly positive);
  new admissions or datastore clock changes can affect later calls.
- The API is intentionally **standalone**. It is not a member of
  `BudgetPolicy` or the multi-budget atomic API. Do not separately debit
  exact and other policies and call that an all-or-nothing decision.
- The optional `cluster_slot_exact_sliding` helper computes the exact key's
  Redis Cluster slot. Establish a trusted, authenticated, certificate-verified
  direct client for that slot independently. No automatic redirection, routing,
  connection replacement, or failover guarantees.

## Storage and capacity

One string key per budget:
`blood-rl:v5:exact-sliding:<scope_utf8_bytes>:<scope>:<limit>:<window_ms>:<identity>`.
Value: canonical unsigned decimal `timestamp_ms:weight;` entries, strictly
increasing timestamps, no leading zeros, weights >0. There are at most limit
entries and at most limit × 22 (22,528 at the upper bound) encoded bytes.
The sum across the stored entries is at most limit. All stored events were
live relative to the last known successful admission, although some may
be logically expired at the next request or inspection. State expires at
`newest_timestamp_ms + window_ms`; TTL is never refreshed on denial/peek.
The script checks TTL against the newest event (one-millisecond backend rounding
tolerance), canonical bounded stored values, monotonic timestamps, impossible
history and future timestamps. Detectable corruption returns InvalidState;
terminal Redis errors (including wrong key type) return Unavailable.

One library-owned EVALSHA script uses Redis TIME, STRLEN (bounded before GET),
GET, PTTL, and a single SET PX when admitting. The read-only form uses
EVALSHA_RO/EVAL_RO. An actual NOSCRIPT may invoke the corresponding EVAL once;
no ambiguous write is automatically repeated. Per-request CPU, temporary
working state and successful-write bytes scale with the number of live or
retained entries, O(limit), not a constant-size approximation. The parser is
bounded before loading state; memory per identity is still not the total
datastore footprint. Bound active identities, use noeviction, and measure
representative worst-case workload and memory before enabling. A TTL does not
bound identity cardinality.

Grant only the specific Redis command/key permissions required by each
client. Exact admission needs EVALSHA/EVAL, TIME, STRLEN, GET, PTTL, SET;
read-only inspection needs EVALSHA_RO/EVAL_RO, TIME, STRLEN, GET, PTTL,
not mutation permission. Reset requires separately authorized exact DEL.
An ambiguous reset must not be replayed, since subsequent admissions could
recreate the key before a second deletion.

## Deployment and verification

No v1–v4 keys, APIs, script digests or TTL behavior are changed. Switching
a previously active approximate/fixed budget to exact selects a **new** key
family and can reopen quota; never silently switch a live budget. Use a
deliberate cutover/wait-out or migration design, keep older clients off a
new-only admission path and coordinate rollout/rollback (older binaries
cannot enforce the v5 algorithm). Loss of a key is indistinguishable from a
legitimate expired budget; noeviction, persistence, recovery and fail-closed
topology policies still apply.

Tests use disposable actual Redis and Valkey servers: weighted and exact
left-boundary examples, model comparison against real Redis time, same-ms
coalescing, independent native contending callers, key semantics and bounded
state, malformed/future/invalid TTL, read-only ACL, precise reset, cold/warm
script paths and lost committed responses. Synthetic loopback tests are not a
production capacity guarantee. See the existing [operations guide](OPERATIONS.md).
