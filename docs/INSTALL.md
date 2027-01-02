# Installation

The v1.0.0-rc.1 experimental release candidate's `blood_ratelimit` and `blood_ratelimit_http` are source packages. They are not a compiled executable or a registry upload. No published v1.0.0-rc.1 release tag is implied; install the exact reviewed commit until it exists. Use Blood 0.0.30 and an immutable revision, plus a supported native compiler if running native tests or building an application. These manifests are the same capability layout verified by [the standalone consumer smoke test](../scripts/consumer-smoke.sh). Replace every `REVIEWED_COMMIT_SHA` placeholder with the same full, reviewed Git commit SHA (the commit of the release tag when published).

## Core only

In your application's existing `package.blood`, merge the dependency and grants below, preserving its other capabilities and dependencies. For a new minimal standalone library project:

```blood
Package {
    name: "core_consumer"
    version: "0.1.0"
    toolchain: "0.0.30"
    caps: [.Clock, .Fs, .Net, .Random]
    deps: [Dep { name: "blood_ratelimit", source: .Git { url: "https://github.com/yigitcicekci/blood-ratelimit.git", rev: "REVIEWED_COMMIT_SHA", path: "pkg/limiter" }, caps: [.Clock, .Fs, .Net, .Random] }]
    grants: [
        Grant { via: ["blood_ratelimit", "redis"], source: .Blood, caps: [.Clock, .Fs, .Net, .Random] },
        Grant { via: ["blood_ratelimit", "tls"], source: .Blood, caps: [.Fs] },
        Grant { via: ["blood_ratelimit", "redis", "tls.io"], source: .Blood, caps: [.Fs, .Net] },
    ]
}
```

## Core and optional HTTP adapter

Use both direct dependencies if you name the public core types in your application, along with the HTTP adapter:

```blood
Package {
    name: "adapter_consumer"
    version: "0.1.0"
    toolchain: "0.0.30"
    caps: [.Clock, .Fs, .Net, .Process, .Random, .Scheduler]
    deps: [
        Dep { name: "blood_ratelimit", source: .Git { url: "https://github.com/yigitcicekci/blood-ratelimit.git", rev: "REVIEWED_COMMIT_SHA", path: "pkg/limiter" }, caps: [.Clock, .Fs, .Net, .Random] },
        Dep { name: "blood_ratelimit_http", source: .Git { url: "https://github.com/yigitcicekci/blood-ratelimit.git", rev: "REVIEWED_COMMIT_SHA", path: "pkg/http_adapter" }, caps: [.Clock, .Fs, .Net, .Process, .Random, .Scheduler] },
    ]
    grants: [
        Grant { via: ["blood_ratelimit", "redis"], source: .Blood, caps: [.Clock, .Fs, .Net, .Random] },
        Grant { via: ["blood_ratelimit", "tls"], source: .Blood, caps: [.Fs] },
        Grant { via: ["blood_ratelimit_http", "http"], source: .Blood, caps: [.Clock, .Fs, .Net, .Process, .Random, .Scheduler] },
        Grant { via: ["blood_ratelimit_http", "http", "schedule"], source: .Blood, caps: [.Clock] },
        Grant { via: ["blood_ratelimit_http", "http", "tls.io"], source: .Blood, caps: [.Fs, .Net] },
    ]
}
```

If your policy code also imports `redis.Client` or TLS provider types directly, declare the respective first-party packages as direct dependencies at the pinned toolchain version. An application's direct dependency replaces its transitive grant for that package; consult [Blood's capability guide](https://github.com/anomalyco/blood/blob/v0.0.30/docs/guide/packages.md) and the native [HTTP](../examples/http-demo/package.blood) and [TLS](../examples/tls-probe/package.blood) example manifests for complete working applications. Do not copy FFI permissions or capabilities that your application does not need. Do not use `tls.Disabled` with a remote production datastore.

## Smoke test

For the core-only manifest above, add this `lib.blood` to the consumer. It imports the external package, exercises its public types and records one outcome without any datastore or network call:

```blood
namespace core_consumer

test "external core imports and metrics" {
    let policy = blood_ratelimit.RatePolicy { tokens: 10, period_ms: 1000, burst: 20 }
    let decision = blood_ratelimit.QuotaDecision { allowed: true, remaining: 19, reset_ms: 100, retry_after_ms: 0 }
    assert policy.burst == 20 && decision.allowed
    let exact = blood_ratelimit.ExactSlidingPolicy { limit: 50, window_ms: 60_000 }
    assert blood_ratelimit.cluster_slot_exact_sliding("{tenant}:api", "opaque", exact)? == 14419
    let metrics = blood_ratelimit.Metrics.new()
    metrics.record(blood_ratelimit.MetricOutcome.from_quota(.Ok(decision)))
    assert metrics.count(.Allowed) == 1
}
```

The actual rate-limiting behavior is tested with real Redis and Valkey in the repository's [native integration suite](../scripts/verify-integration.sh); this smoke test is specifically for package installation and API visibility.

## Lock and verify

```sh
blood pkg lock
blood pkg fetch
blood check --frozen
blood test --engine native --frozen
```

Inspect `package.lock` to confirm both Git packages (if used) resolve to the **same reviewed commit**, and version-match the official Blood dependencies. Commit the lockfile. Never use a floating branch in an application that requires repeatability. The library is MIT licensed; the two package directories include the full license because subdirectory Git dependencies are independently extracted.

These instructions target the tested Linux-native environment. Blood and this library remain experimental; refer to [release and support policy](RELEASE.md) and [verified limitations](../README.md#policy-and-storage-semantics) before adopting the package. If using a published tag, verify it resolves to the expected full commit SHA in the lockfile; an existing reviewed commit remains the reproducible alternative.
