import { api, upload, type UploadProgress } from "./api";
import type { Page } from "./shipments";

export type ProcessingStatus = "UPLOADED" | "QUEUED" | "PROCESSING" | "PROCESSED" | "FAILED" | "REQUIRES_REUPLOAD";
export type VerificationStatus = "NOT_VERIFIED" | "PENDING" | "VERIFIED" | "MISMATCH_DETECTED" | "NEEDS_REVIEW" | "NOT_APPLICABLE";
export type RequirementLevel = "REQUIRED" | "CONDITIONAL" | "OPTIONAL" | "NOT_APPLICABLE";
export type RequirementState = "missing" | "uploaded" | "processing" | "needs_attention" | "ready" | "not_needed";

export type DocumentCategory = { code: string; name: string; position: number };
export type DocumentType = { code: string; name: string; category: string; typical_issuer: string | null; uploadable: boolean };

export type DocumentVersion = {
  id: string;
  version_number: number;
  original_filename: string;
  mime_type: string;
  size_bytes: number;
  sha256: string;
  uploaded_at: string;
  uploaded_by: string | null;
  processing_status: ProcessingStatus;
  verification_status: VerificationStatus;
  superseded_at: string | null;
  change_note: string | null;
};

export type TradeDocument = {
  id: string;
  shipment_id: string;
  shipment_reference: string;
  document_type: string;
  document_type_name: string;
  category: string;
  issuer: string | null;
  associated_party: string | null;
  document_date: string | null;
  processing_status: ProcessingStatus;
  verification_status: VerificationStatus;
  current_version: DocumentVersion | null;
  version_count: number;
  created_at: string;
  updated_at: string;
};

export type Requirement = {
  document_type: string;
  document_type_name: string;
  category: string;
  requirement: RequirementLevel;
  condition: string | null;
  condition_applies: boolean | null;
  needed: boolean;
  set_by: "RULE" | "USER";
  note: string | null;
  source: string | null;
  source_verified: boolean;
  document_ids: string[];
  state: RequirementState;
};

export type Readiness = {
  shipment_id: string;
  readiness_percent: number;
  upload_percent: number;
  needed: number;
  ready: number;
  uploaded: number;
  missing: number;
  needs_attention: number;
  unconfirmed_conditions: number;
  not_applicable: number;
  verification_available: boolean;
  formula: string;
  requirements: Requirement[];
};

export type UploadResult = { filename: string; ok: boolean; document: TradeDocument | null; error: { code: string; message: string } | null };

export const ACCEPTED_TYPES = ".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png";
export const MAX_UPLOAD_MB = 20;

export const REQUIREMENT_LABELS: Record<RequirementLevel, string> = {
  REQUIRED: "Required",
  CONDITIONAL: "Conditional",
  OPTIONAL: "Optional",
  NOT_APPLICABLE: "Not applicable",
};

/** The badge for a document: verification first, then processing. Uploaded is never shown as verified. */
export function documentBadge(doc: Pick<TradeDocument, "processing_status" | "verification_status">): [string, string] {
  switch (doc.verification_status) {
    case "VERIFIED": return ["Verified", "green"];
    case "MISMATCH_DETECTED": return ["Mismatch detected", "red"];
    case "NEEDS_REVIEW": return ["Needs a check", "amber"];
    case "PENDING": return ["Read · waiting to compare", "purple"];
    default: break;
  }
  switch (doc.processing_status) {
    case "FAILED": return ["Processing failed", "red"];
    case "REQUIRES_REUPLOAD": return ["Re-upload needed", "red"];
    case "QUEUED": return ["Waiting for AI", "blue"];
    case "PROCESSING": return ["AI reading", "blue"];
    case "PROCESSED": return ["Read by AI · not verified", "purple"];
    default: return ["Uploaded · not checked", "slate"];
  }
}

export function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

export const documentsApi = {
  types: () => api<{ categories: DocumentCategory[]; types: DocumentType[] }>("/document-types"),
  list: (params: Record<string, string>) => api<Page<TradeDocument>>(`/documents?${new URLSearchParams({ limit: "100", ...params })}`),
  readiness: (shipmentId: string) => api<Readiness>(`/shipments/${shipmentId}/readiness`),
  versions: (id: string) => api<DocumentVersion[]>(`/documents/${id}/versions`),
  upload: (shipmentId: string, files: File[], documentType: string, onProgress?: UploadProgress) =>
    upload<{ results: UploadResult[] }>(`/shipments/${shipmentId}/documents`, () => {
      const form = new FormData();
      for (const file of files) form.append("files", file);
      if (documentType) form.append("document_type", documentType);
      return form;
    }, onProgress),
  addVersion: (id: string, file: File, note: string, onProgress?: UploadProgress) =>
    upload<TradeDocument>(`/documents/${id}/versions`, () => {
      const form = new FormData();
      form.append("file", file);
      if (note) form.append("note", note);
      return form;
    }, onProgress),
  update: (id: string, body: { document_type?: string }) => api<TradeDocument>(`/documents/${id}`, { method: "PATCH", json: body }),
  remove: (id: string) => api<{ message: string }>(`/documents/${id}`, { method: "DELETE" }),
  downloadLink: (versionId: string) => api<{ url: string; expires_in: number; filename: string }>(`/document-versions/${versionId}/download`),
  updateRequirement: (shipmentId: string, typeCode: string, body: { condition_applies?: boolean | null; requirement?: RequirementLevel; note?: string }) =>
    api<Readiness>(`/shipments/${shipmentId}/requirements/${typeCode}`, { method: "PATCH", json: body }),
};
