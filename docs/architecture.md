# Architecture

## Current milestone

The React/Vite development UI calls the FastAPI REST API through a same-origin development proxy. FastAPI exposes health and simulated inventory endpoints. The manufacturer-independent driver protocol and its simulator are separate from HTTP routing. PostgreSQL and Alembic establish a persistence foundation; the initial inventory table is not yet connected to the simulated API. PostgreSQL is not required for the health or simulator endpoints.

Compose binds the UI and API to localhost; PostgreSQL is only reachable on the Compose network. This is a development setup, not an authentication or production security boundary. The API has no login or authorisation and must not be exposed to untrusted clients.

## Intended direction

Application services will coordinate drivers, persistence, and authorisation independently of API endpoints. Asynchronous workers will poll devices with configurable intervals, timeouts, and safe retry policies; WebSockets will provide live updates. Profiles may describe verified device identities and OIDs in YAML, while each driver reports detected capabilities. APC implementation will use the PowerNet MIB and must verify actual NMC/model support; other manufacturers can implement the same interface.

Local accounts and OIDC, secure session management, role-based access, encryption of device credentials with externally managed keys, and secret-safe logs are prerequisites for real device management. Discovery must never perform writes. Control operations require explicit authorisation and confirmation, an audit trail, and state verification; ambiguous outcomes must be checked before any retry. The simulator contains no device secrets and cannot control equipment.

Historical metrics, alarms, configuration backups, notifications, Prometheus, and firmware workflows are future work. Migrations should accompany model changes; data retention and production deployment require explicit design.
