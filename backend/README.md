# Tradexa API

FastAPI backend for the Tradexa user journey: registration with email verification, login,
JWT sessions with rotating refresh tokens, password reset and change, profile and photo,
and the administrator verification queue.

Python 3.12 · FastAPI · SQLAlchemy 2 (async, asyncpg) · Alembic · PostgreSQL 16 · Mailpit.

## Setup in five commands

From the repository root, with Docker running:

```sh
cp backend/.env.example backend/.env    # then set JWT_SECRET, OTP_HMAC_KEY and the SEED_*_PASSWORD values
docker compose up -d --build            # Postgres, Mailpit and the API (migrations run on start)
docker compose exec api python -m scripts.seed
cd source && pnpm install
pnpm dev                                # http://localhost:8443, /api is proxied to :8000
```

API docs: http://localhost:8000/api/docs (turned off when `ENV=production`).
Health check: http://localhost:8000/api/health.

If something else already listens on port 5432 (for example a Homebrew Postgres), start
the stack with another host port: `DB_PORT=5433 docker compose up -d`.

### Without Docker

You need Python 3.12 (uv installs it), PostgreSQL 16 and, optionally, Mailpit.

```sh
cd backend
uv sync                                  # creates .venv with Python 3.12 and all dev tools
cp .env.example .env                     # point DATABASE_URL at your database
uv run alembic upgrade head
uv run python -m scripts.seed
uv run uvicorn app.main:app --reload --port 8000
```

In development (`ENV=development`) every one-time code is also written to the API log as
`dev_otp_code`, so you can sign up without a mail catcher.

## Reading email in Mailpit

All mail the API sends (verification codes, approval and rejection notices, password
changes) is caught by Mailpit. Open http://localhost:8025.

## Tests

Tests need a PostgreSQL database whose name contains `test` (default
`postgresql+asyncpg://tradexa:tradexa@localhost:5432/tradexa_test`, set
`TEST_DATABASE_URL` to change it). The Docker database creates `tradexa_test` on first
start. Each run rebuilds the schema from the migrations; each test runs in a transaction
that is rolled back. Email is captured in memory, never sent.

```sh
cd backend
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run mypy app
```

Install the git hooks once with `uv run pre-commit install` (run from the repository root).

## Resetting the database

Docker:

```sh
docker compose down -v          # deletes the Postgres and uploads volumes
docker compose up -d --build
docker compose exec api python -m scripts.seed
```

Local Postgres:

```sh
cd backend
uv run alembic downgrade base && uv run alembic upgrade head
uv run python -m scripts.seed
```

`scripts.seed` is idempotent. It never changes an existing password unless you pass
`--reset-passwords`.

## How it fits together

```
app/
  main.py          app factory: middleware, routers under /api
  config.py        settings from .env (fails fast on missing or short secrets)
  db.py            async engine, one transaction per request, after-commit hooks
  models/          users, refresh_tokens, email_otps, audit_logs
  schemas/         request/response models; role code <-> display string mapping
  routers/         auth, users, admin, health (thin)
  services/        auth, otp, user, admin, email, audit, google_auth
  core/            security (hashing, JWT, cookies), deps, errors, logging, rate_limit
  templates/email/ otp, approved, rejected, password_reset (HTML + text)
```

- Every error response is `{"error": {"code", "message", "fields"}}`.
- Roles are stored as `IMPORTER`, `EXPORTER`, `CNF_AGENT`, `ADMINISTRATOR`, `DEVELOPER` and
  always returned as the frontend's display strings (`"C&F Agent"`).
- Access tokens (15 min) go in the JSON body and are kept in memory by the frontend. Refresh
  tokens live in the httpOnly `tradexa_refresh` cookie (path `/api/auth`), are stored only
  as SHA-256 hashes, rotate on every refresh, and reusing an old one revokes its family.
- Emails are sent only after the request's transaction commits.
- Rate limits use in-process memory by default. With more than one worker, set
  `RATE_LIMIT_STORAGE_URI` to a shared store such as Redis.
- Behind a reverse proxy, keep `--proxy-headers` (as the Dockerfile does) so client IPs used
  for rate limits and audit logs are real.
