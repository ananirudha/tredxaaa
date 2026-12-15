import { api } from "./api";
import type { Finding } from "./verification";

export type Money = { amount_minor: number; currency: string };
export type ReviewStatus = "PAYMENT_PENDING" | "SUBMITTED" | "IN_REVIEW" | "COMPLETED" | "CANCELLED";
export type ReviewScope = "DOCUMENTS" | "FULL_SET";
export type ReviewOutcome = "NO_ISSUES" | "ISSUES_FOUND";
export type ReviewDecision = "OK" | "PROBLEM" | "ACCEPTABLE";

export type ReviewOffer = {
  available: boolean;
  reason: string | null;
  partner_name: string | null;
  per_document: Money | null;
  full_set: Money | null;
  payment_instructions: string | null;
  turnaround_note: string | null;
  access_days: number | null;
};

export type ReviewDocument = {
  document_id: string;
  document_version_id: string;
  version_number: number;
  document_type: string;
  document_type_name: string;
  filename: string;
  is_current: boolean;
};

export type ReviewItem = {
  kind: "DOCUMENT" | "FINDING";
  document_id: string | null;
  check_code: string | null;
  label: string;
  decision: ReviewDecision;
  comment: string | null;
};

export type Review = {
  id: string;
  reference: string;
  shipment_id: string;
  shipment_reference: string;
  scope: ReviewScope;
  status: ReviewStatus;
  price: Money;
  reviewer_company_name: string | null;
  importer_note: string | null;
  payment_instructions: string | null;
  payment_reference: string | null;
  paid_at: string | null;
  started_at: string | null;
  completed_at: string | null;
  cancelled_at: string | null;
  cancel_reason: string | null;
  outcome: ReviewOutcome | null;
  summary: string | null;
  created_at: string;
  documents: ReviewDocument[];
  items: ReviewItem[];
};

export type ExtractedField = { key: string; label: string; value: string; page: number | null };

export type ReviewerTask = {
  id: string;
  reference: string;
  status: ReviewStatus;
  scope: ReviewScope;
  importer_company_name: string | null;
  shipment_reference: string;
  shipment_title: string;
  hs_code: string | null;
  port_of_loading: string | null;
  port_of_discharge: string | null;
  incoterms: string | null;
  importer_note: string | null;
  assigned_to_me: boolean;
  assigned_to_someone_else: boolean;
  access_expires_at: string | null;
  paid_at: string | null;
  completed_at: string | null;
  outcome: ReviewOutcome | null;
  summary: string | null;
  documents: (ReviewDocument & { fields: ExtractedField[] })[];
  findings: Finding[];
  items: ReviewItem[];
};

export type ReviewerTaskSummary = {
  id: string;
  reference: string;
  status: ReviewStatus;
  importer_company_name: string | null;
  shipment_reference: string;
  shipment_title: string;
  document_count: number;
  open_findings: number;
  assigned_to_me: boolean;
  access_expires_at: string | null;
  paid_at: string | null;
};

export type CompleteReview = {
  outcome: ReviewOutcome;
  summary: string;
  items: { kind: "DOCUMENT" | "FINDING"; document_id?: string; finding_id?: string; decision: ReviewDecision; comment?: string }[];
};

export const REVIEW_STATUS: Record<ReviewStatus, [label: string, tone: string]> = {
  PAYMENT_PENDING: ["Waiting for payment", "amber"],
  SUBMITTED: ["Sent to reviewer", "blue"],
  IN_REVIEW: ["In review", "purple"],
  COMPLETED: ["Completed", "green"],
  CANCELLED: ["Cancelled", "grey"],
};

export function formatMoney(money: Money | null | undefined): string {
  if (!money) return "";
  const major = money.amount_minor / 100;
  const text = major.toLocaleString("en-IN", { maximumFractionDigits: money.amount_minor % 100 ? 2 : 0, minimumFractionDigits: money.amount_minor % 100 ? 2 : 0 });
  return money.currency === "BDT" ? `৳${text}` : `${money.currency} ${text}`;
}

export function isOpen(review: Review) {
  return review.status === "PAYMENT_PENDING" || review.status === "SUBMITTED" || review.status === "IN_REVIEW";
}

export const reviewsApi = {
  offer: () => api<ReviewOffer>("/reviews/offer"),
  list: (shipmentId: string) => api<Review[]>(`/reviews?shipment_id=${shipmentId}`),
  create: (shipmentId: string, body: { scope: ReviewScope; document_ids: string[]; note: string; share_consent: boolean }) =>
    api<Review>(`/shipments/${shipmentId}/reviews`, { method: "POST", json: body }),
  cancel: (id: string) => api<Review>(`/reviews/${id}/cancel`, { method: "POST", json: {} }),
};

export const reviewerApi = {
  queue: () => api<ReviewerTaskSummary[]>("/review-queue"),
  task: (id: string) => api<ReviewerTask>(`/review-queue/${id}`),
  start: (id: string) => api<ReviewerTask>(`/review-queue/${id}/start`, { method: "POST" }),
  download: (id: string, versionId: string) => api<{ url: string; expires_in: number; filename: string }>(`/review-queue/${id}/documents/${versionId}/download`, { method: "POST" }),
  complete: (id: string, body: CompleteReview) => api<ReviewerTask>(`/review-queue/${id}/complete`, { method: "POST", json: body }),
};
