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
