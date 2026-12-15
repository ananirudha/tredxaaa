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
- **Phase 4:** the Document Center: private document storage, uploads with type and size checks, versions, downloads through short-lived links, a per-shipment document checklist and the readiness calculation. AI reading and verification of documents arrive in Phases 5 and 6, so documents show as "Uploaded · not checked" until then.
- **Phase 5:** AI document reading. With the account owner's consent and a configured API key, each upload is queued, a worker sends it to Claude (Anthropic) and stores the details it reads (document number, parties, amounts, quantities, ports and so on, with the page each came from). Results are shown as "Read by AI · not verified"; verification across documents is Phase 6.
- **Phase 6:** cross-document checks. Rule-based checks compare the documents of a shipment with each other and with the shipment record, show each mismatch with both values and pages, and drive readiness and the Documents review stage.
- **Phase 7:** the importer Overview runs on real data: active imports, shipments in transit and arriving within 7 days, document health across active shipments, the priority shipment's timeline with its open document problem, recent activity, and a "Needs your attention" list built from mismatches, unreadable files, values to check and missing documents (`GET /api/v1/dashboard/summary`).
- **Phase 8:** paid human review. An importer can ask the configured C&F review partner to check one document (with the documents it disagrees with) or the shipment's full set, after agreeing to share them. The request waits as "payment pending" until a platform administrator records the payment (no payment gateway yet). The reviewer then sees only the pinned document versions, for a limited number of days, gives a verdict per document and per check result, and completes the review. A difference the reviewer accepts clears that mismatch; nothing here completes C&F clearance.
- **Phase 9:** import requests and orders. The importer writes import requests (draft, open, closed or cancelled), creates orders from them or on their own, confirms an order with the exporter's details and can create the shipment from it. A shipment created from an order starts with Request created, Exporter matched and Order confirmed completed; Documents review and C&F clearance are untouched. Exporters can't see requests yet (the Exporter workspace is a later phase), so the exporter on an order is typed in by the importer. Marketplace and Find Exporters still show samples.
- **Phase 9 (clearance):** Clearance Management. The importer opens a clearance for a shipment with their C&F agent and records the six customs steps in order as the agent reports them: document set reviewed, Bill of Entry lodged (number required), customs assessment (duty and taxes in BDT), duty paid, physical inspection (or not ordered) and release order. A blocked step needs a reason, blocks the C&F clearance stage and shows on the Overview. Lodging the Bill of Entry for an arrived shipment moves it into customs clearance, and the shipment cannot be marked delivered while a clearance is open. Only the account owner can record the release order, and only for a shipment that has arrived; that alone completes the C&F clearance stage. C&F agents are not on Tradexa yet, so the agent is typed in by the importer and Find C&F Agents still shows samples.
- **Phase 9 (notifications and search):** in-app notifications for the importer's team when a document check finds a new mismatch, a document can't be read, a human review starts or completes, or a clearance step is blocked or the customs release is recorded. Everyone in the company gets one except the person who caused it; notifications carry a short description, never document content. The bell and sidebar show the real unread count (refreshed every minute and on each page change), and the Notifications page lists them with read/unread. The header search finds the company's shipments, orders, import requests, documents and clearances by reference or name (`GET /api/v1/search`, `⌘K`/`Ctrl+K`). Email notifications are not sent yet.
- **Phase 9 (team):** a Team section in Settings. Everyone sees the company's members; owners invite colleagues as owner or staff, see pending and expired invitations, resend (a fresh link; the old one stops working) or revoke them, change a member between owner and staff (effective on their next request; the last owner can't be demoted and nobody changes their own role), and remove members (signed out at once). When email isn't configured, the screen says the invitation wasn't sent so the operator can share the link from `tradexa invite`.
- **Phase 9 (messages):** the Messages page runs on real data for the importer and for C&F reviewers. Importer staff talk in team conversations (optionally about one of their shipments), and each human review has one conversation between the importer and the reviewer. A reviewer sees it only while they can see the review and can write only while access is active. Unread counts show on the sidebar and header, every new message notifies the other side (without the message text), and opening a conversation marks it and its notifications read. Messages refresh every 15 seconds; there is no live push or attachments yet.
- **Phase 9 (exporters and C&F agents):** Find Exporters and Find C&F Agents start with the company's own saved exporters and C&F agents (name, location, contacts, licence number and customs stations for agents, products or services, notes, preferred). Nothing is pre-filled: each company adds its own, and names already typed on its orders or clearances are offered for saving in one click. Each entry shows how many orders or clearances name it and links to them (matched by name, ignoring case). The order and clearance forms can fill the exporter or agent from the saved list. Entries are archived, not deleted. The marketplace listings below stay labelled samples until exporters and agents join Tradexa.

The Overview for the importer workspace uses real data. "Open requests" counts the company's open import requests, with drafts and active orders underneath. Import Requests, Orders, Clearance Management, Notifications, Messages, your saved exporters and C&F agents, and the search bar use real data for the importer. Other pages and the Overview of the not-yet-built Exporter, C&F and Administrator workspaces still show the **Figma design examples**, labelled as samples, until their phase connects them to the database.

### Trade timeline rules

| Stage | Who updates it |
| --- | --- |
| Request created, Exporter matched, Order confirmed | Set when a shipment is created from a confirmed order (Phase 9); otherwise the importer updates them |
| Documents review | Document verification only (Phases 4 to 6) |
| C&F clearance | The clearance workflow only: in progress when a clearance opens, blocked while a step is blocked, completed when the account owner records the release order. Passing AI checks never completes it |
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

### Setting up human review

The review partner, prices and payment instructions are settings, not code. After creating the CNF company and inviting at least one reviewer (above):

```bash
uv run tradexa review-settings --partner-company-id <CNF company id> \
  --price-per-document <amount> --price-full-set <amount> \
  --payment-instructions "<how importers pay you>" --turnaround-note "<optional>"
uv run tradexa review-settings              # show the current settings and whether importers can order
uv run tradexa list-reviews --status PAYMENT_PENDING
uv run tradexa confirm-review-payment --request-id <id> --payment-reference "<receipt or transaction id>"
uv run tradexa cancel-review --request-id <id> --reason "<why>"
```

Amounts are in major units (taka). Use `--no-per-document` or `--no-full-set` to stop offering an option. Until a partner with an active reviewer and at least one price is configured, importers see "Human review is not set up yet". Platform administrators can also record payments through `POST /api/v1/admin/reviews/{id}/confirm-payment`.

Access rules: nobody at the partner sees a request before payment. After payment, the partner's reviewers see the request, the shipment's basic details (reference, title, HS code, ports, Incoterms), the pinned document versions with the details AI read from them, and the check results that compare only those versions. Nothing else from the importer is visible. Access ends when the review is completed or cancelled, or after the configured number of days (default 7). Every document link a reviewer opens is written to the audit log, and emails to reviewers never contain document content.

### Document Center rules

- Accepted files: PDF, JPG, JPEG and PNG, up to `MAX_UPLOAD_MB` (20 MB by default), up to 10 per upload. The file's first bytes must match its extension; the browser's declared type is ignored.
- Each upload is a document with versions. A corrected file becomes a new version; older versions stay downloadable. The same file cannot be uploaded twice to one shipment.
- Removing a document hides it from the workspace. The stored file is kept for the audit trail.
- Processing status (has the file been read?) and verification status (do its contents check out?) are separate fields.
- The checklist starts from a **Tradexa default checklist**, stored in `document_requirement_rules` and marked as not a legal determination. Commercial invoice, packing list and bill of lading are required; letter of credit, LCA form, insurance cover note and import permit are conditional; the importer confirms per shipment whether each condition applies, or marks a document not needed with a note.
- **Readiness** = needed documents that are processed **and** verified ÷ needed documents. Needed = required, plus conditional unless the importer said the condition does not apply. Optional and not-applicable documents are not counted. Readiness stays at 0% until verification exists; the API also returns the upload count separately and the formula itself.
- The first upload moves the timeline's Documents review stage to in progress. Only verification can complete it.

### AI document reading

- **Off by default, twice over.** Nothing is sent to an AI provider unless `ANTHROPIC_API_KEY` is set on the server **and** the company's owner has agreed to the AI processing terms (Profile settings, or the Document Center). Staff cannot turn it on. Consent, its terms version and who gave it are recorded and audited; when the terms change, owners must agree again.
- Turning it off cancels queued documents. The worker re-checks consent, the current version and deletion just before sending a file.
- Run the worker next to the API: `cd backend && uv run tradexa worker` (several can run at once; `--once` processes what is due and exits). Failed calls are retried up to `AI_MAX_ATTEMPTS` times with backoff; permanent failures show a reason and a "Try again" button.
- The model (`AI_MODEL`, default `claude-opus-5-5`) gets one file and a list of fields for its document type, and must return them in a fixed JSON schema with page numbers. Values are copied as written, never guessed. Unreadable files are marked "re-upload needed". Server-side fallback is enabled for requests the model declines.
- Reading is not verifying: processing never marks a document verified, never completes Documents review, and readiness does not change until Phase 6.
- Provider error messages are not stored (only short codes), and extracted values never go to logs or the audit log.

### Cross-document checks

- The checks are code (`backend/app/services/verification_rules.py`), not AI. They compare invoice against packing list (quantity, seller, buyer, LC number), invoice and bill of lading (consignee, ports, LC number), packing list and bill of lading (gross weight, packages, containers), invoice and LC (LC number, currency, amount within LC, beneficiary, applicant, Incoterms, ports), bill of lading and LC (shipped by the latest shipment date), invoice against LCA, proforma invoice and insurance, and the invoice and bill of lading against the shipment record (HS code, port of discharge).
- Quantities are compared after converting weight units (kg, MT, lb) with a 0.5% tolerance; names ignore company suffixes such as Ltd and Co; ports know common alternate spellings (Chittagong/Chattogram). A check is skipped when either side has no value: a missing value is never counted as a match.
- Results are **MISMATCH** (both documents are flagged, because the checks cannot tell which one is wrong), **NEEDS_REVIEW** (for example differently spelled ports), or **PASS**. Only "needs a check" results can be accepted, with a note; the acceptance is kept across re-runs. A mismatch needs a corrected document (or, later, human review).
- A document is **Verified** when it was read and took part in at least one passing check with no open problems. A read document with nothing to compare against shows "waiting to compare".
- When all needed documents are verified and there are no mismatches, the Documents review stage completes; if documents change later it reopens. C&F clearance is never completed by these checks.
- Every run is stored with the document versions it compared and the rules version, and checks re-run on their own when a document is read, replaced, removed or retyped, or when the shipment's HS code or port changes.

## Security notes

- Passwords are hashed with Argon2id. Login, registration, reset and invitation endpoints are rate limited.
- Access tokens last 15 minutes and are kept only in memory. Refresh tokens are httpOnly cookies, stored as SHA-256 hashes, rotated on every use; reuse of an old refresh token ends that session.
- Changing or resetting a password signs out other sessions. Removing a member ends their sessions.
- Every query that returns company data filters by the signed-in member's company. Records from another company return 404.
- Errors use one shape, `{ "error": { "code", "message", "details" } }`, without stack traces or submitted values.
- The audit log records sign-ins, profile and company changes, invitations and session changes, never passwords or tokens.
- Documents are never public. Downloads use links that expire after 5 minutes: S3 presigned URLs, or signed tokens served by the API with local storage. Storage keys contain IDs only, not file names. Audit entries record document type, size and file type, never file contents or names.
- In production use `STORAGE_BACKEND=s3` with a private bucket that blocks public access and has default encryption switched on. Local storage refuses to start in production.

## Environment variables

See `backend/.env.example` and `source/.env.example`. Never commit real `.env` files.

| Variable | Needed for | Where to get it |
| --- | --- | --- |
| `DATABASE_URL` | Backend | Your PostgreSQL server |
| `JWT_SECRET` | Backend, required in production | Generate a long random value |
| `APP_BASE_URL`, `CORS_ORIGINS` | Links in emails, cookie security, allowed frontend origin | Your deployment URL |
| `GOOGLE_CLIENT_ID` and `VITE_GOOGLE_CLIENT_ID` | Google sign-in | Google Cloud console, OAuth web client |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `MAIL_FROM` | Password reset and invitation emails | Your email provider |
| `STORAGE_BACKEND`, `STORAGE_LOCAL_PATH` | Where document files are kept (`local` for development, `s3` for production) | — |
| `STORAGE_ENDPOINT`, `STORAGE_BUCKET`, `STORAGE_ACCESS_KEY`, `STORAGE_SECRET_KEY`, `STORAGE_REGION` | S3-compatible storage (AWS S3, Cloudflare R2, MinIO) | Your storage provider's console; leave the endpoint empty for AWS |
| `MAX_UPLOAD_MB`, `MAX_FILES_PER_UPLOAD`, `DOWNLOAD_LINK_SECONDS` | Upload limits and download link lifetime | Optional |
| `ANTHROPIC_API_KEY` | AI document reading (leave empty to keep it off) | Claude Console (platform.claude.com), API keys. Server only, never in the frontend |
| `AI_MODEL`, `AI_MAX_ATTEMPTS`, `AI_REQUEST_TIMEOUT_SECONDS` | AI model and retry settings | Optional |
| `BUSINESS_TIMEZONE` | Calendar for "this month" and "arriving soon" on the Overview (default `Asia/Dhaka`) | Optional |

## Known limitations

- The profile photo is saved in the browser on that device only; it will move to private storage with the Settings work.
- AI reading has been tested with a stand-in provider; it has not yet been run against the real Anthropic API from this repository, because no key is configured here.
- The cross-document rules are a starting point for sea imports into Bangladesh, not a customs or legal determination. They should be reviewed with an experienced C&F agent before relying on them.
- There is no downloadable verification report yet; results are shown in the Document Center.
- Human review has no payment gateway: requests wait as "payment pending" until an administrator records the payment with the CLI or the admin API. There is no administrator screen yet. A paid review can only be cancelled by an administrator; refunds are handled outside Tradexa.
- Review references (REV-…) are numbered per importer company, so a reviewer can see the same reference from two importers; the importer's company name is shown next to it.
- The Overview summary is computed on each request from up to 200 active shipments. That is fine for one importer today; a company with far more would need a precomputed summary.
- Removed documents keep their stored files; a retention and purge policy is still to be decided.
- The sign-in email cannot be changed yet (it needs an email-verification step).
- Rate limiting is per API process. Use a shared store before running several API processes.
- Settings does not yet show signed-in devices or staff management, although the API supports both (`/api/v1/me/sessions`, `/api/v1/company/members`, `/api/v1/company/invitations`).

## Credits

We took help from Claude and Copilot for the frontend coding and Figma AI for the frontend design. For AI-generated video we used Google Flow.
