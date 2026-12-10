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

## Google sign-in scaffold
Copy `source/.env.example` to `source/.env.local` and set `VITE_GOOGLE_CLIENT_ID` to the Google OAuth web client ID. The Google button posts the returned identity credential as JSON (`{ "credential": "..." }`) to `VITE_GOOGLE_AUTH_ENDPOINT` (default: `/api/auth/google`). The API must verify the Google credential server-side and return `{ "name": "...", "email": "...", "role": "Importer" }` with a supported role. Until that API and OAuth client are configured, Google sign-in is unavailable.

Password recovery is a UI prototype only: it uses the demo code `123456`, does not send email, and does not change a server password. Production password recovery must be implemented by the authentication backend.

##Credits
We took help from Claude and Copilot for the frontend coding and Figma AI for the frontend design.
Also, for AI-generated video we used Google Flow.
