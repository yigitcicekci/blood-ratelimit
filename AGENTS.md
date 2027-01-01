# Engineering rules
Read Blood's version-matched official skill before edits. Keep the library native Blood and the package pinned to 0.0.30. Reuse upstream redis and tls APIs.
- Service (lib.blood): policy validation and key scoping. Repository (redis_store.blood): one atomic Redis state transition and strict reply decoding. No network, DB commands, or persistence concerns in HTTP adapters.
- Redis is the only authority for quota. No local/SQL fallback; no replay of ambiguous writes.
- Changes to data keys or window behavior need explicit contract documentation. Keep input bounds and TTL validation.
- Never claim exactly-once, failover-safe or production-grade guarantees. Do not log secrets or raw user identifiers.
- Unit tests must exercise real outcomes; integration tests must use disposable real Redis or Valkey instances. Run blood check --frozen, blood lint --frozen, and native tests with BLOOD_NO_VERDICT_CACHE=1.
- Follow modular-backend principles where applicable; avoid NestJS-specific scaffolding, speculative interfaces, unnecessary dependencies and duplicate implementations.

- Before any PR merge, run independent sub-agent reviews of the exact head: algorithm/data integrity, transport/security, and tests/CI. Address actionable issues, re-run applicable tests, and re-review affected changes. Do not represent AI reviews as human maintainer approvals.
- Maintainer-approved project workflow: implement on a feature branch, run real tests, open a PR, obtain independent exact-head sub-agent reviews (algorithm, security, and CI/package), resolve every actionable finding, and verify green GitHub CI plus unchanged head/base before merging into main. Merge only this repository's reviewed changes; keep release/tag/publication separate.
