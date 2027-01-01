# blood-ratelimit (experimental)

Distributed rate limiting for Blood, backed by Redis or Valkey. One atomic Redis operation per admission, typed failures, and reproducible native integration tests. Version 0.9.0 is an early, experimental project; neither it nor Blood 0.0.30 is production-ready.

## Packages

- `blood_ratelimit` (`pkg/limiter`): fixed-window, weighted fixed-window, continuous token bucket (GCRA-equivalent virtual debt), optional atomic partial continuous grants, sliding window counter, bounded exact sliding log, opt-in guarded fixed windows, read-only quota inspection, revisioned dynamic fixed/rate/sliding policies, trusted-administrator reset, atomic multi-budget admission, caller-owned Cluster/Sentinel topology helpers, opt-in metrics and verified TLS connection construction.
- `blood_ratelimit_http` (`pkg/http_adapter`): optional HTTP response adapter backed by Blood's official HTTP package. The core does not depend on HTTP or a native TLS provider.

## Install from Git

Blood 0.0.30 uses Git repositories and version tags for third-party packages, rather than a central registry. Install from an immutable reviewed commit, or from the `v0.9.0` tag **once it is published**. See the [version-matched upstream package guide](https://github.com/anomalyco/blood/blob/v0.0.30/docs/guide/packages.md).

```sh
# After v0.9.0 is tagged, preview package resolution and capability requirements.
blood pkg add github:yigitcicekci/blood-ratelimit@v0.9.0 --name=blood_ratelimit --path=pkg/limiter --dry-run
blood pkg add github:yigitcicekci/blood-ratelimit@v0.9.0 --name=blood_ratelimit_http --path=pkg/http_adapter --dry-run
```

Before the tag exists, replace `@v0.9.0` with `@<reviewed-40-character-commit-SHA>`. The core is sufficient for callers that do not use Blood's HTTP package. Grant only the required capabilities in your standalone `package.blood`, then run `blood pkg lock` and `blood check --frozen`. Commit the generated lockfile. The HTTP adapter and core must both resolve to the same immutable revision when using public core types.

For ready-to-use manifest examples and grant details, see [installation](docs/INSTALL.md). For the supported/tested toolchain and publication gates, see [release and support policy](docs/RELEASE.md). The first-party TLS provider is chosen by the application's root, and native AWS-LC requires explicit FFI authorization.

## API

```blood
// Existing v0.0.1 entry point: allowed, remaining, reset_ms.
let decision = blood_ratelimit.consume(mut client, "login", opaque_actor, 10, 60_000)?

// Each request may atomically spend more than one token. Same fixed-window key.
let weighted = blood_ratelimit.consume_weighted(mut client, "login", opaque_actor, 10, 60_000, 3)?

// GCRA-equivalent continuous token bucket: 10 tokens per second, burst 20.
let policy = blood_ratelimit.RatePolicy { tokens: 10, period_ms: 1000, burst: 20 }
let smooth = blood_ratelimit.consume_rate(mut client, "search", opaque_actor, policy, 4)?
```

API excerpts assume a caller-managed `redis.Client`, an explicitly supplied `tls.Tls` service, and an opaque actor identifier (not a credential or a raw IP/user ID). See the tested native examples for full source and manifests.

The strict weighted and continuous admission APIs return `QuotaDecision { allowed, remaining, reset_ms, retry_after_ms }`. Reset is **relative**, not a Unix timestamp. For smooth budgets it is time to refill fully; retry time is time until the requested weight fits. Denials do not write or extend expiry. A 0 ms fixed-window denial is possible at the expiry boundary; HTTP rounds Retry-After upward, with minimum 1 second.

### Atomic partial continuous grants (opt-in)

```blood
let policy = blood_ratelimit.RatePolicy { tokens: 1, period_ms: 1000, burst: 10 }
let decision = blood_ratelimit.consume_rate_at_most(mut client, "requests", opaque_actor, policy, 7)?
// Perform at most decision.granted units of the protected operation.
```

The standalone `consume_rate_at_most` atomically grants as many available whole tokens as possible, up to the positive requested amount (clamped to burst). The existing strict `consume_rate` still rejects a weight above burst. `PartialQuotaDecision { granted, remaining, reset_ms, retry_after_ms }` reports confirmed actual state. Any positive grant has retry zero; a zero grant makes no state or TTL change and retry is the time until one whole token is available. Both APIs use the **same v2 continuous quota key, integer debt and TTL**; no new policy namespace or migration is required. This is not peek-then-consume and does not introduce partial multi-budget admission, a refund, or a reservation. Only execute the confirmed grant, and never assume zero or retry a lost write response. See [partial continuous admission](docs/PARTIAL.md).

### Sliding Window Counter

```blood
let sliding = blood_ratelimit.SlidingPolicy { limit: 60, window_ms: 60_000 }
let decision = blood_ratelimit.consume_sliding(mut client, "requests", opaque_actor, sliding, 1)?
```

The counter estimates the trailing-window usage from the current and previous epoch-aligned buckets: `current + previous * (1 - elapsed_fraction)`. The estimate is calculated with bounded integer token-millisecond arithmetic, not floating-point rounded quota state. This is an approximate sliding window, not an exact per-event log; when previous-window traffic clusters near its end, the actual trailing-window count can approach twice the configured limit. For a strict rolling cap on a small budget, use the separate bounded exact log below. No per-request timestamp list is stored. Policy limit is at most 1,000,000, window at most 43,200,000 ms (12 hours), and storage TTL at most two windows (24 hours). It has its own v3 storage keys; existing fixed-window and rate keys remain compatible.

### Bounded Exact Sliding Window Log (opt-in)

```blood
let exact = blood_ratelimit.ExactSlidingPolicy { limit: 50, window_ms: 60_000 }
let decision = blood_ratelimit.consume_exact_sliding(mut client, "requests-exact", opaque_actor, exact, 3)?
let snapshot = blood_ratelimit.peek_exact_sliding(mut client, "requests-exact", opaque_actor, exact, 3)?
```

For 1–1,024 whole units and a 1–86,400,000 ms window, the separate v5 event-log policy counts weighted events exactly in `(Redis_NOW_ms - window_ms, Redis_NOW_ms]` on the authoritative datastore. Same-millisecond events coalesce. Its per-budget CPU, storage and admitted-write cost scale with the budget limit; the encoded state is bounded to 22,528 bytes, not constant size. Normal denial and peek never modify state or TTL. Exact admission is a standalone API, **not** a member of `BudgetPolicy`, and cannot be joined to other quota debits as an all-or-nothing request. Its pure slot helper supports caller-selected direct Cluster connections, not automatic routing. See [exact sliding log](docs/EXACT_SLIDING.md) for TTL, ACL, reset, rollout and fail-closed limitations. Switching a live v1–v4 budget to v5 introduces a new key family and requires an explicit cutover; existing keys are unchanged.

### Read-only quota inspection

```blood
let budget = blood_ratelimit.Budget {
    scope: "requests", identity: opaque_actor,
    policy: .Sliding(blood_ratelimit.SlidingPolicy { limit: 60, window_ms: 60_000 }),
    weight: 1
}
let snapshot = blood_ratelimit.peek(mut client, budget)?
```

`peek` returns `BudgetDecision` for one budget; `peek_all` returns `Inspection` for 1–16 distinct applicable budgets, including overall eligibility and max retry delay. Both strictly use the datastore's read-only script commands. A read can populate the server's script cache and normal datastore expiry still applies, but it does not create, charge or extend quota state. The result is a snapshot, not an admission or reservation; **never authorize a protected action from peek**. Use the relevant consume API to admit.

### Atomic multi-budget admission

Admit a single request against all applicable budgets in a standalone Redis or Valkey instance (for example: an individual budget and a tenant-wide budget):

```blood
let budgets = [
    blood_ratelimit.Budget {
        scope: "account", identity: opaque_actor,
        policy: .Fixed(blood_ratelimit.FixedPolicy { limit: 10, window_ms: 60_000 }),
        weight: 1
    },
    blood_ratelimit.Budget {
        scope: "tenant", identity: opaque_tenant,
        policy: .Rate(blood_ratelimit.RatePolicy { tokens: 100, period_ms: 1000, burst: 100 }),
        weight: 1
    }
]
let combined = blood_ratelimit.consume_all(mut client, budgets)?
```

Supply trusted policies and tenant-scoped identities from your authorization layer. The function accepts 1–16 distinct full storage keys, including a mixture of fixed, continuous, and sliding policies. It uses the existing single-budget key layout and one atomic script execution to check every budget before charging any. A normal denial charges none; a malformed state or predictable write ACL denial is rejected before any write. The result is a `CombinedDecision`: `allowed` is the overall outcome, `retry_after_ms` is the maximum of ineligible budgets' retry delays (snapshot advice, not a guarantee under concurrent requests), and `budgets` describes each budget in input order. Per-budget `eligible` means that budget could accept the requested weight; it does **not** mean a debit occurred when the overall request was denied. Remaining/reset represent actual state, not hypothetical charges.

Multi-key admission uses `redis.acl_check_cmd` (Redis 7.0+); this release is tested on standalone Redis 7.4.12 and Valkey 8.1.13. This is atomic with respect to competing admissions on a standalone datastore or an explicitly routed same-slot Cluster primary. Redis Lua scripts do not roll back prior writes on unexpected execution errors. A runtime error, lost response or server failure must be treated as unavailable, not automatically replayed. Partial charging is possible if the server encounters an unexpected write failure; use a dedicated, sufficiently provisioned noeviction datastore and preserve the fail-closed model. Automatic Cluster routing, cross-slot requests, multi-primary, failover durability and exactly-once semantics are not supported. See [topology helpers](docs/TOPOLOGY.md). Individual and combined calls share the same quotas.

### Policy and storage semantics

- Fixed windows begin at the first admitted request, preserve the v1 key/counter layout, and automatically expire.
- The rate budget uses a GCRA-equivalent virtual debt: each token costs `period_ms` integer units; Redis server time decays debt by `tokens` units per millisecond. This is mathematically equivalent to a continuously replenished token bucket at millisecond resolution. One engine, no duplicate token-bucket/GCRA code or floating-point state. It uses a separate versioned key.
- Exact-weight API weights are positive and cannot exceed the fixed limit or configured burst; the optional partial continuous API clamps a positive request to burst. Fixed limit <=1e9, period/window <=86,400,000 ms. Continuous rate and burst <=1e6; the full refill horizon is at most one day. All intermediate integer values are within the exact integer range of Redis's Lua numbers.
- Scope (1–64 bytes) and opaque identity (1–128 bytes) are caller-provided bounded identifiers and are stored verbatim in Redis keys; the library does not hash them. Derive tenant-scoped opaque identifiers in the application (e.g. keyed HMAC for guessable inputs), and never pass credentials or raw personal identifiers. Different policies are isolated. A static policy configuration change intentionally creates a new budget. Deploy a change deliberately; never trust an arbitrary client-provided scope or weight.
- Existing malformed counters, missing expiry, inconsistent smooth-budget TTL, future stored timestamps (clock rollback), and unexpected protocol replies fail closed while the state still exists. The fixed-window v1 counter alone cannot detect a manually shortened live TTL; expiry or missing state still cannot be distinguished from a legitimate fresh window. I/O error or ambiguous write returns `Unavailable`; do not automatically replay a mutation.
- Redis is the authority. There is no SQL or local-memory fallback. Eviction/loss of committed state may restart a budget; fixed-window boundaries and upstream server clock jumps have documented limitations. Use dedicated noeviction capacity and explicit recovery policy for strict limits. Automatic Cluster/Sentinel routing, failover/partition correctness, eviction safety and exact global guarantees are **not** claimed.

### Script cache and least-privilege Redis ACL

The library executes the fixed internal Lua script by SHA-1 address using `EVALSHA` (or `EVALSHA_RO` for inspection). A cache miss produces a typed, trusted Redis `NOSCRIPT` reply before execution and falls back exactly once to `EVAL` (or `EVAL_RO`). Warm calls transmit the 40-character digest instead of the full Lua source. No retry on permissions, timeout, disconnect, malformed reply, or an ambiguous write. The exact script digest is tested locally and against both real servers.

If upgrading an ACL-restricted client from earlier code, grant both `EVALSHA` and `EVAL`, and the needed key permissions and script commands (`GET`, `PTTL`, `TIME`, `INCRBY`, `SET`). For a read-only inspection client use `EVALSHA_RO`, `EVAL_RO`, `GET`, `PTTL`, `TIME` and read-only key permissions, not mutation permissions. Do not grant script-loading/admin access merely to use this library. Failure to grant EVALSHA is intentionally not bypassed with EVAL. Redis 7+ supports the read-only scripting commands; standalone Redis 7.4.12 and Valkey 8.1.13 are tested.

### TLS and bounded timeouts

`connect_verified(config, move roots)` refuses plaintext mode, empty CA trust stores, and zero or >60-second connect/read/write timeouts. These are individual I/O deadline settings, not an end-to-end wall-clock bound: DNS resolution and caller-supplied services have their own behavior. Use the upstream AWS-LC backend explicitly at the application's root. See [TLS probe](examples/tls-probe) and the upstream TLS documentation; Blood's wrapper is pre-alpha and not independently audited. The library does not ship custom cryptography, modify system trust stores or permit insecure fallbacks.

### Optional HTTP adapter

`blood_ratelimit_http.rejection(try consume_weighted(...))` returns an optional early HTTP response: 429 with Retry-After and relative quota headers, or generic 503 on failure. Only `.None` permits the protected handler. `with_quota` attaches safe informational headers and `Cache-Control: no-store`; it does not authenticate requests or choose user IDs. `rejection_combined(try consume_all(...))` uses the overall retry delay for 429 or generic 503; it deliberately omits misleading aggregate remaining/reset headers. The runnable [loopback HTTP example](examples/http-demo) uses a configured demo identity, not untrusted request headers, and is not a production server.

Exact sliding admission returns the same strict `QuotaDecision`. For guarded
and extended dynamic admission, explicitly pass the returned `quota` decision
(or preserve the typed error) to the adapter; merely reading an inspection
never authorizes work. Partial admission returns a separate confirmed grant,
not a strict decision. Execute only that granted amount; zero allows no work,
and its retry delay concerns one token. If the business operation must be
all-or-nothing, use strict admission instead. Never translate an ambiguous
mutation failure into a zero grant or retry.

### Trusted policy management

The optional [dynamic fixed-window API](docs/DYNAMIC.md) reads the active centrally stored policy and quota in one operation. Limit changes use a revision-checked administrative update, preserve the same actor counters and cannot silently reset the window. Existing v4 dynamic fixed-window and static APIs remain unchanged. The v4 API is fixed-only and is not accepted by the static combined-budget API.

The separate [dynamic extended v7 API](docs/DYNAMIC_EXTENDED.md) supports revisioned continuous rate and approximate sliding policy changes without resetting existing actor quota.

```blood
let initial = blood_ratelimit.ExtendedPolicy.Rate(
    blood_ratelimit.RatePolicy { tokens: 1, period_ms: 1000, burst: 10 }
)
let created = blood_ratelimit.configure_dynamic_extended(mut admin_client, trusted_scope, "api", 0, initial)?
let active = blood_ratelimit.get_dynamic_extended_policy(mut runtime_client, trusted_scope, "api")?
let decision = blood_ratelimit.consume_dynamic_extended(mut runtime_client, trusted_scope, "api", opaque_actor, 3)?
```

The algorithm kind is immutable. For continuous rate, replenishment tokens and period are fixed; only burst changes. For approximate sliding, the window is fixed; only the limit changes. Revision-checked policy updates preserve stored counters, debt and TTLs with no clamp, reset or refund. Outstanding debt or historical bucket estimates can exceed a lowered capacity: remaining clamps at zero and admission waits until the requested whole weight fits. If weight itself exceeds the current capacity, it is invalid policy, not a temporary denial. The rate reset horizon can outlast the new burst horizon because historical debt is preserved. Separate v7 persistent policy and actor keys leave v4 unchanged. Configuration and exact actor reset require separately authorized callers; peek never charges, stale revisions conflict, and missing/corrupt policy fails closed rather than automatically recreating a quota. The pure slot helper requires colocated keys and caller-owned trusted routing. No implicit migration, combined participation, partial dynamic grants or strict trailing-window claim.

An explicit [trusted-administrator reset](docs/RESET.md) deletes one exact static budget. Never expose it as an unauthenticated/public action. The separate dynamic reset is revision-guarded and never deletes the policy itself; the [exact sliding log reset](docs/EXACT_SLIDING.md) deletes only its own v5 key. No reset may be blindly replayed after an ambiguous write.

### Guarded Fixed Windows (opt-in)

```blood
let policy = blood_ratelimit.FixedPolicy { limit: 10, window_ms: 60_000 }
let decision = blood_ratelimit.consume_guarded(mut runtime_client, trusted_scope, opaque_actor, policy, 1)?
// Separately authorized operator calls only:
let state = blood_ratelimit.penalize_guarded(mut operator_client, trusted_scope, opaque_actor, policy, 3)?
let blocked = blood_ratelimit.block_guarded(mut operator_client, trusted_scope, opaque_actor, policy, 120_000)?
```

The standalone v6 guarded quota stores a bounded fixed-window count and independently expiring block in one exact key. Penalties saturate at the limit and preserve the active quota window; a block can extend, but cannot shorten, an existing block and never charges points or extends the quota window. Admission requires both quota and no active block; remaining quota can still be positive while blocked. Normal denial and read-only peek do not mutate. The stored value is bounded to 64 bytes; Redis TIME and PEXPIRETIME validate the separate deadlines and TTL. Retention is the later deadline, at most 24 hours from each successful mutation. No implicit migration or combined-budget admission is supplied. The trusted operator reset clears both components for only that exact key.

**Operator authorization is application-owned.** Redis credentials able to SET/EVAL on the same guarded key cannot distinguish runtime admission from penalty/block; use a separately authenticated control plane, narrow ACLs and never expose raw Redis access to untrusted requests. Do not automatically penalize failures or replay ambiguous admin operations. See [guarded fixed windows](docs/GUARDED.md) for the trust boundary, behavior, ACLs, failure and rollout details.

### Explicit Cluster and Sentinel compatibility

The [topology helpers](docs/TOPOLOGY.md) calculate exact Redis hash slots for existing keys, preflight same-slot combined admission/inspection, and discover a Sentinel-reported primary only from a caller-supplied trusted endpoint allowlist. Clients and authenticated TLS configuration remain caller-owned. Redirects fail closed; no automatic reconnect, command replay, cross-slot atomicity or split-brain fencing.

### Optional metrics

See [metrics and redacted diagnostics](docs/METRICS.md). The caller can opt into a bounded, identity-free outcome summary; the limiter itself never logs or emits data.

## Run local verification

Prerequisites: Blood 0.0.30, supported Clang (19.1.7 tested), Python 3, OpenSSL, curl, and a TLS-enabled Redis or Valkey server/CLI. On Linux:

```sh
blood pkg fetch
blood check --frozen
blood lint --frozen
mkdir -p build
blood build load_probe.main --release -o build/load-probe --frozen
blood build load_probe.topology.main --release -o build/topology-probe --frozen
blood build http_demo.main --release -o build/http-demo --frozen
# The first TLS build fetches the upstream archive with its pinned SHA-256.
blood build tls_probe.main --release -o build/tls-probe
blood build tls_probe.main --release -o build/tls-probe --frozen
export REDIS_SERVER="$(command -v redis-server)" REDIS_CLI="$(command -v redis-cli)"
bash scripts/verify-integration.sh
python3 scripts/topology-integration.py --backend "$REDIS_SERVER" --cli "$REDIS_CLI" --binary "$PWD/build/topology-probe"
python3 scripts/soak.py --backend "$REDIS_SERVER" --cli "$REDIS_CLI" --binary "$PWD/build/load-probe" --seconds 120
```

Use the corresponding `valkey-server` and `valkey-cli` paths for Valkey. The harness owns fresh loopback servers, verifies their process IDs, uses ephemeral test certificates, tests native HTTP sockets and stops the disposable server to exercise 503. Do not run the integration suite against live services.

GitHub CI uses pinned compiler/archive checksums and separate real Redis and Valkey jobs. See the [API contract](docs/API_CONTRACT.md), [operation and upgrade guidance](docs/OPERATIONS.md), [persistence, reconnect and recovery evidence](docs/RECOVERY.md), [roadmap](docs/ROADMAP.md), [verification](docs/VERIFICATION.md), [extended native compatibility](docs/EXTENDED_VERIFICATION.md), and [benchmark/endurance verification](docs/BENCHMARK_VERIFICATION.md). Read [CONTRIBUTING](CONTRIBUTING.md) before submitting changes and report security vulnerabilities privately according to [SECURITY](SECURITY.md).

## License

MIT.
