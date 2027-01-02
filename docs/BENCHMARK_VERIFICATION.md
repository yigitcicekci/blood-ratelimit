# Capacity workflow

The separate [native capacity verification workflow](../.github/workflows/benchmark.yml) and [one-hour endurance workflow](../.github/workflows/endurance.yml) are owned-loopback workload and resource tests, not part of every native PR job and not a production performance claim. It uses only standard Ubuntu 24.04 x86_64 GitHub-hosted runners, Blood 0.0.30, Clang 18 (generic native target), Redis 7.4.12 and Valkey 8.1.13; the Blood release archive and datastore source archives are checked against pinned SHA-256, while the runner-provided Clang 18 path and actual version are logged. No paid larger runner, managed service, credential, or existing datastore is needed. The intentionally unauthenticated loopback fixtures must run only on a trusted, isolated runner/host. PID and loopback checks guard against accidentally targeting another datastore; they are not authentication and do not protect against a malicious local peer or forged INFO response. Never direct any benchmark probe at a production or untrusted endpoint.

The short profile runs on benchmark-specific pull requests or by manual dispatch. The one-hour profile has a separate workflow: it triggers only on a pull request changing `docs/RELEASE.md` (to test the exact final release-contract candidate) or by manual dispatch. Adding its workflow file alone does not automatically schedule an hour-long run. The endurance workflow calls the same-commit benchmark workflow using GitHub's [reusable workflow mechanism](https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows), ensuring setup and fixtures do not diverge. Each datastore/profile job has its own standard GitHub-hosted runner (not guaranteed dedicated physical hardware); scenarios run sequentially within the short job, never against each other's datastore. The checkout's precise PR head or manually dispatched SHA is verified before running.

## Short profile

All timed rows are 2 seconds per worker, four native workers, three cold-script trials, and a fresh bounded noeviction datastore per row:

| Resident logical identities | Budgets per identity | Workload | Redis/Valkey memory limit |
| --- | --- | --- | --- |
| 1 | 1 | accepted | 64 MiB |
| 100 | 4 | denied | 64 MiB |
| 10,000 | 16 | mixed | 256 MiB |
| 100,000 | 1 | mixed | 256 MiB |
| 100,000 | 16 | mixed | 512 MiB |

The final row creates 1.6 million real quota keys and verifies every counter and absolute expiry. The short large-cardinality rows are capacity and exact-state checks, not a claim that every resident identity received a timed request. Reports distinguish all resident identities from those actually touched/charged. The two small rows require every identity to have been visited. An unexpected OOM or eviction fails the job rather than silently reducing the population. The fixture's configured memory limit is a datastore limit, not a runner RSS/cgroup limit.

## Matched accepted-only reference smoke

Each short datastore job also runs one sequential matched pair on that same runner with freshly owned datastores: Blood and the pinned Node reference, 100 identities × 1 fixed-window budget, four workers, 3 seconds per worker, three cold-script trials and a 256 MiB datastore limit. Both must visit every identity, verify all 100 counters and absolute expiry deadlines, run the full requested duration, admit every measured request, and report zero evictions. The warm script counts are checked independently: Blood's warm path uses EVALSHA only; the reference sends one EVAL per worker connection, then EVALSHA. The installed runner Node version (>=20) and actual npm package tree are logged. `npm ci --ignore-scripts --no-audit --no-fund` uses only the separate checked-in reference lockfile, not a Blood dependency. This is a smoke verification of matching accepted-path semantics and the fixture, not a speed ranking or a matched fault/denial-policy comparison. The one-hour profile does **not** run Node, Go or Rust.

## Matched accepted-only Blood, Go and Rust GCRA reference smoke

The short jobs additionally run four sequential matched GCRA probes on the same runner with separate fresh owned datastores (64 MiB noeviction): Blood's `consume_rate`, `redis_rate/v10@v10.0.1` with pinned `go-redis/v9@v9.0.2`, the unmodified Rust `redis-rate@0.1.1` API, and an independent fixture-only Rust GCRA script with `redis@0.29.5` (persistent connection). See the [Go reference contract](../benchmarks/go-reference/README.md) and the [Rust reference contract](../benchmarks/rust-reference/README.md).

Go 1.27.5 is installed from its [official checksum-verified Linux x86-64 archive](https://go.dev/dl/); `GOTOOLCHAIN=local`, locked-module verification, readonly vet/build, version/module build metadata, unchanged manifests and executable SHA-256 checks make the reference reproducible. Rust 1.101.0 is installed from its [official checksum-verified Linux x86-64 archive](https://static.rust-lang.org/dist/rust-1.101.0-x86_64-unknown-linux-gnu.tar.xz.sha256); separate Cargo storage, locked fetch, locked offline release build, actual compiler/dependency tree, unchanged manifest/lockfile and executable SHA-256 checks provide equivalent build traceability. The Blood GCRA probe uses the verified Blood archive and runner-provided Clang version logged above. The optional Go, Rust and Node references are not Blood runtime dependencies.

All four probes use 100 separately preseeded identities, one token per 1,000 ms, burst 50,000, seed weight 1,000 and timed weight 1; four workers must complete three seconds each without reaching the attempt cap, charge every identity, admit every measured operation, and report zero evictions. The fixture independently verifies all 100 stored states and their expiry deadlines against actual Redis time, seed state and per-identity admitted counts. Blood integer debt and theoretical arrival time must match exactly; the upstream Go and Rust reference floating-point arrival time must match within 1 ms, with the separately documented expiry precision differences. Go/Blood seed command counts must be 100 EVALSHA plus one EVAL cache population; Rust uses 101 EVALSHA (one cold miss) plus one SCRIPT LOAD. Warmed counts must be one EVALSHA per operation with no script reloads in all cases.

The connection lifecycle is an explicit measured result: Blood, Go and Rust persistent reference use one connection per worker (four during the timed phase); `redis-rate@0.1.1` opens one per invocation and also has one ownership-guard connection per worker. The fixture requires the observed Redis/Valkey connection counter delta to equal exactly the expected count for each probe. Thus the Rust library's measurements include TCP setup/teardown and cannot be used as a language/driver ranking. The persistent Rust reference is an independently written fixture script, not a production rate-limiting library; it omits Blood's additional API and safety contracts. These accepted-only observations do not imply equal storage bytes, retry rounding, denial/fault behavior, or a cross-runtime ranking. The one-hour profile runs none of the reference languages.

### Local development evidence (not final revision CI)

On the exact Blood production source of [PR #12 head `2b6af5c975f6b70f869e921ed6e8411818159c0d`](https://github.com/yigitcicekci/blood-ratelimit/tree/2b6af5c975f6b70f869e921ed6e8411818159c0d) with the prepared Go/Rust benchmark probes and extended GCRA fixture, a shared Linux x86-64 host ran two alternating sequences per real pinned datastore: first Blood, Rust library, Go, Rust persistent; then the reverse. All 16 timed trials ran 3 seconds per worker and verified all 100 real state keys and positive expiry deadlines. 299,993 measured operations were admitted, zero were denied or evicted, no attempt cap was reached, all timed script/connection counts matched, and maximum observed TAT deviation was 0.00003 ms for one Rust-library Redis trial (0 for the other 15). The negative controls also rejected wrong PID, noncanonical URI, an extra actual persisted charge with correspondingly valid adjusted expiry, and missing expiry in both Rust modes on both datastores (16/16).

These are local development results, **not the final integrated PR's GitHub CI evidence**. Both repeats are retained in the ranges below; differences in shared-host work/scheduling were substantial. Throughput is attempts per wall second; latency percentiles are sampled per-call. Worker RSS is simultaneous sampled per-process RSS sum, not allocation size.

| Backend | Probe | Req/s range | p50 ms range | p95 ms range | p99 ms range | Worker sampled RSS MiB range |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Redis 7.4.12 | Blood | 3,747–9,304 | 0.229–0.339 | 1.337–3.246 | 3.409–8.301 | 5.78–5.82 |
| Redis 7.4.12 | Go library | 2,877–8,237 | 0.236–0.569 | 1.340–4.125 | 3.442–8.490 | 28.64–38.92 |
| Redis 7.4.12 | Rust library | 1,124–3,599 | 0.593–1.427 | 4.070–11.287 | 10.495–33.322 | 7.38–7.45 |
| Redis 7.4.12 | Rust persistent | 10,240–10,853 | 0.123–0.180 | 1.237–1.307 | 2.772–3.457 | 7.41–7.56 |
| Valkey 8.1.13 | Blood | 7,892–10,423 | 0.179–0.309 | 1.312–1.473 | 3.012–3.740 | 5.82–5.82 |
| Valkey 8.1.13 | Go library | 3,143–3,312 | 0.532–0.625 | 3.716–4.060 | 7.163–8.426 | 28.64–29.13 |
| Valkey 8.1.13 | Rust library | 2,600–3,566 | 0.600–0.700 | 3.793–4.644 | 7.548–15.621 | 7.32–7.47 |
| Valkey 8.1.13 | Rust persistent | 6,327–11,489 | 0.190–0.230 | 1.207–2.347 | 2.487–5.237 | 7.40–7.52 |

These measurements do not establish production capacity, language/library superiority, or behavior under denials or faults. Actual exact-revision CI reports must be retained separately; all raw CPU/RAM/latency/command counts are emitted in each report.

## Historical exact-head short CI evidence

[PR #14 head `810e16588b9ca6d582ff330a88b358f3d2002c7d`](https://github.com/yigitcicekci/blood-ratelimit/pull/14)
passed [native CI](https://github.com/yigitcicekci/blood-ratelimit/actions/runs/53210910211)
and [short CI](https://github.com/yigitcicekci/blood-ratelimit/actions/runs/53210910189).
The Blood/Go GCRA matched pair admitted 186,063 / 214,598 operations on
[Redis](https://github.com/yigitcicekci/blood-ratelimit/actions/runs/53210910189/job/164779287833)
and 70,404 / 63,909 on
[Valkey](https://github.com/yigitcicekci/blood-ratelimit/actions/runs/53210910189/job/164779288018):
534,974 total admitted, zero denied/evicted, zero observed TAT error, all
100 states and identities checked per run. These results predate Rust integration.

[PR #15 head `c8216a8214e813d5468da04e26f35752c19d188e`](https://github.com/yigitcicekci/blood-ratelimit/pull/15)
passed both [short CI jobs](https://github.com/yigitcicekci/blood-ratelimit/actions/runs/53211583529).
The eight actual measured GCRA JSON reports are in the
[Redis 7.4.12 job](https://github.com/yigitcicekci/blood-ratelimit/actions/runs/53211583529/job/164781425432)
and
[Valkey 8.1.13 job](https://github.com/yigitcicekci/blood-ratelimit/actions/runs/53211583529/job/164781425721).
Both log the exact checked-out head above. In all eight timed runs: all four
workers completed three seconds each; no cap exhaustion; 100/100 identities
charged and state keys independently verified with valid exact-oracle expiry
deadlines; zero observed TAT error, denials or evictions. The total measured
admissions were **675,695** (seed operations not counted). Warm script
commands were exactly one EVALSHA per attempt and zero EVAL or SCRIPT LOAD.
Observed connection deltas were four for Blood, Go and Rust persistent and
admissions + four for the published Rust library (one connection per
invocation plus the worker ownership checks).

| Datastore | Probe | Admitted | Req/s | p50 ms | p95 ms | p99 ms | Worker CPU s | Worker RSS MiB | Connections |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Redis 7.4.12 | Blood | 69,375 | 23,092 | 0.176 | 0.231 | 0.286 | 1.52 | 9.25 | 4 |
| Redis 7.4.12 | Go library | 67,127 | 22,311 | 0.174 | 0.223 | 0.252 | 4.57 | 42.75 | 4 |
| Redis 7.4.12 | Rust library | 29,613 | 9,857 | 0.398 | 0.552 | 0.593 | 3.49 | 12.04 | 29,617 |
| Redis 7.4.12 | Rust persistent | 100,468 | 33,422 | 0.121 | 0.161 | 0.187 | 2.47 | 12.28 | 4 |
| Valkey 8.1.13 | Blood | 112,418 | 37,418 | 0.110 | 0.143 | 0.158 | 1.49 | 9.79 | 4 |
| Valkey 8.1.13 | Go library | 112,043 | 37,255 | 0.104 | 0.145 | 0.208 | 4.48 | 42.98 | 4 |
| Valkey 8.1.13 | Rust library | 39,724 | 13,226 | 0.294 | 0.409 | 0.446 | 3.25 | 12.62 | 39,728 |
| Valkey 8.1.13 | Rust persistent | 144,927 | 48,212 | 0.080 | 0.112 | 0.127 | 2.07 | 12.88 | 4 |

Values are rounded from the actual reports: req/s includes the timed
workload wall interval (worker launch/collection included); latency
percentiles are sampled per-call (stride six for these runs); worker CPU is
user + system seconds summed across all workers (not CPU percentage);
RSS is the peak of simultaneous sampled worker RSS sums at the fixture's
sampling interval, not allocated memory or exact peak; connections are the
observed datastore counter delta for the timed phase. Raw reports also record
datastore CPU, resident/allocated memory, script statistics and exact-state
audit. The different datastores had separate hosted runners; compare only
within matched scenarios and never infer a programming language ranking.
These are single short CI measurements per mode, not a controlled aggregate
or a production SLA. The deliberately minimal Rust persistent reference does
not implement the library's complete admission/deployment contract; the
published Rust library times its actual per-call connection lifecycle.

The #14 and #15 runs are historical exact-head evidence only.
A later release-contract candidate requires its own reviewed-tree short,
extended and endurance evidence, rather than carrying forward these
successful counts as final release results.

## One-hour profile

Each datastore gets a separate job, with only one long workload on that runner: 10,000 identities × 16 budgets (160,000 real resident keys), mixed accepted/denied traffic, 4 native workers, 3 cold-script trials and a full 3,600 seconds per worker. The verifier additionally requires that **all workers actually completed at least 3,600 seconds**, not merely requested the duration or hit a maximum-attempt cap, with zero workers reaching the explicit 50-million-attempt cap per worker (a sampling bound, not evidence of throughput), both accepted and denied outcomes, exact counter/expiry verification across every resident budget, and all 10,000 identities touched. CI timeout is 90 minutes including native setup/build, timed workload and oracle checks. A cancelled, early-stopped, partial or failed run is not long-duration evidence.

Read the [benchmark's workload and oracle contract](../benchmarks/README.md) for admission semantics, measurements, noeviction, owned fixture lifecycle and limits. The short and long profiles are not network/TLS/cluster benchmarks and have no latency/throughput success threshold. A single host run is not a cross-runtime ranking. The short matched Node smoke uses the separately locked reference only for the accepted fixed-window path, not as a normal admission dependency or a production performance comparison.

Each job logs the exact source SHA, actual architecture/compiler/datastore versions and host resources. Complete JSON results printed in GitHub CI logs and the job summary include measured request/decision counts, sampled native latency, allocated memory/RSS/CPU, duration, command statistics, and exact-state checks; retain the exact successful run links and reports with release evidence. No new stable or production support assertion follows solely from these results.
