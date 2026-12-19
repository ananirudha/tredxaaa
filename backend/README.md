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
  models/          users, refresh_tokens, email_otps, audit_logs,
                   business_applications, application_documents, payments
  schemas/         request/response models; role code <-> display string mapping
  routers/         auth, users, applications, admin, health (thin)
  services/        auth, otp, user, admin, email, audit, google_auth, application,
                   storage (local disk or S3), payments/ (provider interface + mock)
  core/            security (hashing, JWT, cookies), deps, errors, logging, rate_limit
  templates/email/ otp, approved, rejected, password_reset, application_received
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

## Business registration

After email verification the account exists with status `PENDING_VERIFICATION`. The
registration steps are saved to `/api/applications/me` (one application per business user):

| Endpoint | |
|---|---|
| `GET /me` | the application; creates a prefilled `DRAFT` on first call |
| `PUT /me/personal`, `/me/business`, `/me/legal` | save a step (only while `DRAFT`) |
| `POST/GET/DELETE /me/documents/{LICENCE,TRADE_LICENCE,ETIN,BIN}` | PDF/JPG/PNG, max 10 MB, checked by magic bytes |
| `POST /me/payments` | pay the registration fee (`Idempotency-Key` header supported) |
| `POST /me/submit` | needs steps 2-5 complete and a successful payment; assigns `TRX-<year>-<000001>` |

Administrators read the application and its documents at
`/api/admin/users/{id}/application[/documents/{kind}]`, and can only approve a user whose
application is `SUBMITTED`.

## Payments

The registration fee comes from `REGISTRATION_FEE_MINOR` / `REGISTRATION_FEE_CURRENCY`
(minor units: `100000` = 1,000 BDT), never from the client. Providers implement
`app/services/payments/base.py:PaymentProvider`. Only `PAYMENT_PROVIDER=mock` exists: it
succeeds immediately, or fails when the request sends `"simulate_failure": true`. The API
logs `MOCK_PAYMENTS_IN_PRODUCTION` at startup when mock payments are used with `ENV=production`.

### TODO: adding SSLCommerz (bKash, Nagad and cards in Bangladesh)

Real collection needs an SSLCommerz merchant account (sandbox credentials are free).

1. Settings: `SSLCOMMERZ_STORE_ID`, `SSLCOMMERZ_STORE_PASSWORD`, `SSLCOMMERZ_SANDBOX`, and add
   `"sslcommerz"` to `PAYMENT_PROVIDER`.
2. `app/services/payments/sslcommerz.py`: `charge()` calls the session API
   (`/gwprocess/v4/api.php`) with `tran_id = payment.id`, the amount from the payment row and
   `ipn_url`, `success_url`, `fail_url`, `cancel_url`; it returns `PENDING` with the session
   id as `provider_ref`. Return the `GatewayPageURL` to the frontend, which redirects to it.
3. Register it in `app/services/payments/__init__.py:get_provider` (marked TODO).
4. Add `POST /api/payments/sslcommerz/ipn`. Never trust the IPN body: call the validation
   API (`/validator/api/validationserverAPI.php?val_id=...`) server-side, check that
   `status` is `VALID`/`VALIDATED`, `tran_id` matches a `PENDING` payment, and amount and
   currency equal the stored values. Only then set `SUCCEEDED`, `paid_at` and audit it.
   Make it idempotent (a repeated IPN for a settled payment is a no-op).
5. The success/fail redirect pages only show status; they never mark a payment paid.

## Deploying (Render + Vercel)

The frontend stays on Vercel; the API and database run on Render. Vercel rewrites `/api/*`
to Render, so the browser only ever talks to `https://tredxaaa.vercel.app`: requests are
same-origin, no CORS is involved, and the httpOnly refresh cookie (`Secure` in production,
`SameSite=Lax`, `Path=/api/auth`) is a normal first-party cookie. This is also what fixes
"The request failed. Please try again." on the live site: until now `/api` went to Vercel,
which has no API and answered with its own 404/405 page.

1. **Storage bucket.** Create a *private* bucket and S3 credentials:
   - Supabase: Storage -> New bucket (Public off) -> Project Settings -> Storage -> S3
     connection -> New access key. Endpoint `https://<project>.supabase.co/storage/v1/s3`,
     region = the project region.
   - or Cloudflare R2: create a bucket, then an R2 API token with Object Read & Write.
     Endpoint `https://<account-id>.r2.cloudflarestorage.com`, region `auto`.
2. **SMTP.** Production mail must really send (verification codes, "Application received").
   Use any provider's SMTP credentials (Brevo, Resend, Amazon SES, ...) with a verified sender
   domain for `MAIL_FROM`.
3. **Render.** Dashboard -> New -> Blueprint -> this repository. `render.yaml` creates the
   `tradexa-db` Postgres 16 database and the `tradexa-api` web service (root `backend/`,
   migrations run on every start, health check `/api/health`). Fill in the values Render asks
   for: SMTP, S3, `MAIL_FROM`, `GOOGLE_CLIENT_ID` (optional) and `SEED_ADMIN_*`.
   `JWT_SECRET` and `OTP_HMAC_KEY` are generated. The API refuses to start without the S3
   values (it would otherwise lose uploads on every deploy).
4. **Seed the administrator once.** From the service's Shell tab:
   `uv run --no-dev python -m scripts.seed`. Render's Shell needs a paid instance; on the free
   plan run it from your machine against the database's *External* connection string:
   `cd backend && DATABASE_URL='postgresql://...external...' SEED_ADMIN_EMAIL=... SEED_ADMIN_PASSWORD=... uv run python -m scripts.seed`.
5. **Vercel.** Put the Render URL into `source/vercel.json`
   (`https://<your-service>.onrender.com/api/:path*`), commit and redeploy. The Vercel project
   root must be `source`. Leave `VITE_API_BASE_URL` unset (same origin).
6. Check `https://tredxaaa.vercel.app/api/health` returns `{"status":"ok","db":"ok",...}`,
   then register an account end to end.

Free-tier caveats: the Render web service sleeps after 15 minutes without traffic, so the
first request afterwards takes about a minute (the frontend may show a network error once;
retry). Render's free PostgreSQL expires after 30 days. Payments use the mock provider until
SSLCommerz is added (see "Payments").

Client IPs (rate limits, audit logs): Uvicorn runs with `--proxy-headers
--forwarded-allow-ips='*'`, which is safe only because the container is reachable solely
through Render's proxy. Uvicorn then uses the left-most `X-Forwarded-For` entry. Vercel
overwrites that header with the real client address, so requests through the site are
attributed correctly; someone calling the `onrender.com` URL directly could forge it and
dodge the per-IP limits (per-email and per-user limits still apply).
