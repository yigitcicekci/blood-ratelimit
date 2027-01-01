# Rust GCRA references (benchmark only)

The two optional Rust executables use one owned loopback Redis/Valkey instance
per run and the same accepted-only GCRA policy as the Blood and Go probes:
100 identities, one budget, 1 token per 1,000 ms, burst 50,000, seed weight
1,000, then weight 1 per request. Each worker visits identities in round-robin
order; the shared Python fixture derives every key's expected theoretical
arrival time from the actual number of successful requests, verifies the real
state and expiry, measures p50/p95/p99, throughput, sampled RSS and CPU, and
rejects incomplete duration, denied requests, evictions or unexpected script
or connection counts.

* `rust-library`: the published
  [redis-rate 0.1.1](https://docs.rs/crate/redis-rate/0.1.1/source/) API
  (`Limiter::allow_n`, no local cache; package source Git revision
  [2d835bdf1c7f4fe3817794789ea7b1598375f0c2](https://github.com/slhmy/redis-rate-rs/tree/2d835bdf1c7f4fe3817794789ea7b1598375f0c2)).
  Its API deliberately opens a new connection in every invocation. The
  reported latency and throughput include that lifecycle; it is not a
  language or driver speed comparison. No maintenance or production-readiness
  claim is made for this upstream release.
* `rust-persistent`: independently written fixture-only GCRA Lua script
  using [redis-rs 0.29.5](https://docs.rs/crate/redis/0.29.5/source/) with
  one persistent synchronous connection per worker (like Blood and Go).
  Not a third-party rate limiter or a production implementation. This
  separates driver/connection behavior from the published Rust API's
  connection-per-call behavior.

Both Rust paths use Redis server TIME, a floating-point theoretical arrival
time relative to 2017-01-01, and EX ceil(reset_after), as does the Go reference.
The Blood implementation stores integer virtual debt and timestamp and uses
millisecond expiry. The common fixture therefore checks equal logical charges,
not interchangeable persisted bytes; expiry tolerances follow each actual
encoding. Rust redis-rs's `Script` sends EVALSHA, SCRIPT LOAD and another
EVALSHA on a cold miss, rather than Go/Blood EVAL fallback. The warm path must
execute exactly one EVALSHA per attempt and zero script reloads. The fixture
checks one guard connection plus one connection per library call or one
persistent connection per worker, using real server counters.

The comparison is a small admitted-path loopback workload, not a benchmark
ranking or a comprehensive production/security comparison. Denied workloads,
transport, failover, policies beyond this one rate, and state migration are
not compared. The persistent reference omits production validation, error
typing, topology and recovery; it is only invoked on the owned fixture.
Measurements are sensitive to shared host scheduling, CPU, and network.

## Reproduce on Linux x86_64

Use the official stable [Rust 1.101.0 release](https://blog.rust-lang.org/2026/12/24/Rust-1.101.0/)
archive, verified against the [published SHA-256](https://static.rust-lang.org/dist/rust-1.101.0-x86_64-unknown-linux-gnu.tar.xz.sha256):
`1ca5a637c974ee38f38baf6d2bc697d87dc9c221579982d00b44a179f67a8858`.
Install `rustc`, `rust-std-x86_64-unknown-linux-gnu` and `cargo` from
that verified archive into an isolated path; put its `bin` on PATH.
The lockfile pins all crate versions and registry checksums.

From the repository root:

```sh
rustc --version
cargo --version
cargo fetch --locked --manifest-path benchmarks/rust-reference/Cargo.toml
cargo build --release --locked --offline --manifest-path benchmarks/rust-reference/Cargo.toml
git diff --exit-code -- benchmarks/rust-reference/Cargo.lock
```

Using the same trusted local Redis 7.4.12 or Valkey 8.1.13 executable as the
Blood/Go benchmark (the fixture starts/stops its own instance, no existing
server is used):

```sh
python3 scripts/benchmark-gcra-reference.py --reference rust-library \
  --backend "$REDIS_SERVER" --binary benchmarks/rust-reference/target/release/gcra-rust-library \
  --seconds 3 --workers 4
python3 scripts/benchmark-gcra-reference.py --reference rust-persistent \
  --backend "$REDIS_SERVER" --binary benchmarks/rust-reference/target/release/gcra-rust-persistent \
  --seconds 3 --workers 4
```

Run the same-length Blood and Go references sequentially on the same host,
alternating order and retaining raw JSON. Report all repetitions, not the
best result. Neither Rust dependency is used by the Blood packages, the
normal native tests or the one-hour endurance profile.
