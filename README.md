# blood-ratelimit (experimental prototype)

Redis-backed, fixed-window request budgets for the Blood language. This prototype uses the official Blood Redis client and an atomic Lua operation; multiple processes share one counter. It is not yet a published package or a production-ready release.

## Requirements

- Blood 0.0.30, a supported Clang compiler (19.1.7 tested).
- Redis or Valkey, standalone, disposable test instance. Never run integration tests against production.
- Python 3 and a Redis-compatible CLI for the optional multi-process integration harness.

## API

`blood_ratelimit.consume(mut client, scope, identity, limit, window_ms)` returns a typed `Decision { allowed, remaining, reset_ms }` or an error. The caller owns the connection and chooses the TLS provider. `scope` must be a stable policy namespace; `identity` must be an opaque, bounded actor identifier, not a secret, raw IP address, or direct personal identifier.

- Window starts on the first admitted request. Expiration is Redis server time. Denials do not update the count or expiry.
- Limit: 1–1,000,000,000; duration: 1–86,400,000 ms. Scope: 1–64 bytes; identity: 1–128 bytes.
- A change to quota/duration creates a distinct key and thus a fresh budget. Roll out policy changes deliberately.
- A malformed or non-expiring existing counter is rejected. Connection loss or ambiguous write returns Unavailable; do not automatically retry a mutation.
- Standalone Redis only for this prototype. A lost or evicted counter can restart the window. For strict budgets, use a dedicated noeviction instance, reliable persistence, operational monitoring and fail-closed recovery procedures. Failover, cluster routing, distributed monotonicity, and multi-key guarantees have not been established.
- Fixed windows may allow bursts near rollover. GCRA and multi-policy atomic decisions are future work.
- TLS usage is delegated to the application's explicitly chosen provider. Native TLS integration is not verified yet; the current examples are local plaintext only. Blood itself is pre-alpha.

## Test and build

Start a **disposable local** Redis instance on port 16379; for example:

```sh
docker run --rm -p 127.0.0.1:16379:6379 redis:7.4.12
```

Then:

```sh
blood pkg fetch
blood check --frozen
blood lint --frozen
BLOOD_NO_VERDICT_CACHE=1 blood test --engine native --frozen
mkdir -p build
blood build load_probe.main --release -o build/load-probe --frozen
python3 scripts/multiprocess.py --binary build/load-probe --redis-cli redis-cli
```

The harness starts 20 and 100 native processes (five requests each), uses a fresh namespace per trial, and checks the actual Redis counter after each run. It reports end-to-end process duration, not isolated Redis latency or production throughput. The integration test URL defaults to 127.0.0.1:16379; override it via BLOOD_RATELIMIT_REDIS_URL only for dedicated test instances. CLIENT KILL targets the test's own connection.

See [roadmap](docs/ROADMAP.md) for release gates.
