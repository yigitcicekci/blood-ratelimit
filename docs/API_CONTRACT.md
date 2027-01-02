# Public API and stored-state contract

The v1.0.0-rc.1 candidate includes the v0.9 development work, extending the v0.8 compatibility baseline with opt-in partial
continuous admission, v5 exact sliding, v6 guarded fixed and v7 extended
dynamic rate/approximate-sliding policies. It is not a declaration that
Blood or this library is production-ready. The compiler and its standard packages are pinned
to Blood 0.0.30; upstream pre-alpha compatibility and unaudited transport caveats
still apply. See [operations](OPERATIONS.md) before deploying.

## Public surface

These exported functions, structs, enum variants, fields and their semantics are
the compatibility baseline. Do not use private helpers or depend on the exact
Lua text, script SHA, RESP wire shape, internal allocations or error messages.
The target for 1.0 is a deliberately stable public API; v0.x changes remain
possible and must be documented with an upgrade plan.

| Function(s) | Input / result |
|---|---|
| `consume` | Fixed legacy policy and unit weight; `Decision` |
| `consume_weighted` | Fixed policy and explicit weight; `QuotaDecision` |
| `consume_rate` | `RatePolicy { tokens, period_ms, burst }` and exact weight; `QuotaDecision` |
| `consume_rate_at_most` | Same `RatePolicy`, trusted scope/identity and positive requested amount; `PartialQuotaDecision { granted, remaining, reset_ms, retry_after_ms }`; standalone, shares v2 state |
| `consume_sliding` | `SlidingPolicy { limit, window_ms }` and weight; `QuotaDecision` |
| `consume_exact_sliding`, `peek_exact_sliding` | `ExactSlidingPolicy { limit, window_ms }` and weight; `QuotaDecision` or noncharging `BudgetDecision`; standalone, not part of `BudgetPolicy` |
| `reset_exact_sliding`, `cluster_slot_exact_sliding` | Authorized exact v5 key deletion (`ResetOutcome`) or pure exact-key slot calculation (`u16`) |
| `consume_guarded`, `peek_guarded` | `FixedPolicy`, identity and weight; `GuardedDecision { quota: QuotaDecision, blocked_ms }` or `GuardedInspection { quota: BudgetDecision, blocked_ms }`; standalone |
| `penalize_guarded`, `block_guarded`, `reset_guarded` | Trusted operator penalty/temporary block returns `GuardedState { remaining, window_reset_ms, blocked_ms }`; exact scoped reset of both components returns `ResetOutcome` |
| `consume_all` | 1–16 distinct `Budget { scope, identity, policy, weight }` values; `CombinedDecision` |
| `peek`, `peek_all` | Same budget input; `BudgetDecision` or `Inspection`, without charging |
| `configure_dynamic`, `get_dynamic_policy` | Authorized CAS create/update or read of persistent fixed `DynamicPolicy { revision, limit, window_ms }`; `PolicyUpdate.Applied` / `.Conflict` or policy |
| `consume_dynamic`, `peek_dynamic` | Trusted scope, policy ID, identity and weight; policy actually used plus quota decision or inspection |
| `configure_dynamic_extended`, `get_dynamic_extended_policy` | Trusted CAS update/read of persistent `DynamicExtendedPolicy { revision, policy: ExtendedPolicy.Rate(RatePolicy)/Sliding(SlidingPolicy) }`; `ExtendedPolicyUpdate.Applied` / `.Conflict` or active policy |
| `consume_dynamic_extended`, `peek_dynamic_extended` | Scope, policy ID, identity and weight; exact active policy plus `QuotaDecision` or no-charge `BudgetDecision` via `DynamicExtendedDecision/Inspection`; standalone |
| `reset_dynamic_extended`, `cluster_slot_dynamic_extended` | Authorized exact actor deletion on matching revision (`DynamicReset`) or pure colocated v7 policy/actor slot calculation (`u16`) |
| `reset`, `reset_dynamic` | Authorized exact-key deletion; `ResetOutcome.Deleted/Missing` or `DynamicReset.Applied(bool)/Conflict` |
| `cluster_slot`, `cluster_slot_all`, `cluster_slot_dynamic` | Validate and calculate exact existing key slot(s); return `u16` slot |
| `consume_all_cluster`, `peek_all_cluster` | Validate same-slot budgets then perform normal combined operation with caller-routed client |
| `discover_sentinel_primary`, `observe_primary` | Read-only trusted endpoint discovery or role observation; no auto-connect, replay or fencing |
| `connect_verified` | Caller-supplied config and CA trust roots; authenticated, hostname-verifying TLS constructor |
| `MetricOutcome`, `Metrics` | Optional identity-free, caller-owned counters |
| HTTP adapter `rejection`, `rejection_combined`, `with_quota` | Optional, no Redis operations; HTTP contract below |

For exact signatures and required capabilities see the
[core source](../pkg/limiter/lib.blood), [exact sliding source](../pkg/limiter/exact_sliding.blood),
[guarded source](../pkg/limiter/guarded.blood), [partial source](../pkg/limiter/partial.blood),
[extended dynamic source](../pkg/limiter/dynamic_extended.blood) and [installation](INSTALL.md). See authorized
[reset](RESET.md), [dynamic fixed](DYNAMIC.md), [dynamic extended](DYNAMIC_EXTENDED.md),
[partial continuous admission](PARTIAL.md),
[exact sliding log](EXACT_SLIDING.md), [guarded fixed windows](GUARDED.md),
[topology](TOPOLOGY.md) and [metrics](METRICS.md) usage. The core accepts a
caller-owned upstream
`redis.Client`; the application controls client lifecycle and thread/task safety.

**Semantics** (existing v1–v4 behavior unchanged from v0.7; partial v2 and v5/v6/v7 are additive):

- All quota numbers count whole units/points; all time fields are relative
  milliseconds, never Unix timestamps. `Decision` retains the legacy three
  fields `allowed`, `remaining`, `reset_ms`. `QuotaDecision` adds
  `retry_after_ms`. `BudgetDecision` uses `eligible` rather than `allowed`.
- Remaining describes actual observed state, after an admitted mutation or before
  a rejected/nonmutating request. Reset for fixed is remaining window time;
  continuous is time to full refill; sliding is horizon until both buckets expire.
  Retry is the delay for the requested weight (zero when eligible), not a
  reservation or a guarantee under concurrent calls. A fixed-window denial
  immediately before expiration can report retry 0.
- Combined result order equals input order; `eligible` is local eligibility,
  not a debit when the overall result is denied. All budgets must admit before a
  normal write; no normal denial consumes any budget. Unexpected Redis write
  error is not transaction rollback. A read-only peek verifies available quota
  but never authorizes an action or extends/creates quota state. The read-only
  command may populate the datastore's script cache.
- Partial continuous v2 is an opt-in single-budget atomic whole-token grant.
  Requested amount must be positive and clamps to burst. This does not alter
  strict `consume_rate` validation or the all-or-nothing combined API.
  `PartialQuotaDecision.granted` is the confirmed grant (possibly zero);
  perform no more than granted. Remaining is the available whole-token count
  and reset is the time to refill fully, reflecting actual v2 state after the operation. Any positive grant has retry zero; zero grant does not
  mutate stored debt or extend TTL and returns the delay until one token is
  available. Same v2 key, integer debt/timestamp and TTL as the strict API,
  read-only peek, combined admission and reset. No peek-then-consume, reservation,
  refund, or automatic replay of uncertain writes. A failed write response
  does not establish a zero grant. See [partial contract](PARTIAL.md).
- Exact sliding counts whole-unit events in the Redis-time millisecond window
  `(now - window_ms, now]`. Limit 1–1,024, window 1–86,400,000 ms, positive
  weight ≤ limit. Equal timestamps merge; remaining is available quota after
  admission or as inspected/denied, reset is time until the newest live event
  expires (zero when empty), and retry on ordinary denial is the positive time
  until enough oldest weight expires. Denial and read-only peek
  never write or extend expiry. It uses a separate standalone API, so it cannot
  participate in `consume_all` or `peek_all`. Its slot helper performs pure
  calculation; caller-owned direct routing only. See [v5 bounds and ACLs](EXACT_SLIDING.md).
- Guarded v6 is a standalone fixed quota with independent block deadline, not
  part of `BudgetPolicy` or the combined API. Data admission requires both
  sufficient remaining quota and no active block; blocked results can still
  report positive remaining. `blocked_ms` is the block remainder;
  `quota.reset_ms` is the maximum of window and block remainders, and ordinary
  denial retry is the maximum of the block remainder and window remainder if
  the weight does not fit. Penalty points (1–1,000,000,000) saturate at the
  configured limit and cannot extend an active quota window; an absent window
  starts at Redis TIME. Block duration (1–86,400,000 ms) takes the maximum of
  existing deadline and now + duration, without charging quota or extending
  the quota window. Denied/peek never modify state or TTL. Reset clears both
  components of that exact guarded key. All admin calls are separately
  authorized, never implicit. Raw Redis credentials with guarded mutation
  permission are trusted; ACLs cannot distinguish runtime SET/EVAL from
  admin operations on that key. See [guarded contract](GUARDED.md).
- Dynamic fixed policy reads the authoritative active revision within the same
  transition; the fixed window is immutable. If a weight formerly valid now
  exceeds a lowered active limit, both consume and peek return
  `Error.InvalidPolicy`, because it cannot fit even an empty current policy
  window. They do not debit or create a key. This is not a normal temporary
  denial; no finite retry delay promises admission. A valid weight that fits the
  policy but not the current remaining budget is instead a normal denial.
  Preserve this distinction during mixed-version deployment.
- Extended dynamic v7 is distinct from dynamic fixed v4. Its persistent policy
  uses revision zero for create-only and exact revision CAS for updates; an
  applied update increments revision, including numerically unchanged capacity.
  Algorithm kind, rate tokens/period and sliding window are immutable. Only
  rate burst or approximate-sliding limit may change. Updates never reset, clamp, refund
  or rewrite actor state or TTL. Historical writer capacity validates stored
  debt/buckets without assuming they already fit a newer, lower capacity.
  A lower burst may leave outstanding integer debt above the new cap until it
  decays at the unchanged rate; reset describes full historical-debt decay
  (possibly longer than the new burst horizon). A lower sliding limit preserves
  both epoch buckets and their TTL; the approximate estimated count may exceed
  the new limit. Remaining clamps to zero when over the cap. Raising capacity
  adds headroom against existing debt/counts, not a reset. An impossible
  whole weight exceeding current policy is `InvalidPolicy`; a valid but
  unavailable weight is ordinary denial. Each admission/peek returns the exact
  active revision; peek and denial are nonmutating. Exact authorized reset
  requires matching revision, removes only that actor key and retains policy
  and other actors. Missing/expiring/corrupt policy fails closed. No implicit migration,
  strict trailing-window guarantee, combined or partial dynamic admission;
  the slot helper only validates colocated keys for caller routing. See
  [v7 contract and ACLs](DYNAMIC_EXTENDED.md).
- `Error.InvalidIdentity` is a locally invalid caller identifier;
  `InvalidPolicy` is an invalid policy/input (including the impossible dynamic
  weight above); `InvalidState` indicates an invalid decoded stored state or
  reply, including absent dynamic configuration. Some malformed datastore
  values (e.g. a Redis key of the wrong type) raise a server error instead.
  `Unavailable` covers transport and terminal server errors, permission/OOM,
  and ambiguous writes. State and server/transport errors fail closed. Never
  infer from a failure that an earlier write did not happen.
- The HTTP adapter returns no rejection only for an admitted result, otherwise
  429 for an ordinary denial (Retry-After seconds rounded up, at least 1) or
  generic 503 for any typed error. It returns no raw error detail and adds
  `Cache-Control: no-store`. Combined responses omit misleading aggregate
  remaining/reset headers. Single-quota responses use existing
  `X-RateLimit-Remaining` and `X-RateLimit-Reset-After` (relative seconds).
  Applications must not treat a read-only snapshot as an HTTP authorization.
  Exact sliding returns a strict `QuotaDecision`. Guarded and extended dynamic
  admission wrap that decision in the public `quota` field: explicitly pass it
  or the original typed error to the adapter. Partial admission returns
  `PartialQuotaDecision`, not an all-or-nothing authorization: zero grants
  permit no work, positive grants authorize only that amount, and zero-grant
  retry delay describes one token. Use strict admission if the application
  cannot execute partial work; no adapter should fabricate a full grant or
  reinterpret a typed failure as zero admitted.

## Redis storage schema

Key formats use UTF-8 byte lengths for the length-framed fields. Tokens below
are literal field positions, without angle brackets on the stored keys.
Canonical stored numbers are decimal ASCII, no sign or unnecessary leading
zero; all numeric policy inputs are validated and bounded.

| Namespace | Key | Value | Retention |
|---|---|---|---|
| v1 static fixed | `blood-rl:v1:<scope_len>:<scope>:<limit>:<window_ms>:<identity>` | charged count | first admission starts fixed TTL; no extension |
| v2 static rate (exact and partial) | `blood-rl:v2:rate:<scope_len>:<scope>:<tokens>:<period_ms>:<burst>:<identity>` | `debt:last_ms`; debt in integer token-period units, last_ms Redis time | TTL = ceil(debt / tokens) at writing; full refill horizon <= 1 day |
| v3 static sliding | `blood-rl:v3:sliding:<scope_len>:<scope>:<limit>:<window_ms>:<identity>` | `last_ms:previous:current`; last_ms Redis time | Until current and previous epoch buckets no longer contribute; <= 2 windows |
| v4 dynamic policy | `blood-rl:v4:policy:<scope_len>:<scope>:<policy_id>` | `revision:limit:window_ms` | persistent, no TTL |
| v4 dynamic counter | `blood-rl:v4:fixed:<scope_len>:<scope>:<policy_id_len>:<policy_id>:<identity>` | charged count (can exceed a now-lowered limit) | fixed TTL from first charge, no extension |
| v5 exact sliding | `blood-rl:v5:exact-sliding:<scope_len>:<scope>:<limit>:<window_ms>:<identity>` | ordered canonical decimal `timestamp_ms:weight;` entries, same-ms coalesced; ≤ limit entries, ≤ limit × 22 bytes | newest admitted timestamp + window; no extension on denial or peek |
| v6 guarded fixed | `blood-rl:v6:guarded:<scope_len>:<scope>:<limit>:<window_ms>:<identity>` | canonical decimal `last_ms:count:window_end_ms:block_end_ms`; count capped at limit, independent deadlines, ≤ 64 bytes | PEXPIRETIME equals larger active deadline, SET PXAT on mutation, ≤ 24h from mutation; denials and peek do not rewrite |
| v7 extended dynamic policy | `blood-rl:v7:policy:<scope_len>:<scope>:<policy_id>` | canonical decimal `revision:kind:limit:period:rate`; kind 1 rate or 2 sliding (rate=0) | persistent, no TTL |
| v7 extended rate counter | `blood-rl:v7:quota:<scope_len>:<scope>:<policy_id_len>:<policy_id>:<identity>` | `debt:last_ms:writer_burst`; writer capacity validates prior admitted debt | until historical debt decays, at most 1 day |
| v7 extended sliding counter | same v7 actor key | `last_ms:previous:current:writer_limit`; writer capacity validates prior weighted state | until both epoch buckets expire, ≤ 2 windows |

TTL is managed by Redis. Do not edit it manually. Exact v5 state is separately
bounded before parsing and rejects detectable impossible histories, noncanonical
entries, future timestamps and invalid TTL. Guarded v6 validates its canonical
fields, Redis TIME and exact PEXPIRETIME before mutation. Logically expired
quota/block components are immediately ignored; the later deadline retains
the record without refreshing it on denial/peek. Extended v7 validates the
persistent policy and actor state/TTL in one script, preserving historical
debt or buckets under capacity revisions. Detectable inconsistent
continuous/sliding TTLs, invalid persisted values and missing expected expiry
fail closed; a shortened live fixed window cannot be distinguished from natural
time progression. After expiry or data loss, missing static state and missing
dynamic *counter* state are indistinguishable from a legitimately fresh budget.
Dynamic *policy* loss is separately detectable and fails closed. Do not
claim that noeviction or revision alone proves durable state.

Scope is 1–64 UTF-8 bytes; identity and policy ID are 1–128 bytes. Values are
stored verbatim. Derive scope from trusted environment/application/tenant and
policy purpose, not directly from user input. Choose a canonical bounded format
with unambiguous components, e.g. a trusted environment and tenant token in
`prod:app:tenant-token:login`; a Cluster tag such as
`{prod:app:tenant-token}:login` explicitly colocates the tenant budgets. Keep
brace characters outside caller-controlled data. The application must ensure
the complete chosen scope and opaque identities remain collision-free across
tenants and app deployments; scope is not a library authorization boundary.
HMAC guessable identifiers with an application-controlled key and use encoded
opaque tokens (no raw credentials, addresses, email or PII in Redis keys);
changing identity/key derivation changes quota identity. A static policy change
selects a new static key intentionally; if live count continuity is needed, use
the supported revision-checked dynamic fixed API or design a migration rather
than silently swapping static policy configuration.

## Rolling upgrade and rollback

v1.0.0-rc.1 preserves the v0.8/v0.7 v1–v4 data schema, policy semantics, API
behavior and upstream pins. The opt-in partial continuous operation shares
the same v2 key and integer debt/TTL representation, so older exact-weight
clients can continue strict admissions against that same state and do not need
a key migration. They do not expose the new partial API. The v5 exact and v6
guarded and v7 extended dynamic algorithms are opt-in new key families; older
binaries lacking the respective policy cannot enforce them.
Do not silently swap a live existing quota to any new family or let old
clients authorize a new-only path. Coordinate cutover/wait-out or migration
and rollback explicitly; use the existing policy path during mixed
versions unless new-only admission is isolated. The CI fixture builds the
immutable reviewed v0.7
source (`3a4bc5cd9e8590c81e3ee1308a11d5a21fe83525`) and the candidate
separately. On each owned Redis/Valkey instance it seeds real old state,
adopts it with the candidate, rolls back to the old client, checks exact stored
values, live TTLs, policy revision, denial nonmutation, exact resets and mixed
old/new contention. The same old probe is used by the partial fixture: old
strict v2 admission, new partial grant against existing debt, then old strict
admission again. No fabricated old state or separate partial key is used.

Before a fleet upgrade, run that fixture and application-specific integration
tests on your chosen versions. Keep scope/identity derivation, policy and
datastore consistent across versions. Observe counts, failures, evictions,
latencies and persisted policy revision. Do not change key formats or reset
existing state during rolling deploy. If state schema or semantics must change
later, document an explicit migration, mixed-version compatibility and rollback
strategy before enabling the new format.

Rollback here means a client software rollback while the same valid Redis state
survives. It does **not** mean restoring an old Redis snapshot. Backup restore,
unreplicated failover loss or expired/evicted keys require a separate recovery
decision. See the [operations guide](OPERATIONS.md).
