import { api } from "./api";

export type AiStatus = {
  configured: boolean;
  provider: string;
  policy_version: string;
  policy_text: string;
  consent: { granted_at: string; granted_by: string | null; policy_version: string; current: boolean } | null;
  can_manage: boolean;
};

export type JobStatus = "QUEUED" | "RUNNING" | "SUCCEEDED" | "FAILED" | "CANCELLED";

export type ExtractedField = { key: string; label: string; value: string; page: number | null; quote: string | null };

export type DocumentExtraction = {
  document_id: string;
  version_id: string;
  job: { status: JobStatus; attempts: number; error_code: string | null; updated_at: string } | null;
  extraction: {
    model: string;
    created_at: string;
    readability: "READABLE" | "PARTLY_READABLE" | "UNREADABLE";
    detected_type: string | null;
    suggested_type: { code: string; name: string } | null;
    fields: ExtractedField[];
    notes: string[];
  } | null;
};

const ERROR_MESSAGES: Record<string, string> = {
  ai_rate_limited: "The AI service was busy.",
  ai_unreachable: "The AI service could not be reached.",
  ai_server_error: "The AI service had a problem.",
  ai_declined: "The AI service declined to read this file.",
  ai_bad_request: "The AI service could not open this file. It may be damaged, password-protected or too long.",
  ai_output_truncated: "The document was too long to read in one go.",
  ai_auth_failed: "The server's AI key was not accepted. Contact Tradexa support.",
  ai_permission_denied: "The server's AI key was not accepted. Contact Tradexa support.",
  file_missing: "The stored file could not be found.",
};

export function processingErrorMessage(code: string | null | undefined): string {
  return (code && ERROR_MESSAGES[code]) || "The document could not be read.";
}

export const aiApi = {
  status: () => api<AiStatus>("/ai/status"),
  grant: (policyVersion: string) => api<{ message: string }>("/ai/consent", { method: "POST", json: { accept: true, policy_version: policyVersion } }),
  withdraw: () => api<{ message: string }>("/ai/consent", { method: "DELETE" }),
  process: (documentId: string) => api<{ message: string }>(`/documents/${documentId}/process`, { method: "POST" }),
  extraction: (documentId: string) => api<DocumentExtraction>(`/documents/${documentId}/extraction`),
};
