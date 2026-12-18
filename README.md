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
