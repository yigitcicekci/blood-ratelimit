# Changelog

## 1.0.0-rc.1 (experimental release candidate)

- Freeze the reviewed public API and Redis storage contract; this is a release candidate, not a stable or production-ready release. The 0.9.0 development work below is included.
- Add pinned accepted-path Node, Go and Rust reference verification with explicit limitations, and require exact candidate compatibility, capacity and endurance evidence before publication.

- Add an opt-in bounded weighted exact sliding-window log, separate v5 key family, read-only inspection, exact scoped reset and pure Cluster slot calculation. The existing approximate v3 counter and all v1–v4 APIs and data remain unchanged.
- The exact API is standalone, not a combined-budget policy. Caps: 1,024 whole units, 24-hour window and 22,528 encoded bytes per budget. No silent migration, replay or durable failover claim.
- Add real exact-window weighted model, contention, expiry, ACL, script-cache and lost-response tests to shared native verification; external consumer smoke checks the new public type and slot helper.
- Add optional standalone v6 guarded fixed windows: trusted saturating penalties, independently expiring, non-shortening blocks, read-only inspection and exact scoped reset of both components. Existing v1–v5 APIs and storage are unchanged; switching to guarded selects a new key, not an implicit migration.
- Guarded native fixtures verify real concurrent administrator writes, independent deadline/TTL semantics, nonmutating denial and peek, and warm/cold committed penalty response loss plus no-replay OOM. Operators require service-side authorization; Redis mutation ACLs alone cannot distinguish operation modes on the same key.
- Add optional atomic continuous `consume_rate_at_most` with whole-token `PartialQuotaDecision`; a positive request clamps to burst, zero grant never mutates debt or TTL, retry on zero describes one token. No partial combined admission, new key, migration or automatic write replay; existing strict v2 operations retain their semantics.
- Reuse the independently built v0.7 probe in native/extended upgrade jobs to verify old/new/old shared v2 state, exact contending partial grants and committed-response loss with no replay on real Redis/Valkey.
- Add opt-in v7 revisioned dynamic rate/approximate-sliding policy configuration, admission, read-only inspection, exact revision-guarded reset and same-slot validation. Rate replenishment tokens/period and sliding window/kind are immutable; burst/limit CAS changes preserve actor counters and TTLs. Historical debt may exceed a lowered cap, without reset, refund or reinterpretation. Original v4 dynamic fixed and all static policies are unchanged.
- Integrate real v7 CAS/contended admission across live revisions, prior-writer capacity and corruption checks, scoped ACL/reset, and committed response-loss fixtures for update/consume/reset with no replay. No partial dynamic or combined dynamic admission, implicit migration or durable failover guarantee.
- Integrate real v1–v4 controlled AOF restart, stale native connection, read-only replica, committed timeout, authentic older-state rollback, isolated replication-relay cut, manual promotion and persisted old-primary return fixtures. Document caller-owned bounded connection and recovery lifecycle; valid stale state and lost counter continuity are not automatically detectable. No production API/storage changes or host-failure durability claim.
- Add opt-in extended compatibility and reproducible capacity/reference/endurance verification workflows. Advertise only evidence from actual exact-revision runs; Blood 0.0.30 and this candidate remain experimental.

## 0.8.0 (experimental; development milestone)

- Document the public API, Redis data and operational contract; add pinned v0.7/candidate upgrade and rollback checks on real Redis and Valkey, and release metadata verification.
- Add private vulnerability reporting, contribution guidance and a release/support policy. Pin both source packages and example manifests to the same candidate version, with a CI metadata check.
- Keep the existing pinned Blood toolchain and fail-closed model; no stable/production or broader topology support claim.

## 0.7.0 (experimental; development milestone)

- Redis Cluster slot calculation and explicit same-slot combined admission/inspection checks, no key-format migration or automatic redirect.
- Read-only Sentinel primary discovery against a caller-supplied trusted endpoint allowlist and observed primary role; no automatic reconnect, write replay or failover durability guarantee.
- Native Cluster and controlled Sentinel topology fixtures plus bounded mixed-budget soak on standalone Redis/Valkey.

## 0.6.0 (experimental)

- Centrally stored dynamic fixed-window policies, revision-checked create/update, authoritative configuration read, stable counter keys, and no quota reset when the limit changes.
- Exact, caller-authorized static quota reset; revision-guarded dynamic counter reset. No wildcard deletion, global reset, unauthenticated HTTP management surface, or automatic retry.
- Native Redis/Valkey revision, tenant isolation, ACL, mutation, corruption and contention checks. Existing v1–v3 static policies remain compatible.

## 0.5.0 (experimental)

- Use EVALSHA/EVALSHA_RO and fall back to the matching source script only on typed NOSCRIPT. No retries on permissions or ambiguous responses. Restricted ACLs must explicitly allow the new commands.
- Read-only `peek` and `peek_all` observe quota without admission or extension, enforced by Redis read-only commands.
- Weighted approximate Sliding Window Counter with bounded integer arithmetic, separate v3 keys, and combined mixed-policy admission.
- Real cold/warm cache checks, response-loss/timeout no-replay regressions, and native mixed-budget/peek/sliding contention tests.

## 0.4.0 (experimental)

- Optional fixed-cardinality metrics with redacted diagnostic outcomes.
- Independent native verification of the combined API and new metrics.
- Fixed the upstream Redis/Valkey test-fixture build graph: both binaries now build through a single recursive make invocation, with actionable error logs.

## 0.3.0 (development milestone)

- Atomic multi-budget admission of up to 16 distinct fixed-window and continuous rate budgets, sharing existing single-budget keys.
- All normal denials leave every budget unchanged; strict preflight and duplicate-key checks before writes.
- Combined HTTP rejection uses aggregate Retry-After, without false aggregate remaining/reset information.
- Explicit standalone-only and unexpected runtime failure limitations.

## 0.2.0 (experimental)

- Backward-compatible fixed-window API and weighted charges against the same counters.
- Continuous distributed rate budget (GCRA-equivalent virtual debt/token bucket), exact bounded integer arithmetic, separate versioned key, no writes for denials.
- Verified TLS connection constructor with explicit CA roots and finite timeouts.
- Optional native HTTP response adapter and loopback example; 429 vs fail-closed 503, relative quota headers and Retry-After.
- Real Redis and Valkey test harnesses, multi-process latency/command-count measurements, TLS and HTTP failure checks, native CI.

No production-ready claim. See documented Redis persistence, clock, failover and compiler limitations.

## 0.0.1

Initial experimental atomic Redis and Valkey fixed-window prototype.
