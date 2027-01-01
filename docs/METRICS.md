# Optional bounded metrics

Instrumentation is opt-in and sits after the limiter result, outside the service's
admission and Redis state transition. Not using it adds no calls or state to the
request path. It does not make any authorization or quota decisions, retry
requests, emit logs, or persist data.

The six stable labels are `allowed`, `denied`, `invalid_policy`,
`invalid_identity`, `unavailable`, and `invalid_state`. They are a closed
enum with no caller-controlled labels. A diagnostic uses just the label, never
a Redis key, scope, actor identity, error detail, policy, or quota values.

For example, the application may record one outcome per operation:

```blood
let metrics = blood_ratelimit.Metrics.new()
// Inside a handler with an existing caller-owned client:
let result = try blood_ratelimit.consume_weighted(mut c, "api", opaque, 10, 60_000, 1)
let outcome = blood_ratelimit.MetricOutcome.from_quota(result)
metrics.record(outcome)
// Handle the original result, including every error, as usual.
```

Use `MetricOutcome.from_decision` for the legacy API,
`MetricOutcome.from_combined` for a combined admission (one outcome per request,
not one per budget), or `MetricOutcome.from_error` to classify a typed failure. `MetricOutcome.label`
provides the same fixed names for a caller-owned telemetry sink. Export counts
with `metrics.count(outcome)`. Counters are saturating unsigned 64-bit values
and occupy six fixed slots (48 bytes), with no per-actor or per-scope storage.
Use exclusive mutable ownership, for example per worker, and synchronize or
aggregate externally if needed. Copying a Metrics value yields an independent
snapshot, not a shared counter. Restarting a worker resets its counters.

An application can choose its own exporter, access control, retention, and
collection cadence: there is deliberately no exporter, public metrics endpoint,
background task, or new dependency in this library. Export only these aggregate
counts or error codes, not the raw response/error context. The caller is
responsible for ensuring its surrounding logs, tags, and traces don't undo
redaction. Never use these best-effort process-local counters to enforce limits.
