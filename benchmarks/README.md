# Capacity and cold-cache lab

This is a **synthetic, Linux, loopback-only fixed-window capacity lab**, not a
production benchmark or an SLA. It uses the project's native Blood 0.0.30
library with disposable Redis/Valkey processes, and Python's standard library
for the fixture/oracle (no benchmark or production package dependencies for
the native Blood lab; optional Node, Go and Rust references have isolated pinned dev packages).

Run the intentionally unauthenticated loopback fixtures only on a trusted,
isolated runner/host. The loopback and expected-PID checks prevent accidental
endpoint reuse; they are not authentication and do not protect against a
malicious local peer or forged INFO response. Never target a production or
untrusted datastore with these probes.
Record the Git commit, toolchain/checksum, executable versions, host resources,
and each run's JSON alongside results. A different host or datastore build is not
a controlled comparison.

## Build and run

Use the exact verified Blood and TLS-enabled Redis 7.4.12 / Valkey 8.1.13
builds described in the project's CI; run `blood pkg fetch` before frozen builds
if needed. From the repository root:

```sh
mkdir -p build
blood build load_probe.benchmark.main --release -o build/benchmark-probe --frozen

python3 scripts/benchmark-capacity.py \
    --backend /absolute/path/to/redis-server --binary build/benchmark-probe \
    --identities 100 --budgets 4 --workload mixed --seconds 10
```

Set `--backend` to the verified `valkey-server` executable for an independent
Valkey run. Each scenario creates a new datastore, verifies its process ID on
loopback before the first mutation, disables persistence, and deletes only
owned temporary fixture state. No existing datastore URL is accepted. Each probe also accepts only a canonical local URL and verifies the fixture's
process ID before it starts measured calls. Database operations and script
flushes target only the owned fixture.

Available parameters:

- `--identities 1|100|10000|100000` logical identities, **all** prepopulated.
- `--require-all-identities` fails if measured worker requests did not visit
  every preseeded identity. The report always distinguishes resident cardinality
  from touched identities/admitted identities; a short large-memory scenario may
  visit only part of the resident set.
- `--budgets 1|4|16` distinct budgets for each identity, same fixed policy and
  same bounded atomic `consume_all` API even for one budget.
- `--workload accepted|denied|mixed`.
- `--seconds 1..3600` per worker; `--workers 1..16` (default 4).
- `--max-attempts-per-worker` optional bounded stop condition. The default total
  cap is 250,000 attempted requests per requested second, distributed across
  workers; total attempts must stay below the quota. The report says whether
  the workers really completed the requested duration. **A cap-limited run is
  not proof of the requested duration.**
- `--cold-trials 1..100` isolated fresh-key and cold-script calls per scenario.
- `--max-memory-mib 32..1024` (default 256) configures Redis/Valkey
  `maxmemory` with `noeviction`. This is a datastore memory bound, not an
  operating-system RSS or cgroup bound.

The 100,000-identity × 16-budget scenario creates 1.6 million real quota keys.
Run it separately on an isolated host with sufficient memory and time (e.g.
explicitly raise the limit to 512 MiB if supported by the available RAM). The
fixture processes seeds and verification in 512-key chunks; OOM/noeviction is a
test failure, not permission to silently drop identities, shrink the workload
or evict quota state. Do not launch multiple capacity scenarios concurrently
when comparing measurements.

Example short validation across all three decision mixes and key-count
dimensions (repeat for Valkey):

```sh
for spec in '1 1 accepted' '100 4 denied' '10000 16 mixed'; do
    set -- $spec
    python3 scripts/benchmark-capacity.py --backend "$REDIS_SERVER" \
      --binary build/benchmark-probe --identities "$1" --budgets "$2" \
      --workload "$3" --seconds 1 --cold-trials 3
done
```

A complete experimental matrix has 36 scenarios per backend (4 cardinalities ×
3 budget counts × 3 workload mixes); execute sequentially with the same host
configuration and repeat trials before assessing trends. Keep short cases in
ordinary CI and keep larger matrix runs and a one-hour experiment manual.
A potential one-hour lab invocation (not an assertion that a one-hour run has
already executed):

```sh
python3 scripts/benchmark-capacity.py --backend "$REDIS_SERVER" \
    --binary build/benchmark-probe --identities 100 --budgets 4 \
    --workload mixed --seconds 3600 --workers 4
```

## Admission and state oracle

Every resident logical identity has one real key per budget. The independent fixture sets
count 1 and a common absolute expiry deadline 24 hours ahead. Every policy has
limit 1 billion and a 24-hour fixed window. Measured windows never expire;
therefore the exact accepted counts can be calculated independent of worker
order and wall-clock scheduling.

- **Accepted:** every request charges weight 1 to all budgets; the total
  configured attempt cap ensures these requests fit.
- **Denied:** the last budget charges a weight equal to its limit and already
  contains the seeded token, so it must reject on every request. Any earlier
  budget would otherwise accept. This detects partial debits in multi-budget
  normal denial.
- **Mixed:** alternate one accepted then one denied request on the same
  identity. Each worker visits logical identities in deterministic round-robin
  order, starting at a distributed offset. In the one-identity case this is
  still a real mixed workload without introducing a second quota key.

Both each native response and the independent Python arithmetic model must
agree on the workload outcome. After timed production of all requests, **every**
key's counter and absolute expiry (PEXPIRETIME) must match the separately
computed oracle, the count of keys must equal identities × budgets, zero
evictions are allowed, and the script commandstat delta must equal exactly one
warm EVALSHA per Blood operation (the optional Node driver differs; see below). No individual key check is sampled.

The Blood cold experiment performs a fresh-key request after a cache flush on the
owned datastore; every trial checks one EVALSHA miss, one fallback EVAL and
one new token per budget before removing only those cold fixture keys. The
final trial leaves the script cache warm. All timed capacity operations access
preseeded keys with the script already warm; cold and existing-key measurements
are not combined.

## Interpreting results

The JSON contains attempted/admitted/denied calls, actual per-worker elapsed
seconds, overall wall throughput including worker startup/collection, sampled
native API latency p50/p95/p99 (nearest rank), command counts, logical
cardinality, actual key count, datastore allocated-memory/RSS/peak snapshots,
datastore CPU user/system seconds, workers' combined process CPU seconds, and sampled simultaneous worker RSS. Latencies time only the
native limiter call, not process startup, seed writes, key/budget construction
or after-run verification; throughput includes request construction and
worker process lifecycle. Memory snapshots refer to separate concepts, not
additive totals. Datastore peak is its process-lifetime high-water mark,
including warm-up and seeding. Client RSS is a 50 ms sampled sum, not exact
peak RSS; it is null if the fixture cannot sample process RSS. Samples are bounded per worker at 32,768 using a reported fixed
stride derived from its attempt cap; smaller runs may have too few samples
to make a robust tail estimate. The independent verification reads are outside
the measured capacity interval.

The accepted-heavy fixed policy tests warm counter increments, not an
unbounded production traffic mix. Denied requests intentionally reject via
weight and do not advance a counter, not via a replenishment delay. The mixed
case is deterministic and exactly 50% in complete pairs, not random traffic.
The test does not simulate TLS network delay, an untrusted endpoint, eviction
recovery, clusters, other machines, multiple regions, or production load.

### Optional matched Node accepted-path reference

The optional comparator is isolated under `benchmarks/node-reference` with
Node 20+, `rate-limiter-flexible@11.10.0` and `ioredis@6.2.0` pinned via their
package lock. It is not a Blood package dependency, and ordinary Blood CI does
not require installing it.

```sh
(cd benchmarks/node-reference && npm ci --ignore-scripts)

# Same fixture, same key bytes, fixed quota/TTL, identities, workers, duration
# and seed/final-state oracle. Run sequentially, repeat, and alternate ordering.
python3 scripts/benchmark-capacity.py --backend "$REDIS_SERVER" \
  --binary build/benchmark-probe --identities 100 --budgets 1 \
  --workload accepted --seconds 10 --workers 4

python3 scripts/benchmark-capacity.py --engine node-reference --backend "$REDIS_SERVER" \
  --binary benchmarks/node-reference/probe.cjs --identities 100 --budgets 1 \
  --workload accepted --seconds 10 --workers 4
```

One verified loopback connection per process; Node's offline queue, reconnect,
automatic resend and automatic pipelining settings are disabled for this fixture.
The comparison does not claim or test equivalent fault-handling behavior. Its fixed-window
accepted path uses exactly the same raw counter key bytes/identity and 24-hour
expiry as Blood; the Python harness checks the same exact key count, per-key
counter/expiry oracle and zero-eviction invariants. Both time the actual public
limiter API call after request input construction, and measure overall wall
throughput separately. The Node driver loads a script with EVAL on the first
use of each connection, even if the server had cached it; it then uses EVALSHA
on subsequent calls. The cold comparison records one EVAL for its reference
trial and EVALSHA→EVAL for Blood. The globally warm capacity commandstats
therefore expect one EVAL per new Node worker and one EVALSHA for every
subsequent operation. These connection/driver distinctions are measured,
not normalized away.

This comparator intentionally **rejects multi-budget, denied and mixed modes**.
The pinned Node library's default script increments the counter before the
library decides whether to allow an over-limit request (see the exact npm
[11.10.0 package](https://registry.npmjs.org/rate-limiter-flexible/-/rate-limiter-flexible-11.10.0.tgz),
`lib/RateLimiterRedis.js` and `lib/RateLimiterStoreAbstract.js`).
That behavior is not equivalent to Blood's normal-denial no-debit contract.
[Go's `redis_rate`](https://github.com/go-redis/redis_rate) implements GCRA
rather than this fixed-window workload; its separate matched comparison uses
a timing/refill oracle described below. Neither library comparison implies
interchangeable multi-budget all-or-nothing semantics.

No cross-language speed ranking follows from one local run. Pin the package
lock and runtime/compiler versions, use the same isolated host/datastore
build, execute workloads sequentially in alternating order, and repeat trials
to assess variability. Do not compare Node reference timings against Blood's
denied, mixed or multi-budget measurements.

### Optional matched Go accepted-path GCRA reference

The isolated [Go reference lab](go-reference/README.md) compares only the
accepted single-budget GCRA path with pinned `redis_rate/v10@v10.0.1`,
`go-redis/v9@v9.0.2` and official checksum-verified Go 1.27.5. It uses its
own independent time/debt/TAT and expiry oracle, not the fixed-window counter
oracle above. Run the native Blood and Go probes sequentially on the same
host and separately owned datastore instances; short benchmark CI includes
these with both Rust GCRA references, 100 identities, four workers and three seconds per
worker, while the one-hour profile remains Blood-only. The compiler/module
versions, executable hashes, actual duration, all 100 states and expiry
deadlines, and zero denials/evictions are verified. Consult the
[Go fixture instructions](go-reference/README.md) for exact commands,
millisecond tolerance, different storage/key representations and limitations.
No speed ranking, denial-path or fault-handling equivalence follows.


### Optional matched Rust accepted-path GCRA references

The isolated [Rust reference lab](rust-reference/README.md) uses official
checksum-verified Rust 1.101.0, `redis-rate@0.1.1`, and `redis@0.29.5`
locked by Cargo. The first mode exercises the unmodified published Rust
limiter, including its per-call connection creation. The second uses an
independent fixture-only GCRA script and one persistent synchronous
connection per worker, as Blood/Go do. Both use the same 100-identity,
single-budget accepted GCRA policy, real server TIME and independent
per-identity TAT/expiry oracle as the Go comparison. Rust seed uses
`EVALSHA` / `SCRIPT LOAD` fallback; the warmed path is exactly one
`EVALSHA` per attempt, no reload. The actual server connection counter is
verified as attempts plus four for the library or four for the persistent
reference. No Rust code or crates are part of Blood runtime or endurance.

Use the exact reproduction commands and version pins in the
[Rust fixture instructions](rust-reference/README.md). Run all four GCRA
probes sequentially and repeat with alternating order on fresh owned
datastores. A shared host produced variable measured throughput across
repetitions; see the [actual local development ranges and CI contract](../docs/BENCHMARK_VERIFICATION.md#local-development-evidence-not-final-revision-ci).
Neither the different Rust connection lifecycle nor a deliberately minimal
fixture-only script justifies a language performance ranking. No comparison
against the Node fixed-window workload, multi-budget, denial, topology,
security or recovery guarantees is implied.
