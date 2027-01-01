# Release and support policy

Both `blood_ratelimit` and `blood_ratelimit_http` are source packages delivered through Git. They have one release version and must resolve to the same Git commit. There is no central Blood package registry or separately uploaded executable for these packages. [Blood package guide (0.0.30)](https://github.com/anomalyco/blood/blob/v0.0.30/docs/guide/packages.md).

## Status and compatibility

All 0.x versions are experimental. The public API and v1–v4 Redis key families are intended to remain compatible across the reviewed upgrade paths, but a 0.x release is not a 1.0 compatibility promise. Any incompatible change must be explicit in the changelog and documented with an upgrade and rollback plan; do not silently reinterpret or clear existing quota data.

Blood 0.0.30 is itself pre-alpha, makes no backwards-compatibility promise before its own 1.0, and documents that its cryptography/TLS implementation and bindings are unaudited. Pin the exact toolchain; an upgrade to a newer Blood release requires fresh evidence. Our documented TLS constructor and fixture do not change those upstream constraints. See [upstream release](https://github.com/anomalyco/blood/releases/tag/v0.0.30) and [security policy](https://github.com/anomalyco/blood/security).

### Verification matrix

| Environment | Verified baseline |
| --- | --- |
| Blood | 0.0.30, exact checkpoint and checksum pinned in CI |
| Linux | GitHub-hosted Ubuntu 24.04 x86_64 native build/test |
| Redis | 7.4.12, standalone + explicit same-slot Cluster and Sentinel discovery fixtures |
| Valkey | 8.1.13, same fixture coverage |
| Transport | Verified native TLS fixture using explicit roots; no claim of audited upstream wrappers |

These are the pinned configurations exercised by the v0.7 baseline. A newer candidate earns support only when the **exact candidate revision** passes its matrix. Native ARM64, macOS, Windows, managed services, and other datastore versions are not represented as verified today. The pinned [Blood Redis client](https://github.com/anomalyco/blood/tree/v0.0.30/pkg/redis) is a synchronous, single-connection client; it has no built-in pooling, Sentinel routing, or automatic MOVED/ASK handling. TLS 1.3 is implemented; TLS 1.2 and mutual TLS (client certificates) are not supported. The AWS-LC backend is caller-supplied and its Blood wrapper is not independently audited. Cluster slot routing, trusted endpoint selection, primary discovery and renewal of the client are caller-owned. A successful loopback TLS fixture does not certify a managed-service deployment. No automatic cross-slot transactions, fencing or durable failover guarantee. See [topology](TOPOLOGY.md) and [verification evidence](VERIFICATION.md).

The fast required PR checks remain the two pinned Linux/x86_64 datastore jobs. Expand coverage in a separate manually dispatched matrix (and, when reliable, weekly on the default branch) rather than multiplying every PR build:

1. Validate newer supported Redis and Valkey release lines using explicitly reviewed archives and independent pinned SHA-256 checksums for each.
2. Add Linux ARM64, and optionally macOS ARM64 where a freely available runner can execute the actual pinned Blood toolchain and native datastore fixture. Until verified on that runner, keep the platform unsupported; do not assume cross-compilation proves native behavior.
3. Include representative TLS, restart, long soak, connection and topology failure tests and a repeatable comparison of accepted/denied workload mixes. Pin toolchain and backend for each case. A manual run is evidence only for the revision it tested; record exact results and failures in the support matrix.

No paid provider or runner is required by this policy. The existing `workflow_dispatch` trigger can rerun the current required CI; the expanded matrix is future work and does not imply broader support.

## Experimental release gate

Before creating an annotated version tag:

1. The version in both package manifests, the runnable example manifests and the top-level changelog entry must match. Run `bash scripts/check-release.sh`. The checked-in lockfile must be unchanged by frozen checks.
2. Merge the reviewed PR under the documented workflow and confirm exact-commit main CI, including the isolated real Redis/Valkey tests, TLS and topology fixtures, and independently installed source packages. Validate upgrade/rollback behavior for any prior supported data format.
3. Review the final commit's diff, lockfile, CI logs, and [verification notes](VERIFICATION.md). Record the exact commit SHA, supported toolchain/datastore versions, real validation results, limitations, and any compatibility notes in release notes. Do not claim an unexecuted test passed.
4. Only after separate maintainer approval, create the exact `vX.Y.Z` tag at that reviewed commit and publish its GitHub release. Mark 0.x releases experimental/pre-release rather than production-ready. If repository release immutability is available, enable it before publication; protect release tags and never move/delete/reuse a published tag. Do not rewrite a published package to fix a bug: publish a new version.
5. Verify both installs with the published tag from a clean consumer and inspect their resolved commit. Verify once more from the full immutable commit SHA, including the adapter's implicit same-revision core. Neither installation is successful if it resolves a different commit or fails native tests. Follow [INSTALL](INSTALL.md); `scripts/consumer-smoke.sh` exercises source-package installation at a full SHA.

GitHub publishing, release immutability, and branch/tag protection are repository settings/actions distinct from implementing or merging code. The desired repository rules are no force-push/deletion to main and required reviewed PRs with passing native CI; configure those separately according to the maintainer's workflow. No code change here enables those settings. See [immutable releases](https://docs.github.com/en/code-security/concepts/supply-chain-security/immutable-releases).

## Stable 1.0 gate

A 1.0.0 release is not just a version increment. Freeze the public API and stored-state contract; document supported tools/datastores/topologies and exclusions; exercise forward and rollback compatibility against real data; complete failure, resource and longer representative load checks; obtain real independent integration feedback and security review. Preserving a conservative fail-closed policy is more important than parity with other libraries.

The final upstream gate is a sufficiently stable and reviewed Blood dependency/transport contract. We cannot assure its release timeline or certify its cryptography. Do not declare production stability or create a 1.0.0 release solely because the source builds and local CI passes. Use [the roadmap](ROADMAP.md) to track the remaining work.

Before 1.0 there is no LTS or security backport commitment. The maintainer prioritizes the latest reviewed 0.x candidate/release; report issues against the exact commit and environment. See [the security policy](../SECURITY.md).
