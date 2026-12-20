// C&F agent workspace API: overview, clearance cases (the agent's assignments), clients and
// Document Review. Case actions (accept, Bill of Entry, clearance stages) stay in tradeApi.

import { apiFetch } from "../api";
import type { Job, Verification } from "../tradeApi";

function query(params: Record<string, string | number | undefined | null>): string {
  const search = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => { if (value !== undefined && value !== null && value !== "") search.set(key, String(value)); });
  const text = search.toString();
  return text ? `?${text}` : "";
}

export type CaseStatus = "AWAITING_ACCEPTANCE" | "AWAITING_DOCUMENTS" | "DOCUMENT_REVIEW" | "BOE_PREPARATION" | "CNF_REVIEW"
  | "SUBMITTED_TO_CUSTOMS" | "CUSTOMS_ASSESSMENT" | "DUTY_PAYMENT" | "INSPECTION" | "CARGO_RELEASED" | "COMPLETED" | "CLOSED";
export const CASE_STATUS_OPTIONS: { value: string; label: string }[] = [
  { value: "", label: "All statuses" }, { value: "ACTIVE", label: "Active cases" }, { value: "AWAITING_ACCEPTANCE", label: "Awaiting your acceptance" },
  { value: "AWAITING_DOCUMENTS", label: "Awaiting documents" }, { value: "DOCUMENT_REVIEW", label: "Document review" },
  { value: "BOE_PREPARATION", label: "BoE preparation" }, { value: "CNF_REVIEW", label: "C&F review complete" },
  { value: "IN_CUSTOMS", label: "At Customs (submitted → inspection)" }, { value: "RELEASED", label: "Released / completed" },
  { value: "PENDING_REVIEW", label: "Documents to review" }, { value: "DRAFT_REVIEW", label: "BoE drafts to review" }, { value: "CLOSED", label: "Declined / cancelled" },
];
export const CASE_TONES: Record<string, string> = {
  AWAITING_ACCEPTANCE: "amber", AWAITING_DOCUMENTS: "slate", DOCUMENT_REVIEW: "blue", BOE_PREPARATION: "blue", CNF_REVIEW: "purple",
  SUBMITTED_TO_CUSTOMS: "blue", CUSTOMS_ASSESSMENT: "blue", DUTY_PAYMENT: "amber", INSPECTION: "amber", CARGO_RELEASED: "green", COMPLETED: "green", CLOSED: "slate",
};

export type CaseOut = {
  assignment_id: string; assignment_status: string; case_status: CaseStatus; case_status_label: string;
  order: { id: string; reference: string; title: string; hs_code: string | null; quantity: string | null; unit: string | null; origin_country: string; port_of_entry: string; status: string };
  importer: { id: string; company: string; country: string | null }; exporter_company: string | null;
  shipment: { carrier: string | null; bill_of_lading_number: string | null; vessel_name: string | null; voyage_number: string | null; port_of_loading: string | null;
    port_of_discharge: string | null; etd: string | null; atd: string | null; eta: string | null; ata: string | null; released: boolean; delivered: boolean } | null;
  document_count: number; shared_with_me_count: number; pending_reviews: number; corrections_open: number;
  draft: { version: number; kind: string; finalized: boolean; missing_count: number; created_at: string } | null;
  last_stage: string | null; conversation_id: string | null; authorized_at: string; accepted_at: string | null; completed_at: string | null; closed_reason: string | null;
};
export type CasePage = { items: CaseOut[]; total: number; page: number; size: number; counts: Record<string, number> };
export type CnfOverview = {
  stats: { clients: number; active_cases: number; awaiting_acceptance: number; pending_document_reviews: number; drafts_awaiting_review: number;
    awaiting_customs_clearance: number; cleared_released: number };
  tasks: { priority: "high" | "medium" | "low"; title: string; detail: string; page: string; focus_id: string | null }[];
  recent_activity: { at: string; kind: string; title: string; detail: string; reference: string | null; page: string; focus_id: string | null }[];
};
export type Client = {
  id: string; company: string; country: string | null; city: string | null; verified: boolean; verification_label: string;
  contact: { name: string; email: string; phone: string | null }; total_assignments: number; active_cases: number; completed_cases: number;
  pending_requests: number; first_assigned_at: string; last_assigned_at: string;
};
export type ClientDetail = Client & { cases: CaseOut[] };
export type ReviewStatus = "REVIEWED" | "CORRECTION_REQUIRED" | "PENDING_INFORMATION";
export type Review = { id: string; version_id: string; version: number; status: ReviewStatus; status_label: string; comment: string; reviewer: string | null; created_at: string };
export type ReviewVersion = { id: string; version: number; filename: string; size: number; content_type: string; uploaded_at: string; share_id: string | null; reviews: Review[] };
export type ReviewDocument = {
  document_id: string; origin: "IMPORTER" | "EXPORTER"; document_type: string; category_label: string; uploaded_by: string;
  current_version: ReviewVersion; versions: ReviewVersion[]; verification: Verification | null; share_id: string | null;
  latest_review: Review | null; needs_review: boolean;
};
export type ReviewWorkspace = { case: CaseOut; documents: ReviewDocument[]; can_review: boolean };
export const REVIEW_LABELS: Record<ReviewStatus, string> = { REVIEWED: "Reviewed", CORRECTION_REQUIRED: "Correction required", PENDING_INFORMATION: "Pending information" };
export const REVIEW_TONES: Record<ReviewStatus, string> = { REVIEWED: "green", CORRECTION_REQUIRED: "red", PENDING_INFORMATION: "amber" };

export const cnfApi = {
  /** AI Check of one importer document in an accepted case (same engine as the importer's). */
  aiCheck: (documentId: string) => apiFetch<Job>(`/api/cnf/documents/${documentId}/ai-check`, { method: "POST" }),
  overview: () => apiFetch<CnfOverview>("/api/cnf/overview"),
  cases: (params: { q?: string; status?: string; importer_id?: string; date_from?: string; date_to?: string; page?: number; size?: number }) =>
    apiFetch<CasePage>(`/api/cnf/cases${query(params)}`),
  case: (assignmentId: string) => apiFetch<CaseOut>(`/api/cnf/cases/${assignmentId}`),
  documents: (assignmentId: string) => apiFetch<ReviewWorkspace>(`/api/cnf/cases/${assignmentId}/documents`),
  review: (assignmentId: string, body: { version_id: string; status: ReviewStatus; comment: string }) =>
    apiFetch<Review>(`/api/cnf/cases/${assignmentId}/reviews`, { method: "POST", body }),
  clients: (q?: string) => apiFetch<Client[]>(`/api/cnf/clients${query({ q })}`),
  client: (importerId: string) => apiFetch<ClientDetail>(`/api/cnf/clients/${importerId}`),
};
