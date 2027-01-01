# Changelog

## 0.5.0 (experimental; unreleased)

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
