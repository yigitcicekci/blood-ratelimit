# Optional Go matched GCRA accepted-path reference

This independent benchmark uses `redis_rate/v10@v10.0.1` with the exact
`go-redis/v9@v9.0.2` dependency declared by that release (pinned `go.mod` and
`go.sum`). It is **not** a runtime dependency of the Blood limiter, not a
claim about other driver versions, and does not require changing the Blood
package manifests or the fixed-window benchmark. It uses the same reviewed
Linux owned-datastore/worker accounting harness as the capacity lab.

Install a trusted Go compiler using the upstream [release downloads and
checksums](https://go.dev/dl/). The Linux x86-64 reference SDK for this lab is
Go **1.27.5**, official archive `go1.27.5.linux-amd64.tar.gz`, SHA-256
`174b28eaedab04ef98bf14ee72d24122d14f66fcde618c76028b61d9f88fff91`.
Verify the archive before installing/executing it. Go's module mirror and
checksum database verify the locked module contents; do not bypass checksums.
Use `GOTOOLCHAIN=local` to prevent a silent compiler change, and record
both toolchains and exact probe builds.

From repository root with verified Blood 0.0.30 and Go toolchains:

```sh
mkdir -p build
blood pkg fetch
blood build load_probe.gcra_benchmark.main --release -o build/gcra-blood-probe --frozen
(cd benchmarks/go-reference && GOTOOLCHAIN=local go mod download && go mod verify && \
    GOTOOLCHAIN=local go build -mod=readonly -trimpath -o ../../build/gcra-go-reference .)
go version -m build/gcra-go-reference

# Run sequentially on the same isolated host/backend; repeat with reversed order.
python3 scripts/benchmark-gcra-reference.py --reference blood --backend "$REDIS_SERVER" \
    --binary build/gcra-blood-probe --seconds 5 --workers 4
python3 scripts/benchmark-gcra-reference.py --reference go --backend "$REDIS_SERVER" \
    --binary build/gcra-go-reference --seconds 5 --workers 4
```

Use the exact checksum-verified Redis 7.4.12 and Valkey 8.1.13 versions from
the project CI. The harness accepts only a trusted local server executable,
starts a fresh loopback-only nonpersistent process with a 64 MiB noeviction
memory cap, and checks the process ID before mutations. Each probe independently
checks the canonical loopback URL and owned PID before measured work. It never
accepts an existing remote datastore URL.

## Matched logical semantics and independent audit

- Exactly 100 identities, one GCRA policy per identity, one token per 1,000 ms,
  burst 50,000 tokens, preseeded by each library's actual API with 1,000 tokens
  charged per identity. Timed operations all charge weight 1.
- Both probes use one connection per worker and sequential public API calls
  (`blood_ratelimit.consume_rate` vs `redis_rate.Limiter.AllowN`); the Go
  client is configured with pool size 1 and automatic command retries disabled.
  Both use verified endpoint process identity and a warmed script cache.
- A deterministic attempt cap ensures every identity's maximum theoretical
  charge is at most the burst, even with no refill. All workers must actually
  run the requested duration (1–30 seconds), not reach the cap, and all 100
  identities must have been charged. No denial is considered success.
- The seed creates positive debt large enough that it cannot drain during the
  run. The independent fixture proves this from actual Redis TIME samples
  before/after and the earliest initial theoretical arrival time (TAT);
  this excludes the clamp-to-zero branch from the model. The seed commandstats
  must be one EVALSHA per seed call and one fallback EVAL across all 100 seeds;
  the timed phase must use exactly one EVALSHA per actual operation.
- For each identity, the oracle derives admitted count from all worker schedules
  and verifies every actual stored state independently. Blood's persisted
  integer debt + millisecond timestamp must match its expected exact deadline
  and exact debt arithmetic. Go's stored TAT is a floating-point number of
  seconds relative to 2017-01-01; conversion to absolute milliseconds must
  match the same logical seeded TAT + one second per measured admission,
  within 1 ms tolerance. Actual expiry deadlines are checked separately:
  Blood stores millisecond virtual-debt TTL (±2 ms observation tolerance),
  while upstream Go uses SET EX ceil(reset_after) and can retain a key up to
  one second past its virtual-debt drain time (with ±2 ms tolerance).
- No evictions or unexpected keys are allowed, and all 100 keys' final state
  and expiry are individually inspected outside the timed interval. The actual
  seeded state is read independently; it must agree with the seed weight and
  Redis-time call bounds before any measured run.

These policies have the same logical emission interval, burst capacity and
admitted weight, but are not identical time domains or serialized storage
contracts. Go's implementation uses microsecond time and floating-point TAT;
Blood uses integer milliseconds and bounded virtual debt. The upstream
Go key is `rate:bench:id-N`, while Blood includes its policy in a length-framed
key. Do not claim equivalent byte-for-byte state, expiry precision, rounded
remaining/retry results or behavior around token boundaries. No denial-heavy,
fault-injection, multi-budget, or sliding/fixed comparison is inferred from
this accepted-only GCRA fixture.

## Measurement and limitations

The existing capacity harness records warm script command counts, exact
attempt/accepted totals, per-worker duration, sampled API latency p50/p95/p99,
wall throughput (including process lifecycle), datastore CPU/memory/RSS,
worker CPU and sampled simultaneous RSS. Seeding and audit reads happen
outside measurement. The reference excludes a cold-cache timing comparison
to avoid conflating different short-lived key representations or expiry
precision; a controlled seed verifies the actual cache miss and warm calls.

Compare sequential alternating trials on the same isolated host, repeat,
and record actual JSON. Short local observations are correctness and
reproducibility evidence, not a speed ranking or an extrapolation to production,
other Go/Redis client versions, multi-node failover, TLS or network behavior.
