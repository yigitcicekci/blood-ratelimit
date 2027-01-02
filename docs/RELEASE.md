# Release and support policy

Both `blood_ratelimit` and `blood_ratelimit_http` are source packages delivered through Git. They have one release version and must resolve to the same Git commit. There is no central Blood package registry or separately uploaded executable for these packages. [Blood package guide (0.0.30)](https://github.com/anomalyco/blood/blob/v0.0.30/docs/guide/packages.md).

## Status and compatibility

All 0.x versions and 1.0.0 release candidates are experimental. The public API and v1–v7 Redis key families are intended to remain compatible across the reviewed upgrade paths, but a 0.x release or 1.0.0 release candidate is not a stable 1.0 compatibility promise. Any incompatible change must be explicit in the changelog and documented with an upgrade and rollback plan; do not silently reinterpret or clear existing quota data.

Blood 0.0.30 is itself pre-alpha, makes no backwards-compatibility promise before its own 1.0, and documents that its cryptography/TLS implementation and bindings are unaudited. Pin the exact toolchain; an upgrade to a newer Blood release requires fresh evidence. Our documented TLS constructor and fixture do not change those upstream constraints. See [upstream release](https://github.com/anomalyco/blood/releases/tag/v0.0.30) and [security policy](https://github.com/anomalyco/blood/security).

### Verified environments and scope

| Native Linux runner | Redis | Valkey |
| --- | --- | --- |
| GitHub-hosted Ubuntu 24.04 x86_64 (required CI) | 7.4.12 | 8.1.13 |
| GitHub-hosted Ubuntu 24.04 x86_64 (extended CI) | 8.12.2 | 9.2.2 |
| GitHub-hosted Ubuntu 24.04 ARM64 (extended CI) | 7.4.12, 8.12.2 | 8.1.13, 9.2.2 |

The two baseline environments are required for each PR. The six extended
cells were exercised successfully at
[PR #8 exact head `6897ba7d7a3880ced5aea17a9781d860760d3984`](https://github.com/yigitcicekci/blood-ratelimit/pull/8):
[extended six-cell CI](https://github.com/yigitcicekci/blood-ratelimit/actions/runs/53203688742),
[short capacity/reference CI](https://github.com/yigitcicekci/blood-ratelimit/actions/runs/53203688730),
and [subsequent main CI](https://github.com/yigitcicekci/blood-ratelimit/actions/runs/53204711187)
at merge revision `10460ee4320b6c7ac27af8695c9512584280f43a`.
The #8 merged main tree was verified identical to its reviewed PR-head
tree (empty diff). These are real historical results, **not final-candidate
results**. The Blood 0.0.30 compiler and datastore source archives are
checksum-verified; the #8 main baseline logs report Ubuntu Clang 18.1.3, and
the extended/benchmark workflows explicitly select runner-installed
`clang-18`. Record actual compiler and runner details on future runs, rather
than assuming the same runner image. Do not generalize those earlier results
to a newer tree or advertise the later algorithms as verified on all these
environments until that precise candidate passes the full matrix.

The pinned [Blood Redis client](https://github.com/anomalyco/blood/tree/v0.0.30/pkg/redis)
is synchronous and uses a single connection; no built-in pooling, Sentinel
routing, or automatic MOVED/ASK handling. TLS 1.3 is implemented; TLS 1.2 and
mutual TLS (client certificates) are not supported. The AWS-LC backend is
caller-supplied and its Blood wrapper is not independently audited. Cluster
slot routing, trusted endpoint selection, primary discovery and renewal of
the client are caller-owned. A successful loopback TLS fixture does not
certify a managed-service deployment. No automatic cross-slot transactions,
fencing or durable failover guarantee. macOS, Windows, arbitrary Linux
distributions, managed Redis/Valkey and untested versions are outside the
verified matrix. See [topology](TOPOLOGY.md),
[recovery](RECOVERY.md) and [extended verification](EXTENDED_VERIFICATION.md).

Use the separate pin-verified extended workflow (weekly, manual and selected
verification-policy PR paths), short native benchmark and one-hour endurance
workflow, not additional paid infrastructure. The release-contract PR
intentionally triggers extended and one-hour workflows on its exact head.
If the head changes, obtain new exact-head results. Manual dispatch on the
merged release candidate is also available. An earlier workflow result,
cross-compilation, an early-ended endurance test or simulated datastore is
not substitute evidence.

## Experimental release gate

Before creating an annotated version tag:

1. The version in both package manifests, the runnable example manifests and the top-level changelog entry must match. Run `bash scripts/check-release.sh`. The checked-in lockfile must be unchanged by frozen checks.
2. Verify the exact candidate head against the public API snapshot
   ([API_SIGNATURES.txt](API_SIGNATURES.txt), checked by
   `python3 scripts/check-public-api.py` after frozen check/lint; see
   [API freeze](API_FREEZE.md)) and the [stored-state contract](API_CONTRACT.md).
   The reviewed candidate inventory records 78 public source definitions,
   133 compiler signatures (48 functions, 22 structs, 8 enums, 55 impl
   signatures), zero skipped signatures, and an external consumer Copy
   compilation check for 24 copyable public types. These are source/visibility
   gates, not behavioral or security equivalence. Regenerate the inventory
   only for an intentional reviewed contract change; no undocumented breaking
   signature or state change.
3. Confirm both required real datastore jobs, all six extended native cells,
   the short capacity/reference profile and both actual one-hour endurance
   jobs for the precise reviewed candidate tree. The required baseline PR
   workflow tests GitHub's synthetic merge ref; record the tested ref and
   confirm that its tree matches the exact independently reviewed head tree.
   Extended and benchmark/endurance workflows explicitly check out the PR
   head. The endurance evidence
   requires the full 3,600 seconds per worker, all resident key/expiry
   checks, all identities visited, mixed accepted/denied outcomes and no
   attempt-cap exhaustion; see [benchmark verification](BENCHMARK_VERIFICATION.md).
   Validate the integrated recovery and upgrade/rollback fixtures. Check that
   both head and base are unchanged before merge; if either changes, repeat
   affected review and exact-tree checks. Merge under the documented workflow,
   confirm exact resulting main CI including native/package-installation
   tests, and compare that main tree with the reviewed and tested head tree.
   If the synthetic merge or resulting main tree differs from the reviewed
   tree, do not treat those test results as equivalent; arrange fresh review
   and run the affected required, extended, short and endurance checks on the
   actual intended publication tree before considering publication.
4. Review the final commit's diff, lockfile, CI logs, and [verification notes](VERIFICATION.md). Record the exact commit SHA, supported toolchain/datastore versions, real validation results, limitations, and any compatibility notes in release notes. Do not claim an unexecuted test passed.
5. Only after separate maintainer approval, create the exact version tag (including any prerelease suffix, such as `v1.0.0-rc.1`) at that reviewed commit and publish its GitHub release. Mark 0.x releases and release candidates experimental/pre-release rather than production-ready. If repository release immutability is available, enable it before publication; protect release tags and never move/delete/reuse a published tag. Do not rewrite a published package to fix a bug: publish a new version.
6. Verify both installs with the published tag from a clean consumer and inspect their resolved commit. Verify once more from the full immutable commit SHA, including the adapter's implicit same-revision core. Neither installation is successful if it resolves a different commit or fails native tests. Follow [INSTALL](INSTALL.md); `scripts/consumer-smoke.sh` exercises source-package installation at a full SHA.

### Repository governance

The configured [active ruleset](https://github.com/yigitcicekci/blood-ratelimit/rules/31058456)
protects the default main branch: no bypass, force-push or deletion,
pull-request requirement, strict up-to-date requirement, and the two required
native GitHub Actions contexts (Redis and Valkey). GitHub requires zero human
approvals here; independent exact-head algorithm, security and CI/package
subagent reviews are a maintainer workflow requirement, not formal human
GitHub approvals. The optional extended and endurance checks are manual
release gates in addition to the enforced fast baseline.

Repository release immutability was separately enabled and verified; it
protects the Git tags/assets associated with published immutable releases,
not an unpublished arbitrary tag. There is no separate tag-protection ruleset
asserted here. Private vulnerability reporting, the dependency graph and
Dependabot alerts were enabled; automatic security PRs remain off. These are
observed repository settings, not effects of this file. Recheck them before
publishing. Do not create a release/tag as part of a PR merge. See
[immutable releases](https://docs.github.com/en/code-security/concepts/supply-chain-security/immutable-releases)
and [SECURITY](../SECURITY.md).

## Stable 1.0 gate

The current **1.0.0-rc.1 experimental release candidate** targets a
release-contract freeze and independent source verification. A green candidate
PR is not a stable 1.0 declaration and does not itself publish a prerelease.

A 1.0.0 release is not just a version increment. Freeze the public API and stored-state contract; document supported tools/datastores/topologies and exclusions; exercise forward and rollback compatibility against real data; complete failure, resource and longer representative load checks; obtain real independent integration feedback and security review. Preserving a conservative fail-closed policy is more important than parity with other libraries.

The external gates are **not satisfied** merely by passing these repository
fixtures: obtain independent real-user integration feedback, and require a
sufficiently stable upstream Blood dependency/transport contract and independent
review of the cryptography/TLS bounds relevant to the supported deployment.
No such upstream stability, TLS audit or external consumer feedback is claimed
here. The final upstream gate is a sufficiently stable and reviewed Blood dependency/transport contract. We cannot assure its release timeline or certify its cryptography. Do not declare production stability or create a 1.0.0 release solely because the source builds and local CI passes. Use [the roadmap](ROADMAP.md) to track the remaining work.

Before 1.0 there is no LTS or security backport commitment. The maintainer prioritizes the latest reviewed experimental candidate/prerelease; report issues against the exact commit and environment. See [the security policy](../SECURITY.md).
