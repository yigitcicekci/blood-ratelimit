# Trusted-administrator static quota reset

An explicit administrative reset removes the exact existing static quota key for
a validated policy, trusted scope and opaque identity. The caller must first
authorize this privileged action, including its intended tenant and target.
Never invoke it from a public rate-limited endpoint or accept an arbitrary
policy, scope or identity directly from a request.

```blood
let policy = blood_ratelimit.BudgetPolicy.Fixed(
    blood_ratelimit.FixedPolicy { limit: 10, window_ms: 60_000 }
)
let result = blood_ratelimit.reset(mut admin_client, scope, opaque_actor, policy)?
```

The same API accepts fixed, continuous-rate or sliding policies. Matching
the complete policy is intentional: changing the limit, burst, rate or window
can select another key. No weight is needed, since weight does not identify a
budget. No raw key argument, wildcard expansion, key scan, batch reset, or HTTP
reset endpoint is exposed. This static API does not reset dynamic-policy
configuration or revision-bound counters.

The result is `.Deleted` when exactly one key was removed (including corrupt
state), or `.Missing` when it was already absent. Missing keys remain absent.
The repository sends one atomic Redis DEL command; unrelated budgets are
unchanged. A concurrent request may immediately create the key again, so
neither result is a reservation or a future admission guarantee.

Use a separate restricted, authenticated administrative Redis client. Ordinary
admission/inspection clients do not need DEL; grant the admin client only
`+del` with narrowly scoped write-key ACL access. For example, an exact
`~<validated-key>` pattern for a selected target where the pattern is escaped
appropriately. Do not grant unrestricted key deletion, KEYS/SCAN, or FLUSH
commands for this operation. Use verified TLS in production configurations.

A network error, timeout, permission failure or missing reply fails closed
as `.Unavailable`; never automatically retry. Redis may have committed the
deletion before the response was lost, and a retry could delete newly admitted
quota. Reconcile explicitly using the authorized administration workflow.
No Redis error detail, raw identity or key is returned by the reset API.
