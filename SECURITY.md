# Security policy

This project is experimental (0.x and release candidates) and depends on the pre-alpha Blood toolchain. See the [release and support policy](docs/RELEASE.md) for the tested versions and limitations. It is not a production security boundary on its own.

## Reporting a vulnerability

Please report suspected vulnerabilities privately. If GitHub offers **Report a vulnerability** on the [repository Security page](https://github.com/yigitcicekci/blood-ratelimit/security), use that form. Otherwise, contact the maintainer through an available private channel on their GitHub profile. If you cannot find a private channel, open a public issue requesting one **without** technical disclosure or sensitive data. Do not put credentials, real identities, customer records, exploit details, or live datastore endpoints in issues or pull requests.

A useful private report describes the affected version/commit and Blood toolchain, Redis or Valkey version, the failed invariant, and reproducible steps against an owned disposable datastore. Include sanitized logs or a minimal failing test. Please coordinate disclosure before publishing exploit details. There is no guaranteed response-time SLA.

## Security model

- The application owns authentication, identity derivation, tenant scope, authorization of administrative operations, trusted Redis topology and endpoint selection, and TLS configuration.
- A denial never authorizes the operation. A transport, protocol, malformed-state or ambiguous write failure is fail-closed and must not be replayed blindly.
- Redis and Valkey are the only quota authority. Do not enable eviction, bypass quotas during outages, or assume lost state can be detected or automatically recovered.
- Use separate, least-privilege data-plane and administrative Redis credentials. Restrict network exposure; never give the untrusted caller direct access to quota keys.
- Blood's TLS and crypto implementation and bindings are pre-alpha and unaudited according to its [upstream security policy](https://github.com/anomalyco/blood/blob/v0.0.30/.github/SECURITY.md). A verified-transport test is not a security audit.

This library does not claim exactly-once effects, split-brain fencing, failover durability or production-grade cryptographic assurances.

For ordinary defects, use the issue tracker; for security defects, follow the private reporting process above.
