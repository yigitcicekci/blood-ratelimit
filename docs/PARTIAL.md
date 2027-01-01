# Atomic partial continuous admission

`consume_rate_at_most` grants as many whole tokens as are currently available,
up to the caller's requested weight. Use this standalone operation when fewer
tokens can still do useful work. It is not a deferred reservation, refund, or
all-or-nothing multi-budget operation.

```blood
let policy = blood_ratelimit.RatePolicy { tokens: 1, period_ms: 1000, burst: 10 }
let decision = blood_ratelimit.consume_rate_at_most(mut client, scope, actor, policy, 7)?
// Attempt only decision.granted units of the protected operation.
```

- `requested` must be positive; values greater than `burst` are explicitly
  clamped to `burst`. Policy and identity validation are unchanged. The original
  `consume_rate` remains strict, including its rejection of weights above burst.
- `PartialQuotaDecision` exposes `granted`, `remaining`, `reset_ms` and
  `retry_after_ms`. A zero grant does not change the stored debt or extend TTL;
  retry is then the time until **one** whole token is available. For any positive
  grant, retry is zero, even if less than requested. Snapshot remaining/reset
  describe actual state after the operation; concurrent callers can change it.
- The exact existing continuous v2 quota key, integer virtual-debt units,
  Redis TIME, TTL and validation are shared with exact-weight admission, peek,
  combined admission and reset. No new policy family, key or migration is needed.
  Both generations can address the same state, including after rollback.
- Partial grants use one atomic script execution, not peek-then-consume.
  Only a genuine NOSCRIPT permits the existing script fallback. A failed or
  lost write response is terminal; do not automatically retry an uncertain
  partial grant or assume it granted zero.
- Partial grants are opt-in and single-budget. Multi-budget admission remains
  all-or-nothing. The caller is responsible for authorization and performing no
  more than the confirmed grant. This does not change any failover, eviction,
  persistence, privacy or production-readiness limitations.
