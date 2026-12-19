// Trade workflow API: import requests, documents, AI verification, human review,
// C&F assignments, Bill of Entry, clearance stages, reviews, complaints, notifications.
// Document types, ports and clearance stages travel as the labels shown on screen.

import { apiFetch, apiFetchBlob, apiUpload, newIdempotencyKey, type PaymentMethod } from "./api";

export type ImportRequestStatus = "OPEN" | "IN_CLEARANCE" | "COMPLETED" | "CANCELLED";
export type AssignmentStatus = "AWAITING_ACCEPTANCE" | "ACCEPTED" | "DECLINED" | "COMPLETED" | "CANCELLED";
export type LinkStatus = "PENDING_CONFIRMATION" | "CONFIRMED" | "DECLINED";
export type VerificationResult = "PROCESSING" | "VERIFIED" | "ISSUES_FOUND" | "PENDING_REVIEW" | "FAILED";
export type JobStatus = "QUEUED" | "RUNNING" | "SUCCEEDED" | "FAILED" | "TIMED_OUT";

export type ExporterLink = { exporter_id: string; exporter_company: string; status: LinkStatus; requested_at: string; responded_at: string | null };
export type AssignmentSummary = { id: string; agent_id: string; agent_company: string; status: AssignmentStatus; authorized_at: string; accepted_at: string | null };
export type ImportRequest = {
  id: string; reference: string; importer_company: string; title: string; hs_code: string | null;
  quantity: string | null; unit: string | null; origin_country: string; port_of_entry: string;
  exporter_name: string | null; exporter_country: string | null; status: ImportRequestStatus;
  submitted_at: string | null; completed_at: string | null; cancelled_at: string | null;
  created_at: string; updated_at: string; exporter_link: ExporterLink | null;
  assignment: AssignmentSummary | null; document_count: number;
};
export type ImportRequestInput = {
  title: string; hs_code?: string | null; quantity?: string | null; unit?: string | null;
  origin_country: string; port_of_entry: string; exporter_name?: string | null; exporter_country?: string | null;
};
export type Exporter = { id: string; company: string; country: string | null; city: string | null };

export type Correction = { original_value: string; suggested_value: string; explanation: string; confirmed_at: string };
export type HumanReview = {
  id: string; issue_id: string | null; status: string; fee: number; currency: string; reviewer: string | null;
  comments: string | null; corrected_result: string | null; created_at: string; job_id: string | null; job_status: string | null;
};
/** mismatch | missing | type | rule from Tradexa's built-in checks; null from an external service. */
export type IssueKind = "mismatch" | "missing" | "type" | "rule";
export type Issue = {
  id: string; field: string; extracted_value: string | null; expected_value: string | null; explanation: string;
  source_document: string | null; page: number | null; kind: IssueKind | null; can_suggest: boolean;
  resolved: boolean; corrections: Correction[]; human_reviews: HumanReview[];
};
export type ExtractedField = { label: string; value: string; page: number | null };
export type Verification = {
  id: string; version_id: string; status: VerificationResult; identified_document_type: string | null;
  missing_documents: string[]; issues: Issue[]; engine: string | null; extracted_fields: Record<string, ExtractedField>;
  notes: string[]; recorded_at: string; job_id: string | null; job_status: JobStatus | null; job_error: string | null;
};
export type Version = { id: string; version: number; filename: string; size: number; content_type: string; uploaded_at: string };
export type TradeDocument = {
  id: string; import_request_id: string; document_type: string; current_version_id: string | null;
  submitted_at: string | null; removed_at: string | null; versions: Version[];
  verification: Verification | null; history: Verification[]; new_since_seen: boolean | null;
};
export type DocumentList = {
  import_request_id: string; reference: string; documents: TradeDocument[]; required_types: string[];
  missing_types: string[]; reported_missing: string[]; files_available: boolean;
};
export type Requirements = {
  required_types: string[]; all_types: string[]; ports: string[]; max_file_bytes: number;
  verification_available: boolean; verification_engine: "external" | "local" | null; ocr_available: boolean;
  human_review_available: boolean; bill_of_entry_available: boolean; human_review_fee: number; currency: string;
};
export type DocumentValidation = { complete: boolean; required_types: string[]; uploaded_types: string[]; missing_types: string[]; message: string | null };
export type Job = {
  id: string; kind: string; status: JobStatus; attempt: number; entity_type: string | null; entity_id: string | null;
  error_code: string | null; error_message: string | null; result: Record<string, string> | null;
  queued_at: string; finished_at: string | null;
};

export type Agent = {
  id: string; company: string; customs_station: string | null; district: string | null; city: string | null;
  licence_expiry_date: string | null; licence_valid: boolean | null; average_rating: number | null;
  review_count: number; completed_assignments: number;
};
export type Assignment = {
  id: string; import_request_id: string; import_request_reference: string; import_request_title: string;
  port_of_entry: string; importer_id: string; importer_company: string; agent_id: string; agent_company: string;
  status: AssignmentStatus; authorized_at: string; accepted_at: string | null; declined_at: string | null;
  decline_reason: string | null; completed_at: string | null; cancelled_at: string | null; cancel_reason: string | null;
  created_at: string; updated_at: string; existing: boolean; bill_of_entry: "none" | "draft" | "finalized";
  latest_stage: string | null; new_document_versions: number; has_review: boolean;
};
export type DraftField = {
  key: string; label: string; group: string; value: string; aiValue?: string | null; comment?: string | null;
  sourceDocument?: string | null; page?: number | null; confidence?: number | null;
};
export type DraftIssue = { field?: string | null; explanation: string; values?: { document: string; value: string; page?: number | null }[] | null };
export type Draft = {
  id: string; version: number; kind: "AI_DRAFT" | "MANUAL_DRAFT" | "AGENT_REVISION" | "FINALIZED";
  fields: DraftField[]; missing_information: DraftIssue[]; inconsistencies: DraftIssue[];
  general_comment: string | null; based_on: { documentId?: string; versionId?: string; type?: string; fileName?: string }[];
  created_at: string; created_by: string | null; finalized_by: string | null;
};
export type ClearanceDocument = { id: string; document_type: string; filename: string; size: number; content_type: string; uploaded_at: string; uploaded_by: string | null };
export type StatusUpdate = { id: string; stage: string; note: string; created_at: string; created_by: string | null; document_ids: string[] };
export type Review = { id: string; assignment_id: string; rating: number; comment: string; created_at: string; hidden: boolean };
export type AssignmentDetail = Assignment & {
  drafts: Draft[]; clearance_documents: ClearanceDocument[]; status_updates: StatusUpdate[]; review: Review | null;
};
export type TimelineEvent = { at: string; kind: string; title: string; detail: string | null; actor: string | null };
export type ExporterRequest = {
  id: string; reference: string; importer_company: string; title: string; hs_code: string | null; port_of_entry: string;
  origin_country: string; status: ImportRequestStatus; link_status: LinkStatus; requested_at: string; responded_at: string | null;
};
export type ComplaintCategory = "SERVICE_ISSUE" | "DOCUMENT_ISSUE" | "PAYMENT_ISSUE" | "REVIEW_REPORT" | "FRAUD_SUSPICION" | "OTHER";
export type Complaint = {
  id: string; category: ComplaintCategory; description: string; status: "OPEN" | "IN_REVIEW" | "RESOLVED" | "DISMISSED";
  is_dispute: boolean; import_request_id: string | null; assignment_id: string | null; review_id: string | null;
  resolution_note: string | null; resolved_at: string | null; created_at: string; updated_at: string;
};

export type Notification = {
  id: string; kind: string; title: string; body: string; link: { page?: string; id?: string; action?: string } | null;
  entity_type: string | null; entity_id: string | null; read_at: string | null; created_at: string;
};
export type NotificationPage = { items: Notification[]; total: number; unread: number; page: number; size: number };
export type NotificationPreference = { kind: string; label: string; email: boolean };

export const CLEARANCE_DOCUMENT_TYPES = [
  "Final Bill of Entry", "Customs Assessment Notice", "Duty/Tax Payment Challan", "Inspection Report",
  "Customs Release Order", "Port Gate Pass", "Other supporting document",
];
/** Each stage, the document it records and whether that document may be left out. */
export const CLEARANCE_STAGES: { stage: string; document: string; optional: boolean }[] = [
  { stage: "Bill of Entry submitted to Customs", document: "Final Bill of Entry", optional: false },
  { stage: "Customs assessment received", document: "Customs Assessment Notice", optional: false },
  { stage: "Duties and taxes paid", document: "Duty/Tax Payment Challan", optional: false },
  { stage: "Physical inspection", document: "Inspection Report", optional: true },
  { stage: "Customs release order issued", document: "Customs Release Order", optional: false },
  { stage: "Port gate pass issued", document: "Port Gate Pass", optional: false },
];

export const VERIFICATION_LABELS: Record<VerificationResult, string> = {
  PROCESSING: "Processing", VERIFIED: "Verified", ISSUES_FOUND: "Issues Found", PENDING_REVIEW: "Pending Review", FAILED: "Check failed",
};
export const ASSIGNMENT_LABELS: Record<AssignmentStatus, string> = {
  AWAITING_ACCEPTANCE: "Awaiting acceptance", ACCEPTED: "Accepted", DECLINED: "Declined", COMPLETED: "Completed", CANCELLED: "Cancelled",
};
export const REQUEST_LABELS: Record<ImportRequestStatus, string> = {
  OPEN: "Open", IN_CLEARANCE: "In clearance", COMPLETED: "Completed", CANCELLED: "Cancelled",
};

function query(params: Record<string, string | number | boolean | undefined | null>): string {
  const search = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => { if (value !== undefined && value !== null && value !== "") search.set(key, String(value)); });
  const text = search.toString();
  return text ? `?${text}` : "";
}

function form(file: File, fields: Record<string, string | undefined>): FormData {
  const body = new FormData();
  body.append("file", file);
  Object.entries(fields).forEach(([key, value]) => { if (value) body.append(key, value); });
  return body;
}

export const tradeApi = {
  requirements: () => apiFetch<Requirements>("/api/import-requests/requirements", { auth: false }),
  listRequests: (status?: ImportRequestStatus) => apiFetch<ImportRequest[]>(`/api/import-requests${query({ status })}`),
  getRequest: (id: string) => apiFetch<ImportRequest>(`/api/import-requests/${id}`),
  createRequest: (body: ImportRequestInput) => apiFetch<ImportRequest>("/api/import-requests", { method: "POST", body }),
  updateRequest: (id: string, body: Partial<ImportRequestInput>) => apiFetch<ImportRequest>(`/api/import-requests/${id}`, { method: "PATCH", body }),
  cancelRequest: (id: string, reason: string) => apiFetch<ImportRequest>(`/api/import-requests/${id}/cancel`, { method: "POST", body: { reason } }),
  searchExporters: (q: string) => apiFetch<Exporter[]>(`/api/exporters${query({ q })}`),
  linkExporter: (id: string, exporterId: string) => apiFetch<ImportRequest>(`/api/import-requests/${id}/exporter`, { method: "POST", body: { exporter_id: exporterId } }),
  unlinkExporter: (id: string) => apiFetch<ImportRequest>(`/api/import-requests/${id}/exporter`, { method: "DELETE" }),

  documents: (requestId: string) => apiFetch<DocumentList>(`/api/import-requests/${requestId}/documents`),
  upload: (requestId: string, documentType: string, file: File, replaceDocumentId?: string) =>
    apiFetch<DocumentList>(`/api/import-requests/${requestId}/documents`, { method: "POST", body: form(file, { document_type: documentType, replace_document_id: replaceDocumentId }) }),
  /** Upload with real progress (0–1); resolves only once the server has stored the file. */
  uploadWithProgress: (requestId: string, documentType: string, file: File, onProgress: (fraction: number) => void, replaceDocumentId?: string, signal?: AbortSignal) =>
    apiUpload<DocumentList>(`/api/import-requests/${requestId}/documents`, form(file, { document_type: documentType, replace_document_id: replaceDocumentId }), onProgress, signal),
  validateDocuments: (requestId: string) => apiFetch<DocumentValidation>(`/api/import-requests/${requestId}/documents/validation`),
  removeDocument: (documentId: string) => apiFetch<void>(`/api/documents/${documentId}`, { method: "DELETE" }),
  versionFile: (documentId: string, versionId: string) => apiFetchBlob(`/api/documents/${documentId}/versions/${versionId}/file`),
  verify: (documentId: string) => apiFetch<Job>(`/api/documents/${documentId}/verify`, { method: "POST" }),
  submit: (requestId: string) => apiFetch<{ import_request: ImportRequest; jobs: Job[] }>(`/api/import-requests/${requestId}/submit`, { method: "POST" }),
  suggest: (verificationId: string, issueId: string) =>
    apiFetch<Job>(`/api/verifications/${verificationId}/issues/${encodeURIComponent(issueId)}/corrections/suggest`, { method: "POST" }),
  confirm: (verificationId: string, issueId: string, suggestionJobId: string) =>
    apiFetch<Job>(`/api/verifications/${verificationId}/issues/${encodeURIComponent(issueId)}/corrections/confirm`, { method: "POST", body: { suggestion_job_id: suggestionJobId } }),
  job: (id: string) => apiFetch<Job>(`/api/ai-jobs/${id}`),
  retryJob: (id: string) => apiFetch<Job>(`/api/ai-jobs/${id}/retry`, { method: "POST" }),

  reviewQuote: (documentId: string, issueId?: string) => apiFetch<{ fee: number; currency: string }>("/api/human-reviews/quote", { method: "POST", body: { document_id: documentId, issue_id: issueId } }),
  requestReview: (body: { document_id: string; verification_id?: string; issue_id?: string; method: PaymentMethod; simulate_failure?: boolean }, idempotencyKey = newIdempotencyKey()) =>
    apiFetch<HumanReview>("/api/human-reviews", { method: "POST", body, headers: { "Idempotency-Key": idempotencyKey } }),
  refreshReview: (id: string) => apiFetch<Job>(`/api/human-reviews/${id}/refresh`, { method: "POST" }),

  agents: (params: { q?: string; station?: string; page?: number; size?: number } = {}) =>
    apiFetch<{ items: Agent[]; total: number; page: number; size: number }>(`/api/cnf-agents${query(params)}`),
  authorize: (requestId: string, agentId: string) => apiFetch<Assignment>(`/api/import-requests/${requestId}/assignment`, { method: "POST", body: { agent_id: agentId } }),
  assignments: (params: { status?: AssignmentStatus; import_request_id?: string } = {}) => apiFetch<Assignment[]>(`/api/assignments${query(params)}`),
  assignment: (id: string) => apiFetch<AssignmentDetail>(`/api/assignments/${id}`),
  accept: (id: string) => apiFetch<AssignmentDetail>(`/api/assignments/${id}/accept`, { method: "POST" }),
  decline: (id: string, reason: string) => apiFetch<AssignmentDetail>(`/api/assignments/${id}/decline`, { method: "POST", body: { reason } }),
  cancelAssignment: (id: string, reason: string) => apiFetch<AssignmentDetail>(`/api/assignments/${id}/cancel`, { method: "POST", body: { reason } }),
  timeline: (id: string) => apiFetch<TimelineEvent[]>(`/api/assignments/${id}/timeline`),
  assignmentDocuments: (id: string) => apiFetch<DocumentList>(`/api/assignments/${id}/documents`),
  markSeen: (id: string, documentId: string) => apiFetch<void>(`/api/assignments/${id}/documents/${documentId}/seen`, { method: "POST" }),
  aiDraft: (id: string) => apiFetch<Job>(`/api/assignments/${id}/bill-of-entry/ai-draft`, { method: "POST" }),
  saveDraft: (id: string, body: { kind?: "MANUAL_DRAFT" | "AGENT_REVISION"; fields: { key: string; value: string; comment?: string | null }[]; general_comment?: string | null }) =>
    apiFetch<Draft[]>(`/api/assignments/${id}/bill-of-entry`, { method: "POST", body }),
  finalize: (id: string, version: number) => apiFetch<Draft[]>(`/api/assignments/${id}/bill-of-entry/${version}/finalize`, { method: "POST" }),
  uploadClearance: (id: string, documentType: string, file: File) =>
    apiFetch<AssignmentDetail>(`/api/assignments/${id}/clearance-documents`, { method: "POST", body: form(file, { document_type: documentType }) }),
  clearanceFile: (id: string, documentId: string) => apiFetchBlob(`/api/assignments/${id}/clearance-documents/${documentId}/file`),
  recordStage: (id: string, body: { stage: string; note: string; document_ids: string[] }) =>
    apiFetch<AssignmentDetail>(`/api/assignments/${id}/status-updates`, { method: "POST", body }),
  review: (id: string, rating: number, comment: string) => apiFetch<Review>(`/api/assignments/${id}/review`, { method: "POST", body: { rating, comment } }),

  exporterRequests: () => apiFetch<ExporterRequest[]>("/api/exporter/import-requests"),
  answerLink: (requestId: string, confirm: boolean) => apiFetch<void>(`/api/exporter/import-requests/${requestId}/${confirm ? "confirm" : "decline"}`, { method: "POST" }),

  complaints: () => apiFetch<Complaint[]>("/api/complaints"),
  fileComplaint: (body: { category: ComplaintCategory; description: string; import_request_id?: string; assignment_id?: string; review_id?: string; is_dispute?: boolean }) =>
    apiFetch<Complaint>("/api/complaints", { method: "POST", body }),
};

export const notificationsApi = {
  list: (params: { unread?: boolean; page?: number; size?: number } = {}) => apiFetch<NotificationPage>(`/api/notifications${query(params)}`),
  unreadCount: () => apiFetch<{ unread: number }>("/api/notifications/unread-count"),
  read: (id: string) => apiFetch<Notification>(`/api/notifications/${id}/read`, { method: "POST" }),
  readAll: () => apiFetch<{ unread: number }>("/api/notifications/read-all", { method: "POST" }),
  preferences: () => apiFetch<NotificationPreference[]>("/api/users/me/notification-preferences"),
  setPreferences: (email: Record<string, boolean>) => apiFetch<NotificationPreference[]>("/api/users/me/notification-preferences", { method: "PUT", body: { email } }),
};

/** Wait for an AI job to finish (polls every 1.5 s, gives up after `timeoutMs`). */
export async function waitForJob(id: string, timeoutMs = 120_000): Promise<Job> {
  const started = Date.now();
  for (;;) {
    const job = await tradeApi.job(id);
    if (job.status !== "QUEUED" && job.status !== "RUNNING") return job;
    if (Date.now() - started > timeoutMs) return job;
    await new Promise((resolve) => window.setTimeout(resolve, 1500));
  }
}

export function formatSize(bytes: number): string {
  return bytes >= 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

export function formatDate(value: string | null | undefined): string {
  return value ? new Date(value).toLocaleString() : "—";
}

export function formatMoney(minor: number, currency = "BDT"): string {
  return `${currency === "BDT" ? "৳" : `${currency} `}${(minor / 100).toLocaleString(undefined, { maximumFractionDigits: 2 })}`;
}

export function openBlob(blob: Blob): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

export function downloadBlob(blob: Blob, name: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

export function errorText(error: unknown, fallback = "Something went wrong. Please try again."): string {
  return error instanceof Error && error.message ? error.message : fallback;
}

/** Re-run `load` every `ms` and when the tab regains focus. */
export function startPolling(load: () => void, ms = 30_000): () => void {
  const timer = window.setInterval(() => { if (document.visibilityState === "visible") load(); }, ms);
  const onFocus = () => load();
  window.addEventListener("focus", onFocus);
  return () => { window.clearInterval(timer); window.removeEventListener("focus", onFocus); };
}

const LEGACY_NOTICE_KEY = "tradexa-legacy-browser-data-notice";
/** True once, if this browser still holds trade data from the old in-browser version. */
export async function hasLegacyBrowserData(): Promise<boolean> {
  try {
    if (localStorage.getItem(LEGACY_NOTICE_KEY)) return false;
    if (localStorage.getItem("tradexa-cf-assignment")) return true;
    const databases = await (indexedDB.databases?.() ?? Promise.resolve([]));
    return databases.some((db) => db.name === "tradexa-document-verification" || db.name === "tradexa-clearance");
  } catch {
    return false;
  }
}
export function dismissLegacyNotice(): void {
  try { localStorage.setItem(LEGACY_NOTICE_KEY, "1"); } catch { /* private mode */ }
}
