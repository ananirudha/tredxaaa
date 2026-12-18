/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_GOOGLE_CLIENT_ID?: string;
  readonly VITE_GOOGLE_AUTH_ENDPOINT?: string;
  readonly VITE_DOCUMENT_VERIFICATION_ENDPOINT?: string;
  readonly VITE_HUMAN_REVIEW_ENDPOINT?: string;
  readonly VITE_BILL_OF_ENTRY_ENDPOINT?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
