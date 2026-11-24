# Project Marketing OS

Multi-project marketing content platform: Claude (strategy/copy) → design provider → approval → calendar → publishing.

## Run on Windows
Double-click `start.bat` (pulls, uses `backend\.venv`, installs deps, restarts the server on :8000).

## Run on a server (always on, fixed HTTPS link)
Free Oracle Cloud VM + DuckDNS, one command from Windows: see `docs/deploy-oracle-ar.md`.
`deploy\upload-to-server.bat first <ip> -Domain <name>.duckdns.org -DuckDnsToken <token>` moves code, database,
media and `.env`; `deploy\upload-to-server.bat update <ip>` ships code updates. Server side: `deploy/install.sh`
(systemd service, Caddy HTTPS, daily backups via `deploy/backup.sh`).

## Run (backend)
```
# local quick start uses sqlite; for Postgres: docker compose up -d db
cd backend && pip install -e .[dev]
cp .env.example .env   # repo root; set ANTHROPIC_API_KEY
alembic upgrade head
uvicorn app.main:app --reload
pytest
```
See `docs/decisions.md`. Autopilot (daily content from results, approve-only): `docs/autopilot-ar.md`. Entertainment places from Google (lead lists): `docs/places-ar.md`. Users, roles, audit: `docs/users-ar.md`. When something breaks: `docs/runbook-ar.md`.
