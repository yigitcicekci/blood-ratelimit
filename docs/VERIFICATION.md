# Prototype verification — 2027-01-01

Source: this package, Blood 0.0.30 compiler archive SHA-256 verified against the official release; Clang 19.1.7 from Debian authenticated package metadata. Redis 7.4.12 and Valkey 8.1.13 source archives checksum verified from their official hash repositories and built locally. Disposable servers bound only to loopback with persistence disabled; no live service modified.

Final clean-source runs:
- blood check --frozen: pass.
- blood lint --frozen: zero findings.
- blood build load_probe.main --release --frozen: pass.
- Native test suite, verdict cache disabled: Redis 6/6 passed; Valkey 6/6 passed (2 reply validation and 4 real-server tests per run).

Native multi-process harness (five requests per process):
| Datastore | Processes | Requests | Accepted | Denied | Stored counter |
|---|---:|---:|---:|---:|---:|
| Redis 7.4.12 | 20 | 100 | 10 | 90 | 10 |
| Redis 7.4.12 | 100 | 500 | 10 | 490 | 10 |
| Valkey 8.1.13 | 20 | 100 | 10 | 90 | 10 |
| Valkey 8.1.13 | 100 | 500 | 10 | 490 | 10 |

This is evidence for contention under the tested environment, not a universal throughput or failover guarantee. The tested network failure is the server killing a connected test client's own socket; the client returns a typed Unavailable error.

Not verified: TLS certificate/hostname/CA behavior, high availability and loss of committed Redis state, HTTP adapter, remote CI, macOS/Windows. At the time of the local verification, no package tag or remote CI had been published or run.

## v0.2.0 local verification — 2027-01-01

Clean checkout of v0.0.1 plus v0.2.0 changes. Blood 0.0.30 official archive checksum verified; Clang 19.1.7 from authenticated Debian package metadata. Redis 7.4.12 and Valkey 8.1.13 TLS-enabled servers built from checksum-verified upstream source archives. The AWS-LC archive is pinned by the verified upstream Blood package, fetched on the initial native build, and the unchanged package lock and a subsequent frozen build were verified.

- Frozen check and lint: pass, zero lint findings.
- Native release builds: load probe, HTTP demo and AWS-LC TLS probe passed.
- Native suite (verdict cache disabled): Redis 14/14, Valkey 14/14. Includes 16 generated weighted request sequences (12 steps each; each step checks both actual Redis algorithms against an independent integer-credit model before a whole token can refill).
- Actual two-process HTTP socket test: first instance 200, second 429 with Retry-After, after stopping the owned Redis fixture 503 and independent health 200.
- Actual TLS 1.3 limiter traffic: valid certificate+CA succeeded; wrong CA, wrong hostname, plaintext and unbounded timeout settings rejected. An independent datastore check verified exactly one admitted TLS quota in each backend.
- Four modes × 600 requests × two backends = 4,800 real native multiprocess admissions; one EVAL per API call verified independently via commandstats. No trial exceeded its quota; final stored counter/virtual debt verified.

| Backend | Mode | Processes | Calls | Admitted/denied | Key bytes | Request p50/p95/p99 (ms) |
|---|---|---:|---:|---|---:|---|
| Redis | fixed | 20 | 100 | 10/90 | 112 | 0.094/4.059/7.136 |
| Redis | fixed | 100 | 500 | 10/490 | 112 | 1.160/16.721/21.739 |
| Redis | weighted | 20 | 100 | 3/97 | 112 | 1.648/4.460/6.979 |
| Redis | weighted | 100 | 500 | 3/497 | 112 | 9.958/45.729/53.791 |
| Redis | rate | 20 | 100 | 10/90 | 152 | 0.804/5.312/5.849 |
| Redis | rate | 100 | 500 | 10/490 | 136 | 3.688/25.276/32.245 |
| Redis | weighted rate | 20 | 100 | 3/97 | 136 | 0.965/16.951/17.532 |
| Redis | weighted rate | 100 | 500 | 3/497 | 136 | 12.479/31.990/36.046 |
| Valkey | fixed | 20 | 100 | 10/90 | 104 | 0.377/2.792/3.449 |
| Valkey | fixed | 100 | 500 | 10/490 | 104 | 4.147/29.586/61.893 |
| Valkey | weighted | 20 | 100 | 3/97 | 104 | 0.664/2.273/4.226 |
| Valkey | weighted | 100 | 500 | 3/497 | 104 | 1.847/6.716/8.242 |
| Valkey | rate | 20 | 100 | 10/90 | 128 | 1.011/4.157/4.656 |
| Valkey | rate | 100 | 500 | 10/490 | 128 | 3.824/19.137/38.428 |
| Valkey | weighted rate | 20 | 100 | 3/97 | 128 | 0.580/5.624/10.126 |
| Valkey | weighted rate | 100 | 500 | 3/497 | 128 | 6.871/31.535/56.882 |

Each independent trial had a 10-token budget or burst, weight 1 or 3, and a 60-second reset/full-token refill. Latency comes from monotonic time around the native API call (not process startup or connection establishment). The single-host scheduler produced variability; these figures do not establish production p99 or comparative Redis/Valkey throughput. Key memory is the datastore's MEMORY USAGE for that test key, not total process memory.

Remaining limitations: no production or HA verification, no Redis Cluster/Sentinel/failover guarantee, no multi-policy atomic admission, no arbitrary-clock-safety claim, no other OS verified. Remote CI results are tracked separately in GitHub.

### Independent review and hardening

Three independent AI reviewer scopes were requested: algorithm/data integrity, HTTP/TLS security, and CI/testing/package reproducibility. They did not post human-style GitHub approvals or change the code.

- Algorithm review reproduced the shortened live TTL edge case with a native client and real Redis. The follow-up rejects TTLs inconsistent with stored virtual debt and elapsed server time (1 ms tolerance), and rejects impossible smooth-budget zero-reset/zero-retry replies. Independent re-review exercised 20,000 mixed-rate actual EVAL calls on each of Redis and Valkey (40,000 total), including short windows, fractional and high rates, long refill horizons and random weights. No false invalid-state errors were observed; both correctly rejected the seeded shortened TTL.
- Security review independently executed native TLS and two HTTP instances over a fresh Redis fixture: forged forwarding/user-ID headers could not bypass the demo quota; wrong HTTP method returned 405; Redis stopped -> 503 but health stayed 200. CA/hostname/plaintext/unbounded timeout rejection passed. No blocking issue; documentation clarifies DNS/caller-service timing limits.
- External consumer smoke: a separate package installed the core by the reviewed Git SHA, accepted only explicit capability grants, and passed frozen check and native public API import test (1/1).
- After the TTL hardening, full native suites passed 15/15 on each datastore, all 4,800 multiprocess admissions still matched their quotas and one-EVAL counts, both HTTP and TLS suites passed. The preceding local timing table was taken before the hardening; do not compare it as a controlled before/after benchmark.

- Package/CI review found a real release blocker: the adapter's relative `.Path` dependency worked in the workspace but was rejected by Blood for an external Git package. The adapter now references its sibling by locked package name; the reviewed public commit resolved both packages to the same immutable revision. Two fresh standalone consumers then passed frozen checking and native tests (1/1 each): core directly, and adapter with its sibling core declared directly for the public types. The external-adapter-only lock was verified first. This is now a CI gate, not just a workspace test.

## v0.3.0–v0.4.0 candidate — 2027-01-01

Verified native toolchain and source archives as above, with clean Redis 7.4.12/Valkey 8.1.13 TLS builds through a single `src/Makefile` target graph. The v0.2.0 post-merge Redis job failed before library tests (and failed again on retry with missing `luaopen_bit` at link time). The two top-level recursive make processes shared and could clean the same Lua dependency archive concurrently. Both clean direct-src builds passed; CI now prints compiler errors instead of only a tail.

- Frozen check and lint: pass (zero findings). Native release builds for load, HTTP and TLS probes passed, lock unchanged.
- Full native verification: 26/26 tests on Redis and 26/26 on Valkey, no skipped/refused tests; repeated after strengthening the restricted ACL fixture to prove that its earlier SET is admitted and later INCRBY fails independently. Combined tests include mixed budgets with legacy counters, order-independent denial, unchanged state/TTL and absent fresh keys, malformed later state, bounded/duplicate request validation, separate tenants and write ACL preflight.
- Six request modes × 600 requests × two backends = 7,200 actual native concurrent admission attempts. Both combined orderings each ran 100 and 500 calls per backend with one EVAL per call. Exactly two requests admitted: fixed counter 6 and smooth virtual debt consistent with six charged tokens. Denied requests never charged the other budget.
- Real two-process HTTP sockets: single and combined 200/429; combined retry header, no false aggregate remaining/reset headers, spoofed forwarding/identity headers do not bypass the demo quota. Owned Redis/Valkey fixture stopped: both routes 503, liveness 200. TLS valid chain/hostname passed; wrong CA, hostname, plaintext and unbounded timeouts rejected.
- External package review reproduced a service-wiring error when two host-dependent metrics integration tests lived inside the production-named file. The tests were moved without removing coverage into `metrics_tests.blood`; production API unchanged.
- Metrics tests: fixed six labels, 48-byte saturating counters, independent copies, no heap allocations under the native budget guard. The guard's negative control intentionally allocated and failed with heap_budget_exceeded. Real quota admission/denial, malformed state, invalid input and disconnected client mapped to one outcome per operation.
- Independent algorithm review ran 8,000 actual randomized mixed-budget EVALs per backend. Exact state model checked Redis 7,965 / Valkey 7,951 cases; the 35 and 49 boundary-clock cases were not used for exact-state assertions. A further 800 EVALs per engine used the byte-identical integrated Lua (Redis 800 exact, Valkey 798 exact and 2 boundary-clock cases). In total: 17,600 independent EVALs, 17,514 exact-state assertions and 86 boundary-clock cases. All checked transitions, protocol shape, late ACL, wrong-type and corrupt-state cases passed. The Lua timestamp snapshot was separately verified on both engines. Decoder hardening now rejects impossible retry/reset states.
- Independent security review: native mixed fixed/rate requests over two real HTTP processes on both backends, malformed later state -> generic 503 even when an earlier budget denies; denied state unchanged. Native combined TLS fixture verified two counters debited once only on verified transport; wrong CA/hostname/plaintext/unbounded timeouts all rejected on both.
- The fixed-window Lua implementation now shares a larger transition script with all modes (one EVAL, no extra network round trip). This is not a claim of zero latency or bandwidth overhead.

Selected combined-mode observations (100 processes, five calls each, two accepted; single-host scheduler and concurrent reviewer workloads mean these are not controlled throughput comparisons):

| Backend | Order | 500 calls admitted/denied | Key bytes (sum) | Request p50/p95/p99 (ms) |
|---|---|---:|---:|---|
| Redis | fixed then rate | 2/498 | 248 | 14.985/48.260/190.486 |
| Redis | rate then fixed | 2/498 | 264 | 20.102/85.518/105.804 |
| Valkey | fixed then rate | 2/498 | 232 | 1.808/19.701/38.368 |
| Valkey | rate then fixed | 2/498 | 232 | 16.174/71.955/88.685 |

The native tests cover Linux standalone fixtures, not managed/production environments. An unexpected write error can partially debit a script, since Redis Lua has no rollback. Errors are fail-closed and no ambiguous charge is automatically replayed. Cross-slot Cluster, failover, lost/evicted keys, DNS deadline, upstream compiler and other OS guarantees remain out of scope. Remote CI and external consumer installation from the final Git SHA must pass before merge; no release/tag is created by development or validation.

## v0.5.0 candidate — 2027-01-01

Pinned Blood 0.0.30 and Clang 19.1.7; checksum-verified clean Redis 7.4.12 and Valkey 8.1.13 TLS builds. Frozen check/lint (zero findings), all three native release probes and unchanged package lock verified.

- Native suites: 37/37 on Redis and 37/37 on Valkey, no skipped/refused tests. Includes script hash matching the compiled literal and actual SCRIPT LOAD, explicit NOSCRIPT cache miss, warm cache hit, NOPERM not retried, read-only script cannot write, read-only ACL, fixed/rate/weighted sliding/boundary behavior, malformed late state, mixed 16 budgets and no quota-state writes during inspection.
- Nine request modes × 600 calls × two backends = 10,800 actual native multiprocess calls: 9,600 admission attempts and 1,200 read-only snapshots. Warm admission: exactly one EVALSHA each, no EVAL. Warm peek: exactly one EVALSHA_RO each, no EVAL_RO and no created quota key. Both sliding trials admitted exactly 10 single tokens or 3 weight-3 requests per independent 10-token budget, persisted weighted count checked. Mixed prior fixed/rate behavior still verified.
- Sequential private-fixture cache flush: five calls after flush means five EVALSHA (one failed NOSCRIPT), one EVAL, exact counter five; next five calls mean five EVALSHA, zero EVAL, exact counter ten. Equivalent EVALSHA_RO/EVAL_RO miss and hit verified with no quota key creation on both engines. No global flush during native parallel tests.
- Owned native TCP response-loss fault fixture in each backend: warm EVALSHA and cold EVALSHA→NOSCRIPT→EVAL, both disconnect after committed response and delay past read timeout. All eight clients failed closed, wire sequence contained only the expected script commands, exact stored counter one, no extra debit or replay.
- Actual native RESP request bytes observed in that fixture for identical fixed-budget argument lengths: 6,921 bytes for source EVAL and 176 bytes for EVALSHA (97.46% smaller in this particular request, excluding TLS/transport overhead and response bytes). This is a byte-count measurement, not a throughput or latency guarantee. Cold miss transmits both requests. No benchmark comparison across language runtimes is claimed.
- Real two-process HTTP 200/429 and outage 503/liveness 200, verified TLS success and wrong CA/hostname/plaintext/unbounded deadline rejection on both stores remain green.
- Primary algorithm worker compared 3,000 seeded sliding snapshots per engine to independent integer arithmetic with a binary-search retry oracle; 6,000 matched. Separate algorithm reviewer checked 4,200 mixed EVAL/EVAL_RO operations per engine: Redis 4,142 exact state/retry and 58 expiry-boundary cases; Valkey 4,123 exact and 77 boundary cases. Of 8,400 independent operations, 8,265 were exact-model checked and all protocol shapes validated. No unexpected invalid results. Both reviewers checked shifted epochs, varied weights and periods down to 1 ms, malformed-state and late key failure without earlier charges.
- Independent transport reviewer separately dropped real committed fallback EVAL replies after NOSCRIPT on both stores and verified one debit, no replay. Upstream Blood v0.0.30's Redis error type distinguishes server NOSCRIPT from NOPERM, transport/protocol and timeout errors.

Sliding Window Counter is a weighted two-bucket approximation; it is not an exact rolling event log and cannot be used as a hard trailing-window cap. See README bounds and ACL migration. Redis/Valkey remain the only quota authority; script cache misses are not permission fallback, and correctness assumes trusted server responses. Production, cluster/HA, durable failover, Windows/macOS native support and exact rolling logs are not claimed. Final GitHub CI and package import are separate gates; no tag or release created.

## v0.6.0 candidate — 2027-01-01

Compiler and TLS-enabled datastore versions continue to be the pinned Blood 0.0.30, Clang 19.1.7, Redis 7.4.12 and Valkey 8.1.13. Static v1/v2/v3 policy, script and runner code unchanged; dynamic policy is a separate v4 namespace.

- Frozen check/lint zero findings, native release probes built, unchanged dependency lock. Native suites 49/49 on Redis and 49/49 on Valkey; existing v0.5 checks retained. New tests cover canonical persist-only policy, missing/corrupt state, immutable window, compare-and-set, revision exhaustion, dynamic read-only and TTL, lower/raise without refund, exact static and revision-guarded dynamic reset, tenant isolation and ACL selectors.
- Eleven request modes × 600 calls × two engines = 13,200 native multiprocess admission/peek calls. Dynamic fixed policy accepted exactly ten from 100/500 contending calls; inspection had no actor counter and did not modify the persistent policy. Twenty simultaneous separate native configuration clients per engine offered revision 1: exactly one successful revision 2, 19 conflicts, existing count 5 preserved and TTL did not increase.
- Exact same-key static reset uses one DEL; dynamic reset uses one script and protects policy revision. Separate data-plane selector permits reads and scoped SET/INCRBY counters but not configuration or DEL reset. This is not a defense against a compromised runtime credential writing a counter it is expressly permitted to write.
- Synthetic TCP proxy owns a fresh loopback fixture. Actual committed responses dropped after warm/cold admission, static DEL reset, warm/cold dynamic reset × disconnect/timeout × two engines = 20 real fault cases. Native clients fail rather than replay; normal admission preserves count 1. For reset, the test admits 5 new requests after confirmed deletion and before hiding the reply; exactly count 5 remains, no duplicate DEL/EVAL and dynamic revision 1 policy unchanged.
- Primary implementation independently ran 20-way CAS races on both actual engines (1 applied/19 conflicts), lower/raise preservation, revision-guarded exact reset and real ACL selector checks.
- Separate algorithm review ran 3,500 randomized real EVAL/EVAL_RO operations per engine (7,000 total): consume, revision CAS, get, peek, reset; checked actual stored policy/counter bytes and TTL. Per engine 32 concurrent operators with one applied/31 conflicts; 480 concurrent admission attempts while eight live revisions occurred, 300 admissions and actual count 300, no gaps in accepted count progression. Verified static code unchanged and dynamic keys length framed.
- Separate security review tested adversarial raw SET policy, arbitrary script SET policy, counter DEL rejection; explicitly confirmed raw allowed counter SET remains possible and documented the trusted-runtime boundary. Independently ran all 20 fault cases including dynamic reset.
- Real HTTP/TLS and previous cache miss/hit probes remain included, with no new API dependency or HTTP management endpoint.

Dynamic policy configuration is persistent control-plane state, not disposable TTL data. No automatic recreation, restore or migration, no exact-once replay, no multi-policy dynamic combination, and no lost-state protection are claimed. GitHub CI and external consumer installation are separate final gates; no release/tag.


## v0.7.0 topology and load verification

The v0.7 native CI uses the same checksum-verified Blood, Redis, and Valkey releases as v0.6. The topology fixture owns local isolated nodes, tests exact existing slot keys, preflight rejection, wrong-node behavior, mixed same-slot admissions and dynamic policy placement, and a controlled Sentinel promotion of a previously observed replicated counter. The new primary is explicitly selected by the caller and verified against its configured endpoint allowlist. It then exercises cold script-cache admission. The standalone soak runs four native clients for 120 seconds per backend, verifies exactly 1,000 admissions, actual three stored counters, TTL, zero evictions and EVALSHA command counts. It records sampled native request latency and observed memory; it is not a production or cross-language benchmark.

See the exact PR and main CI results for the actual executed tests and measurements. No claims are made about automatic routing, migration orchestration, unreplicated writes surviving failover, split-brain fencing or cross-slot atomicity.
