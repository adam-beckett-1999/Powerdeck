# Powerdeck

Powerdeck is an open-source, self-hosted management controller being developed for APC UPS and rack PDU fleets. Its goal is a central management experience, not just a monitoring dashboard.

## Status

This is an early Phase 1 foundation, **not production-ready**. The interface and API display only clearly labelled simulated devices. Local account authentication, server-side sessions, and basic administrator/viewer roles are implemented, but there is no physical-device communication, discovery, adoption, polling, outlet control, or device credential storage. The Compose setup disables the Secure cookie attribute for local HTTP only; use HTTPS and secure cookies before any non-local deployment. Do not expose this development environment to untrusted networks or connect it to real devices. APC NMC1/NMC2/NMC3 compatibility has not been tested or established.

## Development setup

Requirements: Docker with Compose. Copy `.env.example` to `.env` and set a unique, nonempty `POSTGRES_PASSWORD` locally. Never commit `.env`. Then run:

```sh
docker compose up --build
```

Open http://localhost:5173. The development API is at http://localhost:8000, with OpenAPI documentation at http://localhost:8000/docs. Both ports bind to localhost. The backend applies Alembic migrations before starting. PostgreSQL data persists in the `postgres_data` volume; `docker compose down -v` deletes it. PostgreSQL initialises its user, database, and password only when that volume is first created. Changing those values in `.env` does not update an existing database; change them in PostgreSQL as well, or remove the volume if its data is disposable.

Before the first sign-in, create the initial administrator with `docker compose exec backend python -m app.auth.cli create-admin`.

For local development without Docker, use Python 3.12+ and Node.js 24. Without PostgreSQL configuration, the backend uses a local SQLite database at `backend/powerdeck.db`:

```sh
python -m venv .venv
. .venv/bin/activate
pip install -r backend/requirements-dev.txt
cd backend
SESSION_COOKIE_SECURE=false uvicorn app.main:app --reload
```

Apply migrations and create the initial administrator before signing in:

```sh
cd backend
alembic upgrade head
python -m app.auth.cli create-admin
```

The CLI prompts for a username and password without echoing the password. Passwords must be at least 12 characters. Authenticated administrators can create viewer accounts in the UI; users can change their own password, which revokes their other sessions. Public registration is disabled. Local non-HTTPS development must set `SESSION_COOKIE_SECURE=false` in the backend environment. The default is `true`. In Docker Compose, the environment explicitly disables Secure cookies because the development UI uses localhost HTTP.

In another terminal, run `cd frontend && npm ci && npm run dev`. The Vite server proxies `/api` to `http://localhost:8000`. To use PostgreSQL locally, set `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB`, `POSTGRES_USER`, and `POSTGRES_PASSWORD` before running the migration commands.

## Checks

```sh
(cd backend && python -m pytest && ruff check .)
(cd frontend && npm ci && npm run lint && npm test && npm run build)
docker compose config
```

`docker compose config` requires the same environment variables as startup. Tests do not require hardware or PostgreSQL.

## Design and plans

See [architecture](docs/architecture.md), [roadmap](docs/roadmap.md), and [development conventions](AGENTS.md). Future work includes OIDC, account recovery and lifecycle management, encrypted device credentials, audited and confirmed device operations, and capability-based APC integration. No SNMP OIDs or hardware capabilities are assumed in this foundation.
