# Roadmap

The project focuses on distributed budgets, not a new general-purpose Redis client or job queue. Official Blood ratelimit is in-process; BloodMQ already exists.

| Milestone | Scope | Acceptance |
|---|---|---|
| 0.0.1 (done) | Native Blood fixed-window API, real standalone Redis, typed fail-closed results, TTLs | Native integration tests; separate-process concurrent requests; no silent fallback |
| 0.1.0 (done) | Supported TLS backend, Valkey parity, repeatable CI, HTTP adapter and release packaging | Certificate and hostname rejection tests, 429/503 and Retry-After tests, real Redis/Valkey matrix, reproducible benchmark |
| 0.2.0 (merged) | Weighted requests and GCRA/token bucket | Property tests for bounds and integer arithmetic plus contention and expiry; compare latency/cost |
| 0.3.0 (implemented) | Atomically combine applicable budgets | All-or-nothing quota debit, tenant isolation, explicit cluster slot constraints |
| 0.4.0 (implemented) | Optional metrics and redacted diagnostics | No raw actor identifiers, bounded metrics cardinality, resource profiling |
| 0.5.0 (implemented) | EVALSHA, read-only quota inspection, sliding window counter | Real NOSCRIPT and response loss tests, no replay, read-only enforcement, weighted bucket/boundary/model checks |
| 0.6.0 (implemented) | Central dynamic fixed-window policies and exact administrator reset | Revision compare-and-set, stable counters, no wildcard deletion, real ACL and concurrent update checks |
| 0.7.0 | Explicit Cluster/Sentinel compatibility and topology/load tests | Same-slot keys, fail-closed topology changes; no cross-slot atomicity claims |
| 0.8.0 (merged; experimental) | Public API/storage contract, upgrade/rollback and resource safety, release readiness | Real v0.7 → candidate compatibility checks, fail-closed resource failures, release metadata and disclosure/contribution policy |
| 0.9.0 (development milestone) | Representative performance/capacity, transport/topology robustness and selected optional algorithms including bounded exact sliding, guarded penalty/block, partial continuous grants and extended dynamic rate/sliding | Real standalone v5 weighted boundary/state, v6 trusted-admin deadline/contended state and partial v2 mixed-generation grant and v7 capacity-revision/debt/bucket tests, unchanged earlier schemas, verified accepted/denied and multi-identity load, broader exact-pin compatibility matrix, controlled v1–v4 persistence/reconnect/rollback tests, longer soak, genuine integration feedback |
| 1.0.0-rc.1 (release candidate) | Freeze API and storage guarantees; repeat migration and failure tests, external security review | Document support and exclusions; no unsupported stable claims |
| 1.0 (not ready) | Stable public API when Blood and the library are ready | Applicable upstream stable/verified transport gate, compatibility and failure-mode review; no promises based on pre-alpha compiler ownership checking |

Do not add distributed locks, idempotency middleware, queueing, dashboards or a framework as part of the initial scope. Reassess later only if concrete users need them.

## First release test requirements

- Invalid input, malformed replies, wrong key state, exact limit under contention.
- Expiry, clock/TTL boundary, network disconnect and no ambiguous-write replay.
- Both standalone Redis and Valkey; explicit noeviction/persistence behavior documented.
- TLS certificate and host validation; no fail-open behavior.
- HTTP 429 vs 503, reset/Retry-After, typed errors without sensitive details.
- Real benchmark of request latency, errors, memory, Redis operations. Do not conflate process start time with request latency.

## Implementation status

- The v0.1.0 prerequisites (verified-TLS constructor and integration fixtures, HTTP adapter and real socket demo, unprivileged Redis/Valkey CI) are included in the v0.2.0 development branch.
- Weighted fixed-window updates retain the v0.0.1 key/counter contract. The continuous budget implements the equivalent GCRA/token-bucket transition with exact bounded virtual-debt units and Redis time; no second copy of the algorithm.
- v0.3.0 now admits up to 16 distinct existing fixed-window or rate budgets in one standalone Redis/Valkey Lua transition. Normal denial never consumes any budget. Do not imply independently consuming multiple policies is atomic, or that Redis rolls back unexpected script write errors.
- v0.4.0 adds optional caller-owned counters and redacted outcome labels, an HTTP combined-admission adapter, and a reliable TLS fixture build graph. The first experimental feature roadmap is implemented; publication remains a separate decision.
- v0.5.0 adds safe cached-script execution, read-only inspection and an approximate weighted sliding-window counter. Existing fixed/rate keys do not change; restricted ACL deployments need explicit additional script abilities.
- v0.6.0 provides central fixed-window policy updates without counter resets and explicit authorized exact-key resets. Dynamic policy configuration is durable control-plane data; missing state fails closed, and no static key migration is implicit.
- v0.7.0 adds caller-owned topology discovery/slot validation and real Cluster/Sentinel fixtures, without replacing upstream Redis client routing or claiming partition-safe quota durability.
- The v0.9 candidate adds the standalone [bounded exact sliding log](EXACT_SLIDING.md) with a separate v5 key family, no combined-budget guarantee or implicit migration of an existing quota. Its exact cost scales with the bounded limit. Native verification exercises both datastore engines; the extended and endurance workflows remain evidence gates, not broader support claims.
- The v0.9 candidate also adds the opt-in [guarded fixed window](GUARDED.md) with v6 keys, trusted saturating penalties and independent block deadline. No combined-budget support or automatic migration; separate service authorization remains essential because same-key Redis write credentials cannot distinguish runtime/admin operations. Real guarded contention, nonmutation and response-loss/OOM checks extend the shared native fixture.
- The v0.9 candidate adds optional [atomic partial continuous admission](PARTIAL.md) against the exact existing v2 debt/TTL key, with zero-grant nonmutation and no mixed partial semantics. Older strict callers share its state; actual v0.7/partial/v0.7 tests reuse the independently built compatibility probe.
- The v0.9 candidate adds [extended dynamic rate and approximate sliding policies](DYNAMIC_EXTENDED.md) with independent v7 stable keys and revision CAS. Rate replenishment tokens/period and sliding window/kind are immutable; only burst/limit may change and actor debt/buckets persist, including temporary over-capacity states. Shared native verification exercises independent live-revision contention and committed response loss, without claiming dynamic combined/partial or durable global admission.
- The v0.9 candidate extends shared native verification with [persistence and recovery evidence](RECOVERY.md): controlled AOF-backed process restart, stale client, read-only replica, committed timeout, deliberately restored older valid state and an isolated relay partition with manual promotion/old-primary return. These are limitation-aware v1–v4 tests with caller-owned lifecycle guidance, not new production APIs, host-failure or automatic failover guarantees.
- Stable 1.0 is deliberately gated on upstream Blood maturity and a supported deployment/upgrade policy. Current tests do not promise automatic Redis Cluster routing, failover durability, eviction safety, or production-grade behavior. See [release and support policy](RELEASE.md) for publication gates and the tested matrix.
