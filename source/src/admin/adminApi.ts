// Administrator API client (/api/admin/*). Every endpoint requires the Administrator role;
// other roles get 403, which the pages show as "Administrator access only".

import {
  apiFetch, apiFetchBlob,
  type AccountStatus, type AdminUser, type Application, type ApplicationPayment, type ApplicationStatus,
  type DocumentKind, type Role, type VerificationState,
} from "../api";

export type Page<T> = { items: T[]; total: number; page: number; size: number };
type Params = Record<string, string | number | boolean | undefined | null>;

function query(params: Params): string {
  const search = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => { if (value !== undefined && value !== null && value !== "") search.set(key, String(value)); });
  const text = search.toString();
  return text ? `?${text}` : "";
}

export type AuditEvent = {
  id: number; created_at: string; action: string; outcome: string; actor_id: string | null; actor_name: string | null;
  actor_role: Role | null; target_user_id: string | null; target_name: string | null; entity_type: string | null;
  entity_id: string | null; ip: string | null; user_agent: string | null; details: Record<string, unknown>;
};
export type Overview = {
  date_from: string; date_to: string; users_by_role: Record<string, number>; new_registrations: number;
  new_registrations_by_role: Record<string, number>; accounts: Record<string, number>; applications: Record<string, number>;
  oldest_waiting: { id: string; reference: string | null; company_name: string | null; waiting_since: string | null; overdue: boolean }[];
  licences: Record<string, number>; import_requests: Record<string, number>; assignments: Record<string, number>;
  exporter_links_pending: number; complaints: Record<string, number>; ai_jobs: { last_24h: Record<string, number>; failures_by_service_24h: Record<string, number> };
  payments: { real: Record<string, { count: number; amount: number }>; test: Record<string, { count: number; amount: number }>; failed_in_range: number }; recent_admin_activity: AuditEvent[];
};
export type HistoryEntry = { id: string; decision: string; note: string | null; requested_documents: string[]; requested_steps: number[]; reviewer: string | null; created_at: string };
export type UserRecord = { id: string; reference: string; title: string; status: string; role: string; created_at: string };
export type UserDetail = {
  user: AdminUser; application: Record<string, unknown> | null; documents: Record<string, unknown>[]; history: HistoryEntry[];
  active_sessions: number; import_requests: UserRecord[]; assignments: UserRecord[];
  active_agent_assignments: { id: string; reference: string; importer_company: string; status: string }[];
  reviews: Record<string, unknown>[]; complaints: Record<string, unknown>[]; recent_audit: AuditEvent[];
};
export type UserQuery = {
  status?: VerificationState; role?: Role; application_status?: ApplicationStatus | "NONE"; account_status?: AccountStatus;
  q?: string; registered_from?: string; registered_to?: string; sort?: string; page?: number; size?: number;
};
export type QueueTab = "SUBMITTED" | "CHANGES_REQUESTED" | "APPROVED" | "REJECTED" | "DRAFT";
export type QueueRow = {
  id: string; user_id: string; reference: string | null; company_name: string | null; account_type: Role; applicant_name: string;
  applicant_email: string; status: ApplicationStatus; submitted_at: string | null; resubmitted_at: string | null; created_at: string;
  document_count: number; payment_status: "PAID" | "TEST_PAID" | "FAILED" | "UNPAID"; last_reviewer: string | null; reviewed_at: string | null;
};
export type QueuePage = Page<QueueRow> & { counts: Record<string, number> };
export type AdminApplicationFull = Application & { user_id: string; reviewed_by: string | null; payments: ApplicationPayment[]; created_at: string; updated_at: string };
export type ApplicationDetail = {
  application: AdminApplicationFull;
  applicant: { id: string; name: string; email: string; phone: string | null; role: Role; verification_status: VerificationState; account_status: AccountStatus; created_at: string; last_login_at: string | null };
  history: HistoryEntry[]; reviewer: string | null; extraction: Record<string, unknown>;
};
export type TradeRow = {
  id: string; reference: string; importer_id: string; importer_company: string; exporter: string | null; exporter_status: string;
  agent_id: string | null; agent_company: string | null; title: string; hs_code: string | null; port: string; status: string;
  assignment_status: string | null; authorized_at: string | null; accepted_at: string | null; documents_verified: number;
  documents_with_issues: number; documents_missing: number; bill_of_entry: string; latest_stage: string | null;
  open_complaints: number; flags: string[]; created_at: string; updated_at: string;
};
export type TradeQuery = {
  q?: string; status?: string; assignment_status?: string; port?: string; from?: string; to?: string;
  has_open_complaint?: boolean; flagged?: boolean; agent_id?: string; importer_id?: string; page?: number; size?: number;
};
export type ComplaintRow = {
  id: string; category: string; status: string; is_dispute: boolean; description: string; reporter_id: string; reporter: string;
  against_user_id: string | null; against: string | null; import_request_id: string | null; assignment_id: string | null;
  review_id: string | null; assigned_to: string | null; resolution_note: string | null; created_at: string; updated_at: string;
};
export type ComplaintDetail = Omit<ComplaintRow, "reporter" | "against" | "assigned_to"> & {
  reporter: { id: string; name: string }; against: { id: string; name: string } | null; assigned_admin_id: string | null;
  events: { kind: string; note: string | null; from_status: string | null; to_status: string | null; by: string | null; at: string }[];
};
export type ReviewRow = {
  id: string; assignment_id: string; agent_id: string; agent: string; importer: string; rating: number; comment: string;
  hidden: boolean; hidden_reason: string | null; open_reports: number; created_at: string;
};
export type AiService = {
  service: string; label: string; configured: boolean; health_check: boolean | null; health_status_code: number | null;
  jobs_24h: Record<string, number>; failure_rate_24h: number | null; average_ms: number | null; p95_ms: number | null;
  last_error: { code: string | null; message: string | null; at: string | null } | null;
};
export type AiJobRow = {
  id: string; kind: string; status: string; service: string | null; requested_by: string | null; entity_type: string | null;
  entity_id: string | null; queued_at: string; started_at: string | null; finished_at: string | null; duration_ms: number | null;
  http_status: number | null; error_code: string | null; error_message: string | null; attempt: number;
};
export type ReportName = "platform" | "trade" | "revenue" | "reviews" | "complaints";
export type ReportTable = { key: string; title: string; columns: { key: string; label: string }[]; rows: Record<string, unknown>[]; note?: string | null };
export type Report = { report: string; date_from: string; date_to: string; tables: ReportTable[]; summary: Record<string, unknown>; unavailable: { title?: string; reason?: string; [key: string]: string | undefined }[] };
export type AuditQuery = { action?: string; actor_role?: string; entity_type?: string; entity_id?: string; target_user_id?: string; actor_id?: string; outcome?: "SUCCESS" | "FAILURE"; from?: string; to?: string; page?: number; size?: number };
export type Setting = { key: string; label: string; group: string; help: string; value: unknown; default: unknown; updated_at: string | null; updated_by: string | null };
export type SystemInfo = {
  environment: string; payment_provider: string; payment_provider_is_mock: boolean; storage_backend: string; email_sender: string;
  ai_services: Record<string, unknown>[]; roles: Record<string, unknown>[]; not_available: Record<string, string>[]; two_factor: string;
};
export type TradeDetail = {
  summary: TradeRow; request: Record<string, unknown> & { reference: string; title: string };
  documents: { id: string; document_type: string; current_version_id: string | null; versions: { id: string; version: number; filename: string; size: number; uploaded_at: string }[]; verification: { status: string; issues: unknown[] } | null }[];
  assignments: (Record<string, unknown> & { id: string; agent_company: string; status: string; status_updates: { id: string; stage: string; note: string; created_at: string; created_by: string | null }[]; drafts: { version: number; kind: string }[] })[];
  timelines: Record<string, { at: string; title: string; detail: string | null; actor: string | null }[]>;
  complaints: { id: string; category: string; status: string; is_dispute: boolean; description: string; created_at: string }[];
  notes: { id: number; note: string; by: string | null; at: string }[];
  flag_labels: Record<string, string>;
};

export const adminApi = {
  overview: (from?: string, to?: string) => apiFetch<Overview>(`/api/admin/overview${query({ from, to })}`),

  users: (params: UserQuery) => apiFetch<Page<AdminUser>>(`/api/admin/users${query(params)}`),
  user: (id: string) => apiFetch<UserDetail>(`/api/admin/users/${id}`),
  approve: (id: string) => apiFetch<AdminUser>(`/api/admin/users/${id}/approve`, { method: "POST" }),
  reject: (id: string, reason: string) => apiFetch<AdminUser>(`/api/admin/users/${id}/reject`, { method: "POST", body: { reason } }),
  suspend: (id: string, reason: string) => apiFetch<AdminUser>(`/api/admin/users/${id}/suspend`, { method: "POST", body: { reason } }),
  reactivate: (id: string, reason: string) => apiFetch<AdminUser>(`/api/admin/users/${id}/reactivate`, { method: "POST", body: { reason } }),
  deactivate: (id: string, reason: string) => apiFetch<AdminUser>(`/api/admin/users/${id}/deactivate`, { method: "POST", body: { reason } }),

  queue: (params: { tab: QueueTab; q?: string; account_type?: string; submitted_from?: string; submitted_to?: string; page?: number; size?: number }) =>
    apiFetch<QueuePage>(`/api/admin/applications${query(params)}`),
  application: (id: string) => apiFetch<ApplicationDetail>(`/api/admin/applications/${id}`),
  requestChanges: (id: string, body: { message: string; documents: DocumentKind[]; steps: number[] }) =>
    apiFetch<ApplicationDetail>(`/api/admin/applications/${id}/request-changes`, { method: "POST", body }),
  applicationDocument: (id: string, kind: DocumentKind) => apiFetchBlob(`/api/admin/applications/${id}/documents/${kind}`),

  trades: (params: TradeQuery) => apiFetch<Page<TradeRow>>(`/api/admin/trades${query(params)}`),
  trade: (id: string) => apiFetch<TradeDetail>(`/api/admin/trades/${id}`),
  tradeNote: (id: string, note: string) => apiFetch<void>(`/api/admin/trades/${id}/notes`, { method: "POST", body: { note } }),
  tradeDocument: (documentId: string, versionId: string, reason: string) =>
    apiFetchBlob(`/api/admin/documents/${documentId}/versions/${versionId}/file${query({ reason })}`),
  cancelAssignment: (id: string, reason: string) => apiFetch<unknown>(`/api/admin/assignments/${id}/cancel`, { method: "POST", body: { reason } }),

  complaints: (params: { status?: string; category?: string; is_dispute?: boolean; q?: string; page?: number; size?: number }) =>
    apiFetch<Page<ComplaintRow>>(`/api/admin/complaints${query(params)}`),
  complaint: (id: string) => apiFetch<ComplaintDetail>(`/api/admin/complaints/${id}`),
  assignComplaint: (id: string) => apiFetch<unknown>(`/api/admin/complaints/${id}/assign`, { method: "POST" }),
  complaintNote: (id: string, note: string) => apiFetch<unknown>(`/api/admin/complaints/${id}/notes`, { method: "POST", body: { note } }),
  complaintStatus: (id: string, status: string, note: string) => apiFetch<unknown>(`/api/admin/complaints/${id}/status`, { method: "POST", body: { status, note } }),

  reviews: (params: { q?: string; rating?: number; hidden?: boolean; reported?: boolean; page?: number; size?: number }) =>
    apiFetch<Page<ReviewRow>>(`/api/admin/reviews${query(params)}`),
  hideReview: (id: string, reason: string) => apiFetch<unknown>(`/api/admin/reviews/${id}/hide`, { method: "POST", body: { reason } }),
  restoreReview: (id: string) => apiFetch<unknown>(`/api/admin/reviews/${id}/restore`, { method: "POST" }),

  report: (name: ReportName, from?: string, to?: string) => apiFetch<Report>(`/api/admin/reports/${name}${query({ from, to })}`),
  exportReport: (name: ReportName, format: "csv" | "xlsx", from?: string, to?: string) =>
    apiFetchBlob(`/api/admin/reports/${name}/export${query({ format, from, to })}`),

  audit: (params: AuditQuery) => apiFetch<Page<AuditEvent>>(`/api/admin/audit${query(params)}`),
  auditActions: () => apiFetch<string[]>("/api/admin/audit/actions"),
  exportAudit: (params: AuditQuery) => apiFetchBlob(`/api/admin/audit/export${query({ ...params, page: undefined, size: undefined })}`),

  aiStatus: () => apiFetch<AiService[]>("/api/admin/ai/status"),
  aiJobs: (params: { kind?: string; status?: string; service?: string; from?: string; to?: string; page?: number; size?: number }) =>
    apiFetch<Page<AiJobRow>>(`/api/admin/ai/jobs${query(params)}`),

  settings: () => apiFetch<Setting[]>("/api/admin/settings"),
  updateSetting: (key: string, value: unknown, expectedUpdatedAt: string | null) =>
    apiFetch<Setting>(`/api/admin/settings/${encodeURIComponent(key)}`, { method: "PUT", body: { value, expected_updated_at: expectedUpdatedAt } }),
  system: () => apiFetch<SystemInfo>("/api/admin/system"),
};

export const DOCUMENT_LABELS: Record<DocumentKind, string> = {
  LICENCE: "Licence (IRC / ERC / C&F)",
  TRADE_LICENCE: "Trade Licence",
  ETIN: "e-TIN certificate",
  BIN: "BIN certificate",
};
export const APPLICATION_LABELS: Record<ApplicationStatus, string> = {
  DRAFT: "Draft", SUBMITTED: "Submitted", APPROVED: "Approved", REJECTED: "Rejected", CHANGES_REQUESTED: "Changes requested",
};
export const STEP_LABELS: Record<number, string> = { 2: "Personal details", 3: "Business details", 4: "Legal & licence", 5: "Documents" };
