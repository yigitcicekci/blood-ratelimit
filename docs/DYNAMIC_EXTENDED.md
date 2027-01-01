# Revisioned dynamic rate and sliding policies (v7 state)

The original [dynamic fixed-window API](DYNAMIC.md) and static policies remain
unchanged. Extended policies have their own stable v7 keys and must be managed
by trusted callers. This feature does not turn dynamic policies into static
multi-budget participants, add automatic Cluster routing or guarantee durable
global quota continuity after datastore state loss.

## Authorize configuration and consume

```blood
let initial = blood_ratelimit.ExtendedPolicy.Rate(
    blood_ratelimit.RatePolicy { tokens: 1, period_ms: 1000, burst: 10 }
)
let created = blood_ratelimit.configure_dynamic_extended(mut admin_client, scope, "api", 0, initial)?
let active = blood_ratelimit.get_dynamic_extended_policy(mut runtime_client, scope, "api")?
let decision = blood_ratelimit.consume_dynamic_extended(mut runtime_client, scope, "api", actor, 3)?
let inspection = blood_ratelimit.peek_dynamic_extended(mut runtime_client, scope, "api", actor, 1)?
```

`ExtendedPolicy` accepts `.Rate(RatePolicy)` or `.Sliding(SlidingPolicy)`.
`DynamicExtendedPolicy` contains the exact active policy and revision. The
configuration result is `ExtendedPolicyUpdate.Applied(DynamicExtendedPolicy)`
or `.Conflict`. Revision zero is create-only; otherwise an update must match
the current revision. Revision increments even for a numerically unchanged
configuration. Bounds: revisions 1–1,000,000,000, rate tokens/burst and sliding
limits 1–1,000,000, positive periods within static rate/sliding bounds. Whole
weight must fit current policy; an impossible weight is `InvalidPolicy`,
not a finite-duration quota denial. A valid weight which does not fit available
quota is an ordinary denial. `peek_dynamic_extended` never charges, creates or
extends an actor counter and does not authorize admission.

### Continuous rate (GCRA-equivalent integer debt)

Change **burst** by CAS. Tokens replenished per period and period duration are
immutable. Example:

```blood
let next = blood_ratelimit.ExtendedPolicy.Rate(
    blood_ratelimit.RatePolicy { tokens: 1, period_ms: 1000, burst: 4 }
)
let changed = blood_ratelimit.configure_dynamic_extended(mut admin_client, scope, "api", active.revision, next)?
```

A smaller burst never clamps, refunds or drops existing debt. Compute refill
using Redis TIME and the same immutable rate, even if the actor missed multiple
intermediate revisions. The debt may exceed the new capacity; remaining is
clamped to zero and admission stays denied until the requested whole weight
fits. Raising burst adds headroom against the same outstanding debt. Each
admitted token stores debt in units of the immutable period; debt decreases
by immutable rate units per millisecond. `reset_ms` is time until the debt
fully decays (possibly longer than the *new* burst refill horizon);
`retry_after_ms` is time until requested weight fits if policy remains
unchanged. Counter expiry remains the historical outstanding debt horizon
(maximum one day). No write occurs on denial or policy update. The writer burst
is stored to validate exactly the historical capacity against which the last
debit occurred, rather than misclassifying legitimate old state as corrupt.

Changing tokens or period would change debt accounting for idle actors that
did not observe intermediate revision times. It is explicitly rejected;
introducing that operation requires a reviewed transition/migration protocol,
not silent debt reinterpretation. Use a different authorized policy only with
a deliberate budget transition plan.

### Approximate sliding window

Change **limit** by CAS. Window duration and algorithm kind are immutable.
The weighted count uses the same epoch-aligned previous/current bucket
approximation as the static sliding counter, not an exact moving log.
For a reduced limit, preserve both buckets and their TTL. Earlier debt can
temporarily exceed the new limit; clamp remaining to zero and deny until the
weighted estimate plus requested weight fits. Raising the limit adds
headroom, without dropping old counts; a later admission stores the writing
limit. The historical writer limit validates the last admitted state;
the prior bucket may legitimately have been filled at an earlier, larger
limit, but its weighted contribution plus current count had to fit the capacity
when the state was last written.

Time-dependent guarantees are bounded by the approximate algorithm. Do not
describe this as a strict trailing-window cap. As with the static strategy,
the actual trailing-window event count can differ from the estimate.

## Exact authorized reset

```blood
let active = blood_ratelimit.get_dynamic_extended_policy(mut admin_client, scope, "api")?
let result = blood_ratelimit.reset_dynamic_extended(mut admin_client, scope, "api", actor, active.revision)?
```

The result reuses `DynamicReset`: `.Applied(true)` removes the exact actor
key, including corrupt actor state; `.Applied(false)` means absent;
`.Conflict` means the revision changed. Policy and unrelated identities
are untouched. An admin reset is authorized separately, and a lost
reply must **not** trigger retry because new requests may have arrived.
All mutations use the standard safe cached-script policy: only explicit
typed NOSCRIPT permits one fallback before execution, never an ambiguous
write retry.

## Storage, ACL and topology

| Key | Value | Retention |
|---|---|---|
| `blood-rl:v7:policy:<scope_len>:<scope>:<policy_id>` | `revision:kind:limit:period:rate` (kind 1 rate; 2 sliding with rate=0) | persistent |
| `blood-rl:v7:quota:<scope_len>:<scope>:<policy_id_len>:<policy_id>:<identity>` (rate) | `debt:last_ms:writer_burst` | until historical debt decays |
| same v7 actor-key form (sliding) | `last_ms:previous:current:writer_limit` | until both epoch buckets expire, <=2 windows |

All stored numbers are canonical unsigned decimal; timestamps use Redis TIME
milliseconds. Policy and actor state are validated within a single script.
A read-only STRLEN preflight rejects oversized corrupt strings (>80 bytes) before
GET materializes them; authorized reset intentionally does not read actor state. An
unexpected missing/expiring/malformed policy, corrupt or inconsistent actor
state/TTL, unsupported request or terminal datastore failure is fail-closed.
The same-key policy type cannot change. Existing actor counter absence cannot
distinguish genuine expiry from data loss or backup rollback. Writer capacity
metadata is validation, not authentication or a durable audit ledger. Never
silently recreate a missing control-plane policy after restore.

Use separate authorized control-plane and data-plane connections. Grant
read-only inspection EVALSHA_RO/EVAL_RO and STRLEN/GET/PTTL/TIME against exact scoped
keys; runtime admission EVALSHA/EVAL plus SET on the actor counter, never SET on
policy or DEL. A runtime ACL selector can allow script declaration of both keys
while granting actual SET only on approved counters. The app remains responsible
for trusted scope/identity, TLS and restricted ACLs; authorized raw SET can
still mutate a counter. See [operations](OPERATIONS.md).

For Cluster, `cluster_slot_dynamic_extended(scope, policy_id, identity)`
checks policy and actor keys colocate (use a trusted scope hash tag). Route to
the trusted primary for that slot before calling; no automatic redirects or
cross-slot emulation. See [topology](TOPOLOGY.md) for exact limits.
