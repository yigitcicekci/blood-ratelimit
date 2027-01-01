# Extended native compatibility

The separate [extended workflow](../.github/workflows/extended.yml) investigates support beyond the required x86_64/Redis 7.4 and Valkey 8.1 baseline. It runs manually, on the default branch each Sunday at 04:27 UTC, and on a pull request changing its workflow, this policy, or the release/support contract. It does not establish new support until a real run passes for the precise source revision and environment. It uses ordinary public GitHub-hosted runners, never premium runners, paid services, private credentials, or managed datastores.

## Candidate matrix

| Native Linux runner | Redis | Valkey |
| --- | --- | --- |
| Ubuntu 24.04 x86_64 | 8.12.2 | 9.2.2 |
| Ubuntu 24.04 ARM64 | 7.4.12, 8.12.2 | 8.1.13, 9.2.2 |

The required [native CI](../.github/workflows/ci.yml) continues to cover x86_64 with Redis 7.4.12 and Valkey 8.1.13; the extended matrix avoids duplicating those two cells. Each of these six new cells uses a real native server on the indicated runner, not cross-compilation/emulation. The runner validates its actual architecture and verifies every compiler and datastore archive against its pinned SHA-256. Blood 0.0.30 remains pinned with Clang 18, and application probes use `BLOOD_CPU=generic` for the runner's architecture. The expected environment is the Ubuntu 24.04 runner image; record actual compiler/server output and runner details for each run.

Both base and extended jobs build with TLS enabled and the default libc allocator. Redis 8.12.2 requires authenticated TLS cluster-bus peers by default. The three disposable Cluster nodes bind only to loopback and detect whether the new bus-protection setting exists on an owned standalone process; only those owned loopback test nodes explicitly waive it, keeping client protected mode enabled. This is not production guidance: use authenticated TLS cluster-bus peers and a trusted isolated network, and never waive protection for an externally reachable bus. The separately verified native TLS fixtures still run. Redis 8.12.2 is built as the core server and CLI only, not the optional Redis data-structure/query modules. Valkey 9.2.2 explicitly links the static Lua engine required by the quota scripts, disables optional RDMA and Zstandard, and uses built-in TLS (not its TLS module).

Sources for pinned inputs and build semantics:

- [Blood 0.0.30 release](https://github.com/anomalyco/blood/releases/tag/v0.0.30)
- [Redis release hashes](https://github.com/redis/redis-hashes/blob/master/README)
- [Redis 8.12.2 core build documentation](https://github.com/redis/redis/blob/8.12.2/README.md) and [source Makefile](https://github.com/redis/redis/blob/8.12.2/src/Makefile)
- [Valkey release hashes](https://github.com/valkey-io/valkey-hashes/blob/main/README)
- [Valkey 9.2.2 source Makefile](https://github.com/valkey-io/valkey/blob/9.2.2/src/Makefile)
- [GitHub standard hosted runner documentation](https://docs.github.com/en/actions/reference/runners/github-hosted-runners) and official [Ubuntu x64](https://github.com/actions/runner-images/blob/main/images/ubuntu/Ubuntu2404-Readme.md) / [ARM64](https://github.com/actions/runner-images/blob/main/images/ubuntu/Ubuntu2404-Arm64-Readme.md) inventories

## Exact validation

Each matrix job runs the same pinned-package checks, frozen native check/lint, release probes, real isolated database, native multiprocess, HTTP and TLS suite, same-slot Cluster and Sentinel fixtures, 120-second soak, and the rolling v0.7-to-candidate upgrade/rollback fixture as the required native workflow. External package installation is repeated once per architecture (on Redis 8.12.2), since package resolution does not depend on a datastore implementation. A failed assertion, compile, checksum, unsupported runner, or missing dependency is a failure, not a skipped support claim. The source checkout is verified against the exact PR-head SHA (or the triggering SHA for scheduled/manual runs), and the immutable v0.7 baseline checkout is independently verified.

The standard PR workflow remains unchanged and is the required fast baseline. The extended workflow only runs when explicitly dispatched, scheduled, or upon a relevant workflow/release-policy change; max three jobs concurrently. To qualify a release against the extended matrix, dispatch it on the exact intended candidate revision, confirm all six successful job results and record their exact CI links and tested environment. An earlier successful run is not evidence for a later commit. If a row cannot pass, diagnose or explicitly exclude that row from the support policy rather than marking it green. Validation in Actions is subject to GitHub's public-runner availability and first-time fork workflow approval rules.

## Limits

Native TLS loopback fixtures are not an audit of Blood's pre-alpha TLS implementation. The existing routing helpers do not provide automatic datastore routing, failover durability, fencing, or cross-slot writes. Managed-service compatibility is not inferred from these six standalone/owned fixture jobs. No macOS, Windows, or unsupported platform guarantee; future matrix additions require their own proof. The current verified baseline and release policy remain in [RELEASE.md](RELEASE.md).
