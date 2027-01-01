# Changelog

## 0.2.0 (experimental)

- Backward-compatible fixed-window API and weighted charges against the same counters.
- Continuous distributed rate budget (GCRA-equivalent virtual debt/token bucket), exact bounded integer arithmetic, separate versioned key, no writes for denials.
- Verified TLS connection constructor with explicit CA roots and finite timeouts.
- Optional native HTTP response adapter and loopback example; 429 vs fail-closed 503, relative quota headers and Retry-After.
- Real Redis and Valkey test harnesses, multi-process latency/command-count measurements, TLS and HTTP failure checks, native CI.

No production-ready claim. See documented Redis persistence, clock, failover and compiler limitations.

## 0.0.1

Initial experimental atomic Redis and Valkey fixed-window prototype.
