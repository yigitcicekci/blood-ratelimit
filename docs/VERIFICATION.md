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
