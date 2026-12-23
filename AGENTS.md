# Development conventions

- Keep changes focused, independently testable, and documented. Never present simulation as physical hardware support.
- Separate API, business logic, persistence, and device drivers. Keep driver interfaces manufacturer-independent; use verified manufacturer profiles and capability detection for hardware integrations.
- Use the APC PowerNet MIB as the source for APC OIDs; never invent OIDs or assume unsupported capabilities. Document hardware and firmware compatibility evidence.
- Treat discovery as read-only. Require authorisation, explicit confirmation, audit records, and post-operation verification for disruptive changes. Never blindly retry disruptive commands.
- Do not expose credentials in responses or logs. Encrypt stored device credentials and implement authentication, secure sessions, and least-privilege access before real device operations.
- Prefer asynchronous device communication with configurable timeouts, intervals, and retry policies. Do not introduce device writes through the simulator.
- Add focused tests for behavior and security boundaries. Run the checks in the README and maintain migrations for schema changes.
- Keep secrets out of the repository, examples, logs, and tests. Do not deploy the current unauthenticated development environment publicly.
