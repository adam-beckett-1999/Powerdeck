# Powerdeck

Powerdeck is an open-source, self-hosted management controller being developed for APC UPS and rack PDU fleets. Its goal is a central management experience, not just a monitoring dashboard.

## Status

This is an early Phase 1 foundation, **not production-ready**. The interface and API display only clearly labelled simulated devices. There is no physical-device communication, discovery, adoption, polling, outlet control, authentication, user management, credential storage, or authorisation yet. Do not expose this development environment to untrusted networks or connect it to real devices. APC NMC1/NMC2/NMC3 compatibility has not been tested or established.

## Development setup

Requirements: Docker with Compose. Copy `.env.example` to `.env` and set a unique, nonempty `POSTGRES_PASSWORD` locally. Never commit `.env`. Then run:

```sh
docker compose up --build
```

Open http://localhost:5173. The development API is at http://localhost:8000, with OpenAPI documentation at http://localhost:8000/docs. Both ports bind to localhost. The backend applies Alembic migrations before starting. PostgreSQL data persists in the `postgres_data` volume; `docker compose down -v` deletes it. PostgreSQL initialises its user, database, and password only when that volume is first created. Changing those values in `.env` does not update an existing database; change them in PostgreSQL as well, or remove the volume if its data is disposable.

For local development without Docker, use Python 3.12+ and Node.js 24:

```sh
python -m venv .venv
. .venv/bin/activate
pip install -r backend/requirements-dev.txt
cd backend
uvicorn app.main:app --reload
```

In another terminal, run `cd frontend && npm ci && npm run dev`. The Vite server proxies `/api` to `http://localhost:8000`. PostgreSQL is only required for migrations in this milestone; set `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB`, `POSTGRES_USER`, and `POSTGRES_PASSWORD` before running `cd backend && alembic upgrade head`.

## Checks

```sh
(cd backend && python -m pytest && ruff check .)
(cd frontend && npm ci && npm run lint && npm test && npm run build)
docker compose config
```

`docker compose config` requires the same environment variables as startup. Tests do not require hardware or PostgreSQL.

## Design and plans

See [architecture](docs/architecture.md), [roadmap](docs/roadmap.md), and [development conventions](AGENTS.md). Future work includes local and OIDC authentication, encrypted credentials, least-privilege access, audited and confirmed operations, and capability-based APC integration. No SNMP OIDs or hardware capabilities are assumed in this foundation.
