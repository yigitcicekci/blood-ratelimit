# Public API freeze gate

The reviewed [API signature inventory](API_SIGNATURES.txt) freezes the source
surface of the two public packages (`blood_ratelimit` and
`blood_ratelimit_http`) with the pinned, pre-alpha Blood 0.0.30 toolchain.
This is a release-candidate source-compatibility gate, **not** a binary ABI
guarantee, a claim that future Blood compilers are compatible, a proof of
behavioral equivalence, or a production-readiness assertion. Reviewing this
inventory does not declare a stable version or publish a release.

## Reproduce the gate

Use the same verified Blood archive as CI (including its bundled
`blood-dev 0.4.0`) and the locked upstream packages. From the repository root:

```sh
blood pkg fetch
blood check --frozen
blood lint --frozen
python3 scripts/check-public-api.py
```

The required and extended native CI source-check steps check the existing
snapshot after the frozen dependency/source checks and must fail if it is
missing or differs. The benchmark/endurance profiles remain unchanged.
Never regenerate it automatically in CI. For an **intentional, reviewed** API
change only:

```sh
python3 scripts/check-public-api.py --write
git diff -- docs/API_SIGNATURES.txt
```

Review every added, removed or changed signature, document the compatibility
impact and update the appropriate version/release contract before accepting
a new baseline. The signature check intentionally flags additions as well
as removals/changes; an additive API must still be an explicit decision.

## Inventory sources and limits

The gate uses two version-matched upstream tools, not a newly implemented
Blood grammar or a regular expression pretending to parse source:

1. `blood-dev gen-std-sig --root <checkout> pkg`, the public-definition
   index generator used by [upstream Blood's release process](https://github.com/anomalyco/blood/blob/v0.0.30/docs/releasing.md).
   This source-based [upstream scanner](https://github.com/anomalyco/blood/blob/v0.0.30/apps/bdev/skill/sig.blood)
   emits public signatures, struct fields and enum cases, excluding private
   definitions/test files and eliding ordinary private fields. The gate fails
   if it emits a diagnostic or exits nonzero.
2. `blood map --sig --json --frozen --limit 1024 --in pkg/limiter --in pkg/http_adapter`,
   the [compiler-mediated public signature query](https://github.com/anomalyco/blood/blob/v0.0.30/skills/blood/SKILL.md).
   It supplies compiler-visible declarations and generated trait
   implementations (such as Eq and Show). The gate rejects a truncated
   result (`skipped != 0`), an empty inventory or unexpected visibility.
   It retains only signature text, not source paths, complexity or call
   metrics.

The snapshot treats emitted signature lines as opaque strings and sorts them
within the source package/section, so file moves and declaration order alone
do not require an API update. Public field/case order within a signature is
retained. The tools have intentional limits: normal private storage layout,
documentation, function bodies, and some attributes are not the public
signature inventory. Compiler-visible Copy is not represented directly in
the signature map. The external core consumer therefore contains an explicit
`@derive(Copy)` aggregate of the current 24 public types that promise Copy,
so losing that conformance is also a frozen compiler-check failure. Public
affine/non-Copy types are deliberately excluded. If a reviewed API addition
promises Copy, extend that aggregate in the same review. Changes to other
attribute-level semantics still require source review; the inventory does not
claim complete grammar/ABI coverage.

## Compatibility remains more than signatures

The exact-revision [standalone consumer smoke](../scripts/consumer-smoke.sh)
checks package resolution, public types, Copy conformance, dependency
capability grants and representative public operations outside this workspace.
It is complementary to the signature gate and must remain green. Native
integration and the [rolling-upgrade fixture](../tests/integration/upgrade-compat.py)
check real quota state and compatibility with the previously reviewed immutable
v0.7 client on disposable Redis/Valkey fixtures. The
[public API and storage contract](API_CONTRACT.md) describes protected
semantics, key families, expiry, error behavior and migration/rollback
constraints. Passing this inventory alone does not prove those behavioral
or stored-state contracts.
