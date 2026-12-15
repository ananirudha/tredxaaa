# Tradexa

Tradexa is an AI-assisted trade documentation and import management platform, starting with Bangladesh import and C&F operations.

| Folder | What it is |
| --- | --- |
| `source/` | React 19 + TypeScript + Vite frontend (designed in Figma) |
| `backend/` | Python FastAPI API, PostgreSQL, Alembic migrations |
| `docker-compose.yml` | Local PostgreSQL for development |

## Status

The backend is being built in phases (see the Phase 1 architecture assessment).

- **Phase 2:** accounts, sign-in, sessions, roles, company isolation, audit logging and the operator commands that set up the C&F review partner.
- **Phase 3:** shipments, their parties, the 6-stage trade timeline, priority shipments, manual status updates and the activity feed. The Shipment Tracking page uses real data.

Other pages (Overview statistics, Document Center, Clearance, Messages and so on) still show the **Figma design examples**, not real records, until their phase connects them to the database.

### Trade timeline rules

| Stage | Who updates it |
| --- | --- |
| Request created, Exporter matched, Order confirmed | The importer, until import requests and orders are on Tradexa (Phase 9) |
| Documents review | Document verification only (Phases 4 to 6) |
| C&F clearance | The C&F clearance workflow only. Passing AI checks never completes it |
| Shipment delivery | Completed when the importer records the shipment as delivered |

Every change is stored as an event with who, when and an optional note. Marking a stage blocked or not applicable, or reopening a completed stage, needs a note. Shipment statuses move forward only (planned, booked, in transit, arrived, delivered) or to cancelled; customs clearance status cannot be set by hand.

## Run locally

Requirements: Python 3.12+, [uv](https://docs.astral.sh/uv/), Node.js 22, pnpm 10, and PostgreSQL 16 (or Docker).

```bash
# 1. Database
docker compose up -d postgres          # creates databases tradexa and tradexa_test

# 2. Backend (http://localhost:8000, API docs at /api/docs)
cd backend
cp .env.example .env                   # fill in values as needed
uv sync
uv run alembic upgrade head            # run database migrations
uv run uvicorn app.main:app --reload --port 8000

# 3. Frontend (http://localhost:8443), in another terminal
cd source
cp .env.example .env.local
pnpm install
pnpm dev
```

The Vite dev server forwards `/api` to the backend (`VITE_DEV_API_PROXY`), so the browser talks to one origin and the refresh cookie works without extra CORS setup. In production, serve the built frontend and the API from the same site, or set `VITE_API_BASE_URL` and `CORS_ORIGINS`.

### Migrations

```bash
cd backend
uv run alembic upgrade head                                # apply
uv run alembic revision --autogenerate -m "describe change" # after changing models
uv run alembic check                                       # fails if models and migrations differ
```

### Tests

```bash
cd backend && uv run pytest        # needs the tradexa_test database
cd source && pnpm typecheck && pnpm build
```

GitHub Actions runs both on every pull request (`.github/workflows/ci.yml`).

## Accounts and roles

| Role | How the account is created | Can do |
| --- | --- | --- |
| Importer owner | Self-registration on the sign-in page, or Google sign-in | Everything in their own company, including inviting staff |
| Importer staff | Invitation from an importer owner | Trade work in their company; cannot change company details or members |
| C&F reviewer | Operator invitation into a C&F company | Only review requests explicitly shared with them (from Phase 8); no access to importer data by role |
| Platform administrator | Operator invitation into the platform company | Platform administration (later phases) |

Self-registration always creates an importer workspace. The role cannot be chosen at sign-up or in Settings.

### Setting up the C&F review partner

Company details, reviewers and permissions are configured, never hard-coded. Run these with the real details:

```bash
cd backend
uv run tradexa create-company --kind CNF --name "<registered company name>" --country BD
uv run tradexa list-companies --kind CNF
uv run tradexa invite --company-id <id from above> --email <reviewer email> --role CNF_REVIEWER
```

If SMTP is not configured, `invite` prints a one-time link to share privately. The reviewer opens it, sets a name and password, and is signed in. Platform administrators are created the same way with `--kind PLATFORM` and `--role PLATFORM_ADMIN`.

## Security notes

- Passwords are hashed with Argon2id. Login, registration, reset and invitation endpoints are rate limited.
- Access tokens last 15 minutes and are kept only in memory. Refresh tokens are httpOnly cookies, stored as SHA-256 hashes, rotated on every use; reuse of an old refresh token ends that session.
- Changing or resetting a password signs out other sessions. Removing a member ends their sessions.
- Every query that returns company data filters by the signed-in member's company. Records from another company return 404.
- Errors use one shape, `{ "error": { "code", "message", "details" } }`, without stack traces or submitted values.
- The audit log records sign-ins, profile and company changes, invitations and session changes, never passwords or tokens.

## Environment variables

See `backend/.env.example` and `source/.env.example`. Never commit real `.env` files.

| Variable | Needed for | Where to get it |
| --- | --- | --- |
| `DATABASE_URL` | Backend | Your PostgreSQL server |
| `JWT_SECRET` | Backend, required in production | Generate a long random value |
| `APP_BASE_URL`, `CORS_ORIGINS` | Links in emails, cookie security, allowed frontend origin | Your deployment URL |
| `GOOGLE_CLIENT_ID` and `VITE_GOOGLE_CLIENT_ID` | Google sign-in | Google Cloud console, OAuth web client |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `MAIL_FROM` | Password reset and invitation emails | Your email provider |

## Known limitations (Phase 2)

- The profile photo is saved in the browser on that device only; it moves to private storage in Phase 4.
- The sign-in email cannot be changed yet (it needs an email-verification step).
- Rate limiting is per API process. Use a shared store before running several API processes.
- Settings does not yet show signed-in devices or staff management, although the API supports both (`/api/v1/me/sessions`, `/api/v1/company/members`, `/api/v1/company/invitations`).

## Credits

We took help from Claude and Copilot for the frontend coding and Figma AI for the frontend design. For AI-generated video we used Google Flow.
