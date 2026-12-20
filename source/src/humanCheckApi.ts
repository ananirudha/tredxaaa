// Human document checking API: the requester (Importer or Exporter), the assigned C&F agent
// and the administrator. Fees are computed and validated by the server; the client only shows
// them and repeats the total it displayed so a changed fee is refused instead of charged.

import { apiFetch, apiFetchBlob, apiUpload, newIdempotencyKey, type PaymentMethod } from "./api";

export type HumanCheckStatus =
  | "SUBMITTED" | "AWAITING_ASSIGNMENT" | "ASSIGNED" | "UNDER_REVIEW"
  | "SUBMITTED_TO_ADMIN" | "REVISION_REQUIRED" | "COMPLETED" | "CANCELLED";
export type ReturnDecision = "PENDING" | "ACCEPTED" | "REVISION_REQUESTED";
export type RoleLabel = "Importer" | "Exporter" | "C&F Agent" | "Administrator" | "Developer";

export const HUMAN_CHECK_LABELS: Record<HumanCheckStatus, string> = {
  SUBMITTED: "Submitted", AWAITING_ASSIGNMENT: "Awaiting Assignment", ASSIGNED: "Assigned", UNDER_REVIEW: "Under Review",
  SUBMITTED_TO_ADMIN: "Submitted to Administrator", REVISION_REQUIRED: "Revision Required", COMPLETED: "Completed", CANCELLED: "Cancelled",
};
export const HUMAN_CHECK_TONES: Record<HumanCheckStatus, string> = {
  SUBMITTED: "blue", AWAITING_ASSIGNMENT: "amber", ASSIGNED: "blue", UNDER_REVIEW: "blue",
  SUBMITTED_TO_ADMIN: "purple", REVISION_REQUIRED: "amber", COMPLETED: "green", CANCELLED: "slate",
};
export const DECISION_TONES: Record<ReturnDecision, string> = { PENDING: "purple", ACCEPTED: "green", REVISION_REQUESTED: "amber" };

export type HumanCheckConfig = {
  fee_per_file: number; currency: string; max_files: number; max_file_bytes: number;
  payment_test_mode: boolean; payment_provider: string;
};
export type QuoteLine = { document_id: string; document_label: string; filename: string; import_request_reference: string | null; fee: number };
export type Quote = { lines: QuoteLine[]; file_count: number; fee_per_file: number; total: number; currency: string; payment_test_mode: boolean };
export type HumanCheckEvent = { status: HumanCheckStatus; status_label: string; note: string; actor_role: RoleLabel | null; created_at: string };
export type CorrectedFile = { return_id: string; filename: string; size: number; content_type: string; accepted_at: string | null };
export type HumanCheckRequest = {
  id: string; reference: string; submission_reference: string; document_id: string; document_version_id: string;
  document_label: string; filename: string; import_request_id: string | null; import_request_reference: string | null;
  fee: number; currency: string; payment_status: string; payment_is_test: boolean;
  status: HumanCheckStatus; status_label: string; submitted_at: string; completed_at: string | null;
  corrected_file: CorrectedFile | null; events: HumanCheckEvent[];
};
export type Submission = {
  id: string; reference: string; file_count: number; fee_per_file: number; total: number; currency: string;
  payment_status: string; payment_is_test: boolean; requests: HumanCheckRequest[];
};

export type ReturnRecord = {
  id: string; version: number; filename: string; size: number; content_type: string; notes: string; submitted_at: string;
  decision: ReturnDecision; decision_label: string; decision_note: string | null; decided_at: string | null;
};
export type AgentAssignment = {
  id: string; reference: string; request_id: string; request_reference: string; document_label: string; filename: string;
  original_size: number; requester_name: string; requester_company: string; requester_role: RoleLabel;
  import_request_reference: string | null; assigned_at: string; deadline: string | null; overdue: boolean; instructions: string;
  assignment_status: "ACTIVE" | "COMPLETED" | "CANCELLED"; status: HumanCheckStatus; status_label: string;
  can_start: boolean; can_submit: boolean; returns: ReturnRecord[];
};

export type AdminRow = {
  id: string; reference: string; document_label: string; filename: string; requester_id: string; requester_name: string;
  requester_company: string; requester_role: RoleLabel; import_request_id: string | null; import_request_reference: string | null;
  submitted_at: string; fee: number; currency: string; payment_status: string; payment_is_test: boolean;
  status: HumanCheckStatus; status_label: string; assigned_agent: string | null; assignment_reference: string | null;
  deadline: string | null; has_pending_return: boolean;
};
export type AdminPage = { items: AdminRow[]; total: number; page: number; size: number; counts: Record<string, number> };
export type AdminAssignment = {
  id: string; reference: string; agent_id: string; agent_name: string; agent_company: string; status: "ACTIVE" | "COMPLETED" | "CANCELLED";
  deadline: string | null; instructions: string; assigned_by: string | null; assigned_at: string; started_at: string | null;
  cancelled_at: string | null; cancel_reason: string | null;
};
export type AdminDetail = AdminRow & {
  original_size: number; original_content_type: string;
  requester: { id: string; name: string; email: string; phone: string | null; company: string; role: RoleLabel };
  order: { id: string; reference: string; title: string; importer_company: string; port_of_entry: string; origin_country: string; status: string } | null;
  payment: { submission_reference: string; status: string; is_test: boolean; provider: string | null; provider_ref: string | null; method: string | null; amount: number; currency: string; paid_at: string | null; file_count: number };
  assignments: AdminAssignment[]; returns: ReturnRecord[]; events: HumanCheckEvent[];
  can_assign: boolean; can_unassign: boolean; can_decide: boolean;
};
export type EligibleAgent = { id: string; name: string; company: string; customs_station: string | null; active_checks: number };
export type AdminQuery = { status?: string; role?: string; q?: string; page?: number; size?: number };

function query(params: Record<string, string | number | undefined>): string {
  const search = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => { if (value !== undefined && value !== "") search.set(key, String(value)); });
  const text = search.toString();
  return text ? `?${text}` : "";
}

export const humanCheckApi = {
  config: () => apiFetch<HumanCheckConfig>("/api/human-checks/config"),
  quote: (documentIds: string[]) => apiFetch<Quote>("/api/human-checks/quote", { method: "POST", body: { document_ids: documentIds } }),
  submit: (body: { document_ids: string[]; method: PaymentMethod; expected_total: number }, idempotencyKey = newIdempotencyKey()) =>
    apiFetch<Submission>("/api/human-checks", { method: "POST", body, headers: { "Idempotency-Key": idempotencyKey } }),
  mine: (importRequestId?: string) => apiFetch<HumanCheckRequest[]>(`/api/human-checks${query({ import_request_id: importRequestId })}`),
  original: (id: string) => apiFetchBlob(`/api/human-checks/${id}/original`),
  corrected: (id: string) => apiFetchBlob(`/api/human-checks/${id}/corrected`),

  assignments: () => apiFetch<AgentAssignment[]>("/api/human-check-assignments"),
  assignment: (id: string) => apiFetch<AgentAssignment>(`/api/human-check-assignments/${id}`),
  start: (id: string) => apiFetch<AgentAssignment>(`/api/human-check-assignments/${id}/start`, { method: "POST" }),
  assignmentOriginal: (id: string) => apiFetchBlob(`/api/human-check-assignments/${id}/original`),
  assignmentReturnFile: (id: string, returnId: string) => apiFetchBlob(`/api/human-check-assignments/${id}/returns/${returnId}/file`),
  submitCorrection: (id: string, file: File, notes: string, onProgress: (fraction: number) => void) => {
    const form = new FormData();
    form.append("file", file);
    form.append("notes", notes);
    return apiUpload<AgentAssignment>(`/api/human-check-assignments/${id}/returns`, form, onProgress);
  },

  adminList: (params: AdminQuery) => apiFetch<AdminPage>(`/api/admin/human-checks${query(params)}`),
  adminDetail: (id: string) => apiFetch<AdminDetail>(`/api/admin/human-checks/${id}`),
  adminOriginal: (id: string) => apiFetchBlob(`/api/admin/human-checks/${id}/original`),
  adminReturnFile: (id: string, returnId: string) => apiFetchBlob(`/api/admin/human-checks/${id}/returns/${returnId}/file`),
  eligibleAgents: (id: string) => apiFetch<EligibleAgent[]>(`/api/admin/human-checks/${id}/eligible-agents`),
  assign: (id: string, body: { agent_id: string; deadline?: string | null; instructions?: string }) =>
    apiFetch<AdminDetail>(`/api/admin/human-checks/${id}/assign`, { method: "POST", body }),
  unassign: (id: string, reason: string) => apiFetch<AdminDetail>(`/api/admin/human-checks/${id}/unassign`, { method: "POST", body: { reason } }),
  accept: (id: string, returnId: string, note: string) =>
    apiFetch<AdminDetail>(`/api/admin/human-checks/${id}/returns/${returnId}/accept`, { method: "POST", body: { note } }),
  requestRevision: (id: string, returnId: string, reason: string) =>
    apiFetch<AdminDetail>(`/api/admin/human-checks/${id}/returns/${returnId}/request-revision`, { method: "POST", body: { reason } }),
};
