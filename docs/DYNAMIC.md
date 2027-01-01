# Dynamic fixed-window policies

This optional API keeps a central, durable fixed-window policy in Redis or Valkey. Every admission reads the current policy and its exact actor counter in one atomic script. A policy revision or limit is not part of the counter key, so changing a limit does not start a new window or discard already consumed quota. Existing static fixed/rate/sliding keys and APIs are unchanged.

## Create and update from an authorized control plane

```blood
let created = blood_ratelimit.configure_dynamic(mut admin_client, tenant_scope, "api", 0, 100, 60_000)?
// expected_revision=0 means create only. An existing policy returns .Conflict.
let current = blood_ratelimit.get_dynamic_policy(mut admin_client, tenant_scope, "api")?
let changed = blood_ratelimit.configure_dynamic(mut admin_client, tenant_scope, "api", current.revision, 150, current.window_ms)?
```

The creation/update result is `PolicyUpdate.Applied(DynamicPolicy)` or `.Conflict`. Conflict does not mutate anything. Success increments the revision even if the numerical limit is unchanged. Revisions and limits range from 1 to 1,000,000,000 and the window is 1–86,400,000 ms. The current window is immutable: an attempt to change it returns `InvalidPolicy`. A new window/type requires a deliberately different policy ID and a migration plan, not a silent reset. A revision at its upper bound cannot be incremented. After a conflict or ambiguous error, read the authoritative policy and reconcile; never automatically repeat an update.

## Consume or inspect from the data plane

```blood
let decision = blood_ratelimit.consume_dynamic(mut runtime_client, tenant_scope, "api", opaque_actor, 1)?
// decision.policy contains the revision actually used, decision.quota contains admission and retry.
let snapshot = blood_ratelimit.peek_dynamic(mut runtime_client, tenant_scope, "api", opaque_actor, 1)?
```

The remaining budget is max(0, active limit minus the existing charged count). Increasing a limit changes the headroom against that same count. A decrease preserves already charged points, even when they exceed the new limit: future requests are denied until the remaining fixed window expires. Remaining is never negative. A requested weight above the active limit is `InvalidPolicy`; that request cannot fit an empty window under that policy. Peek is strictly read-only, not permission to execute a protected action. Missing, expired or malformed policy configuration fails closed; it is never created by a data-plane call. There is no dynamic mixed-policy admission in this version: use static `consume_all` only for its documented static budgets.

## Exact administrative dynamic reset

Use a separately authorized control-plane client:

```blood
let policy = blood_ratelimit.get_dynamic_policy(mut admin_client, tenant_scope, "api")?
let result = blood_ratelimit.reset_dynamic(mut admin_client, tenant_scope, "api", opaque_actor, policy.revision)?
```

`DynamicReset.Applied(true)` means one exact per-actor counter was removed; `.Applied(false)` means it was absent; `.Conflict` means policy revision differs. The policy itself is never removed. A revision check guards stale policy intent, not concurrent requests that may re-create the key after reset. A lost response may hide a successful deletion. Do not blindly retry; use an authorized reconciliation process. Static policies use the separate [reset API](RESET.md).

## State ownership and privileges

Policy ID (1–128 bytes), tenant scope (1–64 bytes) and opaque actor (1–128 bytes) are trusted, caller-derived values. They are stored verbatim in keys; hash guessable identity inputs with an application-owned keyed HMAC and never supply raw personal identifiers or credentials. Policy records have no TTL and data counters expire automatically:

- `blood-rl:v4:policy:<scope-length>:<scope>:<policy-id>` -> `revision:limit:window_ms`.
- `blood-rl:v4:fixed:<scope-length>:<scope>:<policy-id-length>:<policy-id>:<identity>` -> the actual charged count, with fixed-window TTL.

Use dedicated noeviction capacity and an explicit persistence/recovery policy. Loss of control-plane state is not healed by this library; stop admissions, reconcile/restore policy and counters before controlled restart. Do not blindly recreate a missing policy, especially with a different window or limit. Revision does not prevent ABA after external state loss, backup rollback or intentional manual deletion. No cross-region/replication/failover guarantee.

The application must authorize creation, limits, revision updates and reset intent independently of authentication. Use separate authenticated Redis clients with narrowly scoped commands/key access, not a public HTTP control endpoint. Prefer Redis 7+ ACL selectors to separate script key declarations from actual writes: allow validated read of policy keys, and `SET`/`INCRBY` only for allowed counter keys on data-plane credentials. Operator permissions can update allowed policy keys, or reset allowed counters, as required by the specific role. Do not grant a data-plane client raw writes to policy keys. Redis ACLs cannot distinguish a legitimate script counter write from an explicitly authorized raw SET/INCRBY to that same counter; a compromised runtime credential can tamper with counters it can write. Treat the runtime service and its credentials as trusted, not as a hostile-client boundary. The integration fixture verifies separate Redis 7 selectors: EVAL/EVALSHA key declarations, EVAL_RO/EVALSHA_RO read permissions, GET/PTTL read permissions, and SET/INCRBY only for the exact counter. The runtime cannot configure the policy or execute a DEL reset. Escape ACL glob metacharacters and constrain tenant key scopes in production.
