# Architecture

## Current milestone

The React/Vite development UI calls the FastAPI REST API through a same-origin development proxy. FastAPI exposes health, local authentication, account administration, and simulated inventory endpoints. The manufacturer-independent driver protocol and its simulator are separate from HTTP routing. SQLite and Alembic persist local users and opaque server-side sessions; the initial inventory table is not yet connected to the simulated API. Compose stores the SQLite database in a persistent volume.

Passwords are stored as salted scrypt hashes. Session tokens are random, stored only as hashes, and delivered in HttpOnly, SameSite=Strict cookies. Mutating authentication operations require a double-submit CSRF token. Sessions expire after 12 hours; login attempts are rate limited per client address in-process. The Compose development setup disables Secure cookies for localhost HTTP; deployments must use HTTPS and retain Secure cookies. The in-process login limit is not a substitute for reverse-proxy rate limiting in a multi-worker deployment.

Compose binds the UI and API to localhost. The first administrator is provisioned through `python -m app.auth.cli create-admin`; local public registration is disabled. Authenticated administrators can provision viewer accounts and reset local viewer passwords, revoking their sessions; users can change their own passwords to revoke their other sessions. Optional OIDC uses authorization code flow with PKCE, nonce, single-use state, and validated ID tokens. Administrators may manage provider configuration in the UI; the client secret is encrypted using a key supplied separately in the environment. Environment-managed provider configuration takes precedence. Linking requires an existing authenticated session and matches only the provider issuer and subject, never email; unlinked identities create viewer accounts. This remains a development foundation, not a production security boundary, and must not be exposed to untrusted clients.

For domain-root reverse proxies, the backend processes forwarded client IP and scheme only from explicitly trusted peer IPs. The allowlist is configured by an administrator or overridden in the environment, and loaded at backend startup. Uvicorn's independent proxy-header handling is disabled. Vite's allowed public hostnames are configured separately in its environment. This setup relies on controlled proxies stripping untrusted forwarded headers and does not provide production deployment security.

## Intended direction

Application services will coordinate drivers, persistence, and authorisation independently of API endpoints. Asynchronous workers will poll devices with configurable intervals, timeouts, and safe retry policies; WebSockets will provide live updates. Profiles may describe verified device identities and OIDs in YAML, while each driver reports detected capabilities. APC implementation will use the PowerNet MIB and must verify actual NMC/model support; other manufacturers can implement the same interface.

Administrator recovery and account lifecycle management, encryption of device credentials with externally managed keys, and secret-safe logs remain prerequisites for real device management. Discovery must never perform writes. Control operations require explicit authorisation and confirmation, an audit trail, and state verification; ambiguous outcomes must be checked before any retry. The simulator contains no device secrets and cannot control equipment.

Historical metrics, alarms, configuration backups, notifications, Prometheus, and firmware workflows are future work. Migrations should accompany model changes; data retention and production deployment require explicit design.
