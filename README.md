# Tradexa Source Package

This package contains the complete Tradexa React + Vite website.

## Contents
- `source/`: Editable HTML shell, React/TypeScript application, CSS, configuration, and assets.
- `production-build/`: Compiled browser-ready HTML, CSS, JavaScript, and image assets.
- `FOLDER_STRUCTURE.txt`: Folder guide.

## Run the source
1. Install Node.js 22 and pnpm.
2. Open a terminal in `source/`.
3. Run `pnpm install`.
4. Run `pnpm dev`.

## Build
Run `pnpm build` from `source/`.

Authentication and payment are prototype simulations. Production use requires secure backend services.

## Verification workflow prototype

The frontend-only registration verification flow uses browser `localStorage` for mock application and account-status state. Status values include `PENDING_VERIFICATION`, `APPROVED`, `REJECTED`, and `VERIFIED`. The admin mock can approve or reject an application and generate a mock approval notification; approved users can enter mock OTP `123456` to change the browser state to `VERIFIED`.

This is demonstration code only: OTP values are visible to the browser, email is not sent, and frontend redirects/local-storage checks are not security boundaries. Production deployment requires a backend, persistent database, secure hashed OTP storage and expiry/one-time-use controls, rate limiting, email delivery, server-side authorization, and protected APIs/routes.

## Importer document verification

The importer Document Center first stages selected files, then stores successfully uploaded files, original versions, and confirmed correction history in browser IndexedDB scoped to the signed-in email. It accepts non-empty PDF/JPG/JPEG/PNG files up to 20 MB each. Uploading saves files locally; it does not start verification. Submission is enabled only when the import request reference is set and at least one uploaded file exists for each required type: Proforma Invoice (PI), Purchase Order (PO), Letter of Credit (LC), Commercial Invoice, Packing List, Bill of Lading (B/L), Certificate of Origin (COO), Insurance Certificate, BIN Certificate, and Import Permit / NOC. Other is optional. Verification starts only after the importer submits. Without a configured verification API, documents remain **Pending Review**; OCR success alone never marks a document verified. The UI does not claim that a document is authentic or Customs-approved.

Connect a same-origin or CORS-enabled backend by setting `VITE_DOCUMENT_VERIFICATION_ENDPOINT` and `VITE_HUMAN_REVIEW_ENDPOINT` in `source/.env.local`, then restart Vite:

- `POST {VITE_DOCUMENT_VERIFICATION_ENDPOINT}` is called only after valid submission and accepts multipart fields `file`, `documentType`, `documentId`, and `importRequestId`. Return JSON with an explicit `status` (`Verified`, `Issues Found`, `Processing`, or `Pending Review`), an `issues` array (`id`, `field`, `explanation`, optional `extractedValue`, `expectedValue`, `sourceDocument`, and 1-based `page`), optional canonical `identifiedDocumentType`, optional `verificationId`, and optional `missingDocuments` string array. Identify the document type, extract information, and compare relevant fields across the submitted documents. Only return `Verified` after document and cross-document checks have completed; a response with issues or a mismatch between the selected and AI-identified type is displayed as `Issues Found`.
- `POST {VITE_DOCUMENT_VERIFICATION_ENDPOINT}/corrections/suggest` receives issue and verification identifiers and must return `originalValue`, `suggestedValue`, and `explanation`. `POST .../corrections/confirm` records the importer's explicit confirmation and must return `{ "applied": true }`. The browser retains the uploaded original and records the correction as separate history; the service must not silently edit or replace the source file.
- `POST {VITE_HUMAN_REVIEW_ENDPOINT}/quote` receives `documentId` and `issueId`, and returns `{ "quoteId": "...", "fee": 200, "currency": "BDT" }` (the amount is an example, not a configured price). After the fee is displayed, `POST .../requests` receives the quote and issue identifiers and must handle payment and reviewer assignment server-side. Return an explicit review `{ "id": "...", "status": "Awaiting payment|Assigned|In review|Completed|Cancelled", "fee": 200, "currency": "BDT", "paymentUrl": "https://...", "reviewer": "...", "comments": "...", "correctedResult": "..." }`; `paymentUrl` is required while status is `Awaiting payment`. `GET .../requests/{id}` returns the latest review state. Payment, reviewer availability, and review results are not simulated by this frontend.

These APIs must authenticate and authorize the importer, validate uploads and request ownership, perform OCR and evidence-based comparisons server-side, protect file storage, and verify payments/reviewer assignment server-side. Browser IndexedDB is local persistence, not a production document repository. The verification summary's Find C&F Agent action uses the existing Agents sidebar route; when `localStorage.tradexa-cf-assignment` contains an assigned record (`{ "status": "assigned", "agentId": "..." }`), it opens the existing Clearance assignment page instead.

## Development-only developer account

The Vite development server can seed and authenticate a dedicated `DEVELOPER` account. Set `TRADexa_DEV_PASSWORD` to the desired development password and run `npm run seed:dev-account` from `source/`. The account file is written under ignored `source/.dev/` with a salted scrypt password hash; it is not a database and should not be deployed.

The provided development account is:
- Email: `developer@tradexa.local`
- Name: `Tradexa Developer`
- Role/status: `DEVELOPER` / `VERIFIED`

Do not commit `.dev/` or expose `TRADexa_DEV_PASSWORD` through `VITE_` variables. The Vite middleware is attached only to `vite` development serving and is unavailable in production builds/previews. Ordinary registration cannot assign `DEVELOPER`.

### Access the developer account from the local network
Start Vite bound to all interfaces:

```sh
cd source
pnpm dev --host 0.0.0.0
```

On another device on the same network, open the `Network` URL printed by Vite (normally `http://<this-machine-ip>:8443/`) and sign in with the developer email and the password used when seeding `.dev/tradexa-developer.json`. The machine hosting Vite must remain running and reachable, and the `.dev/` account must exist on that machine. This is development-network access only; it is not internet or production deployment.

The developer role can open all application dashboard sections, including Application Admin and Verification Status, plus Notifications and Settings.

For access from a deployed or internet URL, implement the credentials through a secure backend/authentication provider and set its session-cookie and authorization policy. The development-only `__tradexa_dev` middleware and ignored `.dev/` account must not be used as production authentication.

## Google sign-in scaffold
Copy `source/.env.example` to `source/.env.local` and set `VITE_GOOGLE_CLIENT_ID` to the Google OAuth web client ID. The Google button posts the returned identity credential as JSON (`{ "credential": "..." }`) to `VITE_GOOGLE_AUTH_ENDPOINT` (default: `/api/auth/google`). The API must verify the Google credential server-side and return `{ "name": "...", "email": "...", "role": "Importer" }` with a supported role. Until that API and OAuth client are configured, Google sign-in is unavailable.

Password recovery is a UI prototype only: it uses the demo code `123456`, does not send email, and does not change a server password. Production password recovery must be implemented by the authentication backend.

##Credits
We took help from Claude and Copilot for the frontend coding and Figma AI for the frontend design.
Also, for AI-generated video we used Google Flow.
