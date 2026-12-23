# Development roadmap

Each milestone must be independently testable and must distinguish simulated behavior from hardware support.

1. **Foundation (in progress):** application shell, development Compose and PostgreSQL, migrations, driver interface, simulated inventory, CI, local accounts, optional OIDC, administrator bootstrap, role-gated access, and server-side sessions. Account recovery/lifecycle management, device credential storage, and production deployment hardening remain future work.
2. **Discovery and monitoring:** authenticated device adoption, read-only discovery, verified APC SNMP identification, capability detection, asynchronous polling, live and historical metrics, and fleet overview.
3. **Active management:** authorised, confirmed and audited outlet and supported UPS commands with state verification and safe handling of ambiguous outcomes.
4. **Advanced management:** configuration backups, bulk administration, verified firmware management, notifications, integrations, and additional manufacturer drivers.

Physical hardware support and compatibility are unverified. Do not enable device writes until the security and verification prerequisites are complete.
