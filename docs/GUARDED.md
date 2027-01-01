# Opt-in guarded fixed windows

Guarded quota is a separate fixed-window policy for applications that need a
trusted operator to add penalty points or temporarily block an exact identity.
It is not a change to static fixed, rate, approximate/exact sliding, dynamic or
combined admission; it does not share their keys. Do not switch an existing
policy to guarded mode silently: that would create a fresh independent budget.

## Data plane

Use trusted tenant scope, opaque identity and fixed policy chosen by the
application, never directly supplied by an untrusted request.

```blood
let policy = blood_ratelimit.FixedPolicy { limit: 10, window_ms: 60_000 }
let decision = blood_ratelimit.consume_guarded(mut runtime_client, scope, opaque_actor, policy, 1)?
if decision.quota.allowed {
    // Only now may the application authorize its protected action.
}
let inspection = blood_ratelimit.peek_guarded(mut observer_client, scope, opaque_actor, policy, 1)?
```

Consume admits only when no block remains and the requested weight fits the
remaining quota. A successful consume starts a fixed window if none exists;
subsequent admissions do not extend it. A normal denial does not modify the
stored value or expiry. Peek is a read-only Redis script command and never
reserves an admission. Both return the remaining point count *independent of*
any active block, plus `blocked_ms`. If blocked, remaining can be positive while
admission/eligibility is false. `quota.retry_after_ms` is the maximum of the
active block remainder and the remaining quota-window duration if the weight
does not fit. It is zero when eligible, and is snapshot advice, not a guarantee.
`quota.reset_ms` is the time until both the active quota window and block cease
to have effect (the maximum of their remaining times, zero for absent state).
These are relative milliseconds, not Unix timestamps. Map `decision.quota` to
the existing HTTP adapter if needed; never map a peek to an authorization.

## Authorized operator plane

```blood
let charged = blood_ratelimit.penalize_guarded(mut operator_client, scope, opaque_actor, policy, 6)?
let blocked = blood_ratelimit.block_guarded(mut operator_client, scope, opaque_actor, policy, 120_000)?
let reset = blood_ratelimit.reset_guarded(mut operator_client, scope, opaque_actor, policy)?
```

- Penalty points (1–1,000,000,000) saturate at the configured limit and never
  reset an active quota window. A missing/expired window starts at Redis TIME,
  even if a block is active. A saturated window is not extended by more points.
- Block duration (1–86,400,000 ms) is measured from authoritative Redis TIME.
  The new block deadline is the maximum of the existing deadline and
  `now + duration_ms`; a shorter request cannot shorten or restart the block.
  A block does not charge points or extend an active quota window. Each
  separately authorized new request may extend a block again, but no block
  deadline extends more than 24 hours from its latest mutation.
- Penalty and block return the observed `GuardedState { remaining,
  window_reset_ms, blocked_ms }` after the atomic operation; they are not
  admissions.
- Reset is a single exact-key DEL and intentionally clears both the counter
  and block, including malformed state. It returns `ResetOutcome.Deleted` or
  `.Missing`, not a reservation. Authorize the reset of that exact tenant,
  identity, and policy. It cannot delete arbitrary keys or other policy types.
- Admin operations are never implicitly invoked by an admission failure. No
  separate unblocking endpoint exists. If resetting quota to remove a block
  is not desired, let the block expire.

The fixed limit (1–1,000,000,000), window (1–86,400,000 ms) and positive data
weight (up to limit) are bounded. Changing limit/window selects a different
guarded key and requires deliberate migration. Guarded quotas are not a
`BudgetPolicy` and cannot be added to the existing atomic combined API; do
not emulate all-or-nothing admission across unrelated operations.

## Storage, atomicity and recovery

One bounded decimal ASCII value per exact v6 key:

```
blood-rl:v6:guarded:<scope_len>:<scope>:<limit>:<window_ms>:<identity>
last_ms:count:window_end_ms:block_end_ms
```

Length is UTF-8 bytes; scope is 1–64 bytes and identity 1–128. Derive
canonical identifiers with application-owned HMAC where inputs are guessable.
Never include raw personal data, credentials or customer identifiers. At each
write, at least one deadline exists and exceeds the recorded Redis timestamp;
a zero count corresponds to no quota deadline and a zero block deadline to no
block. The count is capped at limit. The canonical value is at most 64 bytes.

On Redis/Valkey versions that support PEXPIRETIME (Redis 7+), one atomic Lua operation obtains Redis TIME, checks STRLEN before reading a value (rejecting an oversized corrupted string without materializing it), validates
all persisted fields and the exact expected PEXPIRETIME, and conditionally writes the
whole validated state using one SET PXAT to the larger active deadline. The
later deadline may keep a record with a logically expired earlier component;
that component is treated as absent immediately, while peeks and denials do not
rewrite it. The logical expiry boundary is inclusive: at a component's exact
deadline it has expired, even if Redis momentarily retains the key until the
next millisecond. A quota window that expires before a block does not reopen access;
a block expiring before a quota window does not erase charged points. Because
the two deadlines are independent, their max (not their sum) bounds live key
retention at 24h from a write. Every mutation validates before writing.
Malformed or noncanonical data, future timestamps (detectable Redis clock
rollback), impossible ranges, missing or inconsistent TTL fail closed.
A wrong Redis type, permission/OOM/I/O or other terminal server error fails
closed as Unavailable. Like other quota types, missing state after expiry,
eviction or loss cannot reveal whether quota expired legitimately. This is
not a monotonic clock across failovers, a durable block/misuse prevention
system, or a production exactly-once guarantee.

Never retry an ambiguous penalty, block, consume or reset. An earlier debit,
extension or delete might have succeeded before the response was lost. The
normal shared runner uses EVALSHA and only falls back to EVAL after a genuine
NOSCRIPT response, not after a transport failure or other error. See
[operations](OPERATIONS.md) for outages and loss of state.

## Trust and least privilege

The application owns authentication, scope, policy selection and authority to
apply penalty, block or reset (e.g. a separate authenticated internal control
plane). No HTTP admin routes or automatic penalties are supplied. Use separate
authenticated Redis credentials, verified TLS and narrow exact key ACLs.
Runtime admission requires EVALSHA/EVAL, STRLEN/GET/PEXPIRETIME/TIME/SET on the exact guarded
key; read-only observer uses EVALSHA_RO/EVAL_RO, STRLEN/GET/PEXPIRETIME/TIME with read
rights and no SET/DEL, and a reset operator may use narrowly scoped DEL.
Penalty/block operators need the same guarded write commands as admission.

**Redis ACLs cannot distinguish legitimate runtime SET/EVAL from operator
penalty/block on the same guarded key.** Credentials authorized to mutate
that key can modify both components or invoke the operation mode themselves.
Separate service authorization is mandatory, and such runtime credentials
are trusted, not a hostile-client security boundary. Never grant raw Redis
access to untrusted callers. Keep guarded keys isolated from unrelated
quota, with no scan/wildcard deletion or broad admin permissions. This
experimental feature is only for an explicitly trusted authority.
