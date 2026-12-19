/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_GOOGLE_CLIENT_ID?: string;
  readonly VITE_GOOGLE_AUTH_ENDPOINT?: string;
  readonly VITE_DOCUMENT_VERIFICATION_ENDPOINT?: string;
  readonly VITE_HUMAN_REVIEW_ENDPOINT?: string;
  readonly VITE_BILL_OF_ENTRY_ENDPOINT?: string;
  /** Tradexa API origin. Empty = same origin (Vite proxy / Vercel rewrite). */
  readonly VITE_API_BASE_URL?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
