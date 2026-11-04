# Security

Use only reviewed runtime profiles and exact catalog revisions. Keep originals read-only, verify downloaded bytes and retain authenticated recovery metadata. Do not disable integrity, source protection, TLS validation or runtime admission to resolve a setup problem. See [developer setup](README.md#manual-developer-build) and [engine boundaries](docs/ENGINE_CONTRACTS.md).

Report a suspected vulnerability through the repository's private security-reporting channel if it is enabled. If it is unavailable, open an issue asking the maintainer for a private contact channel without publishing exploit details or sensitive data. No private email or guaranteed response time is claimed.

Include the affected source revision, Windows/runtime versions, minimal reproduction with generated audio, expected/actual behavior and a redacted error code. Never send credentials, private recordings, checkpoint files, unredacted databases, account paths or full diagnostics publicly. Allow coordinated review before disclosing an exploitable issue.

Public validation checks source hygiene, shipped trust metadata, migrations and worker readiness. It is not a complete secret scanner, penetration test, dependency clearance or universal hardware qualification. External tools, native wheels, model parameters and input media have separate trust boundaries. No release/support lifetime or security certification is asserted.
