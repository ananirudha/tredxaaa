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

## Business verification

Registration, documents, payment and the administrator's review run on the backend (`backend/`). An administrator approves, rejects or requests changes from **Business Verification**; an applicant asked for changes is taken back into the registration flow to fix the named sections and re-upload the named documents, then resubmits without paying again. See [backend/README.md](backend/README.md).

## Import requests, document verification and C&F clearance

The trade workflow is stored on the server. Nothing is kept in the browser any more; data an older version left in IndexedDB/localStorage is not migrated, and the app shows a one-time notice when it finds some.

1. **Importer → Document Center:** create an import request (it gets an `IR-…` reference), optionally link a verified exporter, upload each required document type (PDF/JPG/PNG, up to 20 MB, every version kept) and submit. When the AI verification service is configured on the server, each document is checked and issues can be corrected (AI suggestion → importer confirmation; the original file is never changed) or sent for paid human review. Without it, documents stay **Pending Review** and the importer can still continue, with a warning.
2. **Importer → Find C&F Agents:** pick a verified agent and authorize them for one import request.
3. **C&F agent → Clearance Management:** accept or decline, see the importer's documents (new and replaced files are flagged), prepare the Bill of Entry (AI draft or manual), review and finalize it, then record each clearance stage with its Customs document. Recording the port gate pass completes the request.
4. **Importer → Clearance:** follow progress, download clearance documents, leave a review and report a problem.
5. **Exporter → Buyer Requests:** confirm or decline import requests that name them.
6. **Administrator:** overview, users, verification queue, trade monitoring (complaints and reviews included), reports with CSV/Excel export, AI monitoring, audit log and settings.

The AI services (verification, human review, Bill of Entry) are called by the backend only; configure them with the `AI_*` variables in `backend/.env.example`. The browser never talks to them directly, so the former `VITE_DOCUMENT_VERIFICATION_ENDPOINT`, `VITE_HUMAN_REVIEW_ENDPOINT` and `VITE_BILL_OF_ENTRY_ENDPOINT` variables are gone. AI results assist review; they do not prove authenticity or constitute Customs approval.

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
