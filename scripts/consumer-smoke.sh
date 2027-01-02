#!/usr/bin/env bash
# Verify remote package boundaries from fresh standalone consumers.
set -euo pipefail
: "${SOURCE_REPO:?owner/repo}"
: "${SOURCE_REV:?40-character Git commit}"
[[ "$SOURCE_REPO" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ && "$SOURCE_REV" =~ ^[0-9a-f]{40}$ ]] || exit 2
url="https://github.com/$SOURCE_REPO.git"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/core" "$tmp/adapter"
cat > "$tmp/core/package.blood" <<MANIFEST
Package {
    name: "core_consumer"
    version: "0.1.0"
    toolchain: "0.0.30"
    caps: [.Clock, .Fs, .Net, .Random]
    deps: [Dep { name: "blood_ratelimit", source: .Git { url: "$url", rev: "$SOURCE_REV", path: "pkg/limiter" }, caps: [.Clock, .Fs, .Net, .Random] }]
    grants: [
        Grant { via: ["blood_ratelimit", "redis"], source: .Blood, caps: [.Clock, .Fs, .Net, .Random] },
        Grant { via: ["blood_ratelimit", "tls"], source: .Blood, caps: [.Fs] },
        Grant { via: ["blood_ratelimit", "redis", "tls.io"], source: .Blood, caps: [.Fs, .Net] },
    ]
}
MANIFEST
cat > "$tmp/core/lib.blood" <<'BLOOD'
namespace core_consumer

// Public Copy is a source compatibility promise. The compiler checks the
// aggregate at frozen check even though it is not instantiated in the test.
@derive(Copy)
priv struct FrozenCopyContract {
    priv decision: blood_ratelimit.Decision,
    priv quota: blood_ratelimit.QuotaDecision,
    priv rate: blood_ratelimit.RatePolicy,
    priv error_kind: blood_ratelimit.Error,
    priv fixed: blood_ratelimit.FixedPolicy,
    priv sliding: blood_ratelimit.SlidingPolicy,
    priv budget_policy: blood_ratelimit.BudgetPolicy,
    priv budget_decision: blood_ratelimit.BudgetDecision,
    priv dynamic_policy: blood_ratelimit.DynamicPolicy,
    priv policy_update: blood_ratelimit.PolicyUpdate,
    priv dynamic_decision: blood_ratelimit.DynamicDecision,
    priv dynamic_inspection: blood_ratelimit.DynamicInspection,
    priv dynamic_reset: blood_ratelimit.DynamicReset,
    priv exact: blood_ratelimit.ExactSlidingPolicy,
    priv guarded_state: blood_ratelimit.GuardedState,
    priv guarded_decision: blood_ratelimit.GuardedDecision,
    priv guarded_inspection: blood_ratelimit.GuardedInspection,
    priv partial: blood_ratelimit.PartialQuotaDecision,
    priv extended: blood_ratelimit.ExtendedPolicy,
    priv dynamic_extended: blood_ratelimit.DynamicExtendedPolicy,
    priv extended_update: blood_ratelimit.ExtendedPolicyUpdate,
    priv metric_outcome: blood_ratelimit.MetricOutcome,
    priv metrics: blood_ratelimit.Metrics,
    priv reset: blood_ratelimit.ResetOutcome,
}

test "import remote core policy and public decision" {
    let policy = blood_ratelimit.RatePolicy { tokens: 10, period_ms: 1000, burst: 20 }
    let result = blood_ratelimit.QuotaDecision { allowed: true, remaining: 19, reset_ms: 100, retry_after_ms: 0 }
    assert policy.burst == 20 && result.allowed
    let fixed = blood_ratelimit.FixedPolicy { limit: 10, window_ms: 1000 }
    let budget = blood_ratelimit.Budget { scope: "api", identity: "opaque", policy: .Fixed(fixed), weight: 1 }
    assert budget.weight == 1
    let sliding = blood_ratelimit.SlidingPolicy { limit: 10, window_ms: 1000 }
    let partial = blood_ratelimit.PartialQuotaDecision { granted: 3, remaining: 0, reset_ms: 3000, retry_after_ms: 0 }
    assert partial.granted == 3 && partial.retry_after_ms == 0
    let exact = blood_ratelimit.ExactSlidingPolicy { limit: 50, window_ms: 60_000 }
    assert blood_ratelimit.cluster_slot_exact_sliding("{tenant}:api", "opaque", exact)? == 14419
    let guarded = blood_ratelimit.GuardedState { remaining: 9, window_reset_ms: 1000, blocked_ms: 500 }
    let guarded_decision = blood_ratelimit.GuardedDecision { quota: blood_ratelimit.QuotaDecision { allowed: false, remaining: 9, reset_ms: 1000, retry_after_ms: 500 }, blocked_ms: guarded.blocked_ms }
    assert !guarded_decision.quota.allowed && guarded_decision.quota.remaining == 9 && guarded_decision.blocked_ms == 500
    let extended = blood_ratelimit.ExtendedPolicy.Rate(policy)
    let active = blood_ratelimit.DynamicExtendedPolicy { revision: 1, policy: extended }
    let extended_update: blood_ratelimit.ExtendedPolicyUpdate = .Applied(active)
    assert extended_update is .Applied(_)
    assert blood_ratelimit.cluster_slot_dynamic_extended("{tenant}:api", "policy", "actor")? == 14419
    let sliding_budget = blood_ratelimit.Budget { scope: "api", identity: "opaque", policy: .Sliding(sliding), weight: 2 }
    assert sliding_budget.weight == 2
    let inspection = blood_ratelimit.Inspection { eligible: true, retry_after_ms: 0, budgets: [blood_ratelimit.BudgetDecision { eligible: true, remaining: 10, reset_ms: 0, retry_after_ms: 0 }].to_vec() }
    assert inspection.eligible && inspection.budgets[0].remaining == 10
    let dynamic = blood_ratelimit.DynamicPolicy { revision: 1, limit: 10, window_ms: 1000 }
    let updated: blood_ratelimit.PolicyUpdate = .Applied(dynamic)
    assert updated is .Applied(_)
    let reset: blood_ratelimit.ResetOutcome = .Missing
    assert reset == .Missing
    let endpoint = blood_ratelimit.SentinelEndpoint { host: "db.example", port: 6379 }
    assert endpoint.port == 6379
    let tagged = blood_ratelimit.Budget { scope: "{tenant}:api", identity: "opaque", policy: .Fixed(fixed), weight: 1 }
    assert blood_ratelimit.cluster_slot(tagged)? == 14419
    let metrics = blood_ratelimit.Metrics.new()
    let outcome = blood_ratelimit.MetricOutcome.from_quota(.Ok(result))
    metrics.record(outcome)
    assert metrics.count(.Allowed) == 1
}
BLOOD
cat > "$tmp/adapter/package.blood" <<MANIFEST
Package {
    name: "adapter_consumer"
    version: "0.1.0"
    toolchain: "0.0.30"
    caps: [.Clock, .Fs, .Net, .Process, .Random, .Scheduler]
    deps: [Dep { name: "blood_ratelimit_http", source: .Git { url: "$url", rev: "$SOURCE_REV", path: "pkg/http_adapter" }, caps: [.Clock, .Fs, .Net, .Process, .Random, .Scheduler] }]
    grants: [
        Grant { via: ["blood_ratelimit_http", "blood_ratelimit"], source: .Git { url: "$url", path: "pkg/limiter" }, caps: [.Clock, .Fs, .Net, .Random] },
        Grant { via: ["blood_ratelimit_http", "http"], source: .Blood, caps: [.Clock, .Fs, .Net, .Process, .Random, .Scheduler] },
        Grant { via: ["blood_ratelimit_http", "blood_ratelimit", "redis"], source: .Blood, caps: [.Clock, .Fs, .Net, .Random] },
        Grant { via: ["blood_ratelimit_http", "http", "schedule"], source: .Blood, caps: [.Clock] },
        Grant { via: ["blood_ratelimit_http", "blood_ratelimit", "tls"], source: .Blood, caps: [.Fs] },
        Grant { via: ["blood_ratelimit_http", "http", "tls.io"], source: .Blood, caps: [.Fs, .Net] },
    ]
}
MANIFEST
cat > "$tmp/adapter/lib.blood" <<'BLOOD'
namespace adapter_consumer

test "import the remote optional adapter and its locked sibling core" {
    let err: Result<blood_ratelimit.QuotaDecision, blood_ratelimit.Error> = .Err(.Unavailable)
    let .Some(response) = blood_ratelimit_http.rejection(err) else {
        assert false
        return
    }
    assert response.status == 503
    let err: Result<blood_ratelimit.CombinedDecision, blood_ratelimit.Error> = .Err(.Unavailable)
    let .Some(response) = blood_ratelimit_http.rejection_combined(err) else {
        assert false
        return
    }
    assert response.status == 503
}
BLOOD
(
  cd "$tmp/core"
  blood pkg lock
  printf 'External core package:\n'
  blood check --frozen
  BLOOD_NO_VERDICT_CACHE=1 blood test --engine native --frozen
  [[ "$(grep -c "commit: \"$SOURCE_REV\"" package.lock)" == 1 ]]
)
(
  cd "$tmp/adapter"
  # First prove the adapter alone resolves both sibling packages from the same rev.
  blood pkg lock
  [[ "$(grep -c "commit: \"$SOURCE_REV\"" package.lock)" == 2 ]]
)
# Blood requires direct dependency declarations for every package whose public
# types the consumer names. Consumers calling the adapter normally name core types.
cat > "$tmp/adapter/package.blood" <<MANIFEST
Package {
    name: "adapter_consumer"
    version: "0.1.0"
    toolchain: "0.0.30"
    caps: [.Clock, .Fs, .Net, .Process, .Random, .Scheduler]
    deps: [
        Dep { name: "blood_ratelimit", source: .Git { url: "$url", rev: "$SOURCE_REV", path: "pkg/limiter" }, caps: [.Clock, .Fs, .Net, .Random] },
        Dep { name: "blood_ratelimit_http", source: .Git { url: "$url", rev: "$SOURCE_REV", path: "pkg/http_adapter" }, caps: [.Clock, .Fs, .Net, .Process, .Random, .Scheduler] },
    ]
    grants: [
        Grant { via: ["blood_ratelimit", "redis"], source: .Blood, caps: [.Clock, .Fs, .Net, .Random] },
        Grant { via: ["blood_ratelimit", "tls"], source: .Blood, caps: [.Fs] },
        Grant { via: ["blood_ratelimit_http", "http"], source: .Blood, caps: [.Clock, .Fs, .Net, .Process, .Random, .Scheduler] },
        Grant { via: ["blood_ratelimit_http", "http", "schedule"], source: .Blood, caps: [.Clock] },
        Grant { via: ["blood_ratelimit_http", "http", "tls.io"], source: .Blood, caps: [.Fs, .Net] },
    ]
}
MANIFEST
(
  cd "$tmp/adapter"
  blood pkg lock
  printf 'External adapter package with direct core types:\n'
  blood check --frozen
  BLOOD_NO_VERDICT_CACHE=1 blood test --engine native --frozen
  [[ "$(grep -c "commit: \"$SOURCE_REV\"" package.lock)" == 2 ]]
)
