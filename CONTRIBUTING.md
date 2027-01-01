# Contributing

Thank you for helping improve `blood-ratelimit`. This project is native Blood, with Redis or Valkey as the only quota authority. Keep changes focused on distributed admission; new datastores, fallback limiters, framework abstractions, and general-purpose Redis routing are out of scope unless agreed separately.

## Before starting

1. Read [the engineering rules](AGENTS.md), [the roadmap](docs/ROADMAP.md), and Blood's [version-matched skill](https://github.com/anomalyco/blood/blob/v0.0.30/skills/blood/SKILL.md).
2. Work on a feature branch based on main. Keep the existing 0.0.30 toolchain and package lock unless deliberately upgrading them in a separate reviewed change.
3. Keep policy validation and key scoping in the service, datastore state transitions and decoding in the repository, and network/persistence logic out of the HTTP adapter.
4. Changes to public API, quota meaning, expiration, or stored keys must include a compatibility analysis and migration/rollback notes. Avoid widening existing privileges, logging identity/secret data, or retrying ambiguous writes.

## Local verification

Use Blood 0.0.30, a supported native compiler, Python 3, OpenSSL, curl, and disposable TLS-enabled Redis and Valkey instances. See the exact commands in [README](README.md#run-local-verification).

```sh
export BLOOD_NO_VERDICT_CACHE=1
blood pkg fetch
blood check --frozen
blood lint --frozen
git diff --exit-code -- package.lock
```

Run the appropriate native checks, all real datastore fixtures and consumer installation checks before merging. Do not run the fixture suite against a production datastore or existing developer databases: it creates, configures and stops isolated owned servers. Use real assertions and independent expected results, not mocked-success or repeated test counts presented as a benchmark. Explain any test that could not be run.

## Pull requests

- Describe the behavior and intended scope, failure modes, data compatibility, and the actual validation commands/results.
- Review the exact PR head independently for algorithm/data integrity, transport/security, and tests/CI/package boundaries. Any automated or AI review is distinct from a human maintainer approval; do not label it as one.
- Resolve actionable findings and rerun affected tests and exact-head reviews if the commit changes.
- Confirm native CI and standalone package checks are green, and the base/head have not changed unexpectedly, before merging. Confirm the resulting main CI as well.
- Keep releases separate from merges; do not move or overwrite a published tag.

Report suspected security vulnerabilities using [SECURITY.md](SECURITY.md), not a public PR with exploitable details.
