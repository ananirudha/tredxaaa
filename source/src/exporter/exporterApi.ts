// Exporter workspace API: overview and activity, products, importer directory and buyer
// matches, trade requests (both sides), the exporter Document Center with AI Check, two-way
// document sharing, and business-document renewals / re-verification.

import { apiFetch, apiFetchBlob, apiFetchObjectUrl, apiUpload, newIdempotencyKey, type ApplicationPayment, type PaymentMethod } from "../api";
import type { Verification, Version } from "../tradeApi";

function query(params: Record<string, string | number | boolean | undefined | null>): string {
  const search = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => { if (value !== undefined && value !== null && value !== "") search.set(key, String(value)); });
  const text = search.toString();
  return text ? `?${text}` : "";
}

// ---- overview / activity -------------------------------------------------------------------

export type Activity = {
  id: string; kind: string; tone: string; title: string; description: string; reference: string | null;
  status: string | null; link: { page?: string; id?: string; action?: string } | null; created_at: string;
};
export type BusinessCard = {
  id: string; company: string; country: string | null; city: string | null; business_type: string | null;
  website: string | null; verified: boolean; verification_label: string; member_since: string | null;
};
export type Importer = { business: BusinessCard; interests: string[]; hs_headings: string[]; open_trade_request: string | null };
export type ImporterPage = { items: Importer[]; total: number; page: number; size: number };
export type BuyerMatch = { importer: Importer; score: number; reasons: string[]; matched_products: { id: string; name: string }[] };
export type OverviewStats = {
  confirmed_orders: number; orders_in_transit: number; completed_orders: number;
  pending_trade_requests: number; buyer_matches: number; total_products: number;
};
export type AttentionItem = { priority: "high" | "medium" | "low"; title: string; detail: string; page: string; focus_id: string | null };
export type ExporterOverview = { stats: OverviewStats; matches: BuyerMatch[]; attention: AttentionItem[] };

// ---- products --------------------------------------------------------------------------------

export type Specification = { name: string; value: string };
export type ProductStatus = "ACTIVE" | "INACTIVE" | "ARCHIVED";
export type Product = {
  id: string; reference: string; name: string; category: string; category_label: string; description: string;
  specifications: Specification[]; hs_code: string | null; unit: string; available_quantity: string | null;
  unit_price: string | null; currency: string; min_order_quantity: string | null; origin_country: string;
  has_image: boolean; status: ProductStatus; status_label: string; trade_request_count: number; created_at: string; updated_at: string;
};
export type ProductInput = {
  name: string; category: string; description: string; specifications: Specification[]; hs_code: string | null; unit: string;
  available_quantity: string | null; unit_price: string | null; currency: string; min_order_quantity: string | null; origin_country: string;
};
export type PublicProduct = Omit<Product, "status" | "status_label" | "trade_request_count" | "created_at" | "updated_at"> & { exporter: BusinessCard };
export type ProductPage = { items: PublicProduct[]; total: number; page: number; size: number };
export type Category = { code: string; label: string };
export const CURRENCIES = ["USD", "EUR", "GBP", "BDT", "CNY", "INR", "JPY", "AED", "SGD", "MYR", "AUD", "CAD"] as const;
export const MAX_PRODUCT_IMAGE_BYTES = 5 * 1024 * 1024;

// ---- trade requests ------------------------------------------------------------------------

export type TradeRequestStatus = "PENDING" | "ACCEPTED" | "REJECTED" | "CANCELLED";
export type TradeRequestItem = {
  product_id: string; product_name: string; category_label: string; hs_code: string | null; unit: string;
  quantity: string; unit_price: string; line_total: string;
};
export type TradeParty = { id: string; company: string; country: string | null };
export type TradeRequest = {
  id: string; reference: string; status: TradeRequestStatus; status_label: string; exporter: TradeParty; importer: TradeParty;
  currency: string; message: string; items: TradeRequestItem[]; total_value: string; created_at: string; decided_at: string | null;
  rejection_reason: string | null; cancelled_at: string | null; order: { id: string; reference: string; status: string } | null;
  conversation_id: string | null; can_cancel: boolean; can_decide: boolean;
};
export type TradeRequestInput = {
  importer_id: string; currency: string; message: string;
  items: { product_id: string; quantity: string; unit_price: string }[];
};

// ---- Document Center -------------------------------------------------------------------------

export type CategoryCode = "TRANSACTION" | "SHIPMENT";
export type Order = {
  id: string; reference: string; title: string; status: string; importer: TradeParty; trade_request_reference: string | null;
  created_at: string; transaction_count: number; shipment_count: number; received_count: number;
};
export type DocumentType = { code: string; label: string; issued_by_buyer_side: boolean };
export type DocumentCategory = { code: CategoryCode; label: string; types: DocumentType[] };
export type ShareSummary = { share_id: string; recipient_company: string; status: string; status_label: string; version: number; shared_at: string };
export type ExporterDocument = {
  id: string; origin: "OWN" | "RECEIVED"; import_request_id: string; category: CategoryCode; category_label: string;
  document_type: string; document_type_code: string; issuer: string | null; issuer_label: string | null;
  issue_date: string | null; expiry_date: string | null; source_label: string; sender_company: string | null; share_id: string | null;
  versions: Version[]; current_version: Version | null; status: string; status_label: string; verification: Verification | null;
  shared_with: ShareSummary[]; created_at: string; updated_at: string;
};
export type ExporterDocumentList = {
  order: Order; categories: DocumentCategory[]; documents: ExporterDocument[]; eligible_count: number;
  ai_check_available: boolean; verification_available: boolean; running_run_id: string | null; max_file_bytes: number;
};
export type AiCheckItem = {
  version_id: string; document_id: string; label: string; category: CategoryCode; source_label: string; filename: string;
  version: number; status: string; status_label: string; identified_document_type: string | null;
  issues: { field?: string; explanation?: string; extracted_value?: string | null; expected_value?: string | null }[];
  extracted_fields: Record<string, { label?: string; value?: string } | string>; notes: string[];
};
export type AiCheckRun = {
  id: string; import_request_id: string; status: "PROCESSING" | "COMPLETED" | "FAILED"; status_label: string; engine: string | null;
  categories: CategoryCode[]; items: AiCheckItem[]; possibly_missing: string[];
  summary: { verified: number; discrepancies: number; needs_review: number; failed: number };
  error_message: string | null; created_at: string; finished_at: string | null; disclaimer: string;
};
export type DocumentIssuer = "SELF" | "COUNTERPARTY" | "BANK" | "AUTHORITY" | "OTHER";
export const ISSUER_LABELS: Record<DocumentIssuer, string> = {
  SELF: "Issued by us", COUNTERPARTY: "Issued by the importer", BANK: "Issued by a bank", AUTHORITY: "Issued by an authority", OTHER: "Other issuer",
};

// ---- sharing ---------------------------------------------------------------------------------

export type ShareParty = { id: string; company: string; name: string; role: string };
export type Share = {
  id: string; direction: "SENT" | "RECEIVED"; status: string; status_label: string;
  /** DOCUMENT = a Document Center version; CLEARANCE = a C&F agent's clearance record. */
  source: "DOCUMENT" | "CLEARANCE"; document_id: string | null; version_id: string | null; clearance_document_id: string | null;
  document_type: string; category: string; category_label: string; filename: string; size: number; content_type: string; version: number;
  sender: ShareParty; recipient: ShareParty; order: { id: string; reference: string; title: string }; trade_request_reference: string | null;
  note: string; shared_at: string; expires_at: string | null; revoked_at: string | null; last_downloaded_at: string | null;
  download_count: number; can_download: boolean; can_revoke: boolean;
};
/** Every other party of the order the user may share with: importer, confirmed exporter, accepted C&F agent. */
export type ShareTarget = { order: { id: string; reference: string; title: string }; counterpart: ShareParty; parties: ShareParty[] };
export type ShareableDocument = {
  source: "DOCUMENT" | "CLEARANCE"; document_id: string; version_id: string; label: string; category_label: string; filename: string;
  version: number; size: number; already_shared: boolean; shared_with: string[];
};

// ---- renewals --------------------------------------------------------------------------------

export type BusinessDocument = {
  kind: string; label: string; document_number: string | null; issue_date: string | null; expiry_date: string | null;
  days_remaining: number | null; status: string; status_label: string; renewable: boolean; open_submission_id: string | null;
};
export type Submission = {
  id: string; purpose: "RENEWAL" | "REVERIFICATION"; purpose_label: string; document_kind: string; label: string; status: string; status_label: string;
  reason: string | null; document_number: string | null; issue_date: string | null; expiry_date: string | null; previous_expiry_date: string | null;
  file: { filename: string; size: number; content_type: string; uploaded_at: string } | null; fee: number; currency: string; paid: boolean;
  payments: ApplicationPayment[]; submitted_at: string | null; reviewed_at: string | null; review_note: string | null; created_at: string;
  can_edit: boolean; can_pay: boolean; can_submit: boolean;
};
export type RenewalOverview = {
  business_verified: boolean; company: string | null; documents: BusinessDocument[]; submissions: Submission[];
  fee: number; currency: string; reminder_days: number[];
};
export type RenewalInput = { document_kind: "LICENCE" | "TRADE_LICENCE"; document_number: string; issue_date: string; expiry_date: string };
export type AdminSubmission = Submission & { user_id: string; company: string; account_type: string };
export type AdminSubmissionPage = { items: AdminSubmission[]; total: number; page: number; size: number };

export const exporterApi = {
  overview: () => apiFetch<ExporterOverview>("/api/exporter/overview"),
  activities: (limit = 20) => apiFetch<Activity[]>(`/api/activities${query({ limit })}`),
  categories: () => apiFetch<Category[]>("/api/product-categories"),

  products: (params: { status?: string; q?: string } = {}) => apiFetch<Product[]>(`/api/exporter/products${query(params)}`),
  createProduct: (body: ProductInput) => apiFetch<Product>("/api/exporter/products", { method: "POST", body }),
  updateProduct: (id: string, body: ProductInput) => apiFetch<Product>(`/api/exporter/products/${id}`, { method: "PUT", body }),
  setProductStatus: (id: string, status: "ACTIVE" | "INACTIVE") => apiFetch<Product>(`/api/exporter/products/${id}/status`, { method: "PATCH", body: { status } }),
  deleteProduct: (id: string) => apiFetch<{ deleted: boolean; archived: boolean }>(`/api/exporter/products/${id}`, { method: "DELETE" }),
  uploadProductImage: (id: string, file: File, onProgress: (fraction: number) => void = () => undefined) => {
    const body = new FormData();
    body.append("file", file);
    return apiUpload<Product>(`/api/exporter/products/${id}/image`, body, onProgress);
  },
  productImageUrl: (id: string) => apiFetchObjectUrl(`/api/products/${id}/image`),
  browseProducts: (params: { q?: string; category?: string; country?: string; page?: number; size?: number }) =>
    apiFetch<ProductPage>(`/api/products${query(params)}`),

  importers: (params: { q?: string; country?: string; category?: string; product?: string; business_type?: string; page?: number; size?: number }) =>
    apiFetch<ImporterPage>(`/api/exporter/importers${query(params)}`),
  importer: (id: string) => apiFetch<Importer>(`/api/exporter/importers/${id}`),
  buyerMatches: () => apiFetch<BuyerMatch[]>("/api/exporter/buyer-matches"),

  sendTradeRequest: (body: TradeRequestInput) => apiFetch<TradeRequest>("/api/exporter/trade-requests", { method: "POST", body }),
  sentTradeRequests: (status?: string) => apiFetch<TradeRequest[]>(`/api/exporter/trade-requests${query({ status })}`),
  cancelTradeRequest: (id: string) => apiFetch<TradeRequest>(`/api/exporter/trade-requests/${id}/cancel`, { method: "PATCH" }),
  receivedTradeRequests: (status?: string) => apiFetch<TradeRequest[]>(`/api/importer/trade-requests${query({ status })}`),
  acceptTradeRequest: (id: string, portOfEntry: string) =>
    apiFetch<TradeRequest>(`/api/importer/trade-requests/${id}/accept`, { method: "POST", body: { port_of_entry: portOfEntry } }),
  rejectTradeRequest: (id: string, reason: string) =>
    apiFetch<TradeRequest>(`/api/importer/trade-requests/${id}/reject`, { method: "POST", body: { reason } }),

  orders: () => apiFetch<Order[]>("/api/exporter/orders"),
  documents: (importRequestId: string, category?: CategoryCode) =>
    apiFetch<ExporterDocumentList>(`/api/exporter/documents${query({ import_request_id: importRequestId, category })}`),
  upload: (fields: { importRequestId: string; documentType: string; issuer?: string; issueDate?: string; expiryDate?: string; replaceId?: string },
    file: File, onProgress: (fraction: number) => void) => {
    const body = new FormData();
    body.append("file", file);
    body.append("import_request_id", fields.importRequestId);
    body.append("document_type", fields.documentType);
    if (fields.issuer) body.append("issuer", fields.issuer);
    if (fields.issueDate) body.append("issue_date", fields.issueDate);
    if (fields.expiryDate) body.append("expiry_date", fields.expiryDate);
    if (fields.replaceId) body.append("replace_document_id", fields.replaceId);
    return apiUpload<ExporterDocument>("/api/exporter/documents/upload", body, onProgress);
  },
  patchDocument: (id: string, body: { issuer?: string | null; issue_date?: string | null; expiry_date?: string | null }) =>
    apiFetch<ExporterDocument>(`/api/exporter/documents/${id}`, { method: "PATCH", body }),
  removeDocument: (id: string) => apiFetch<void>(`/api/exporter/documents/${id}`, { method: "DELETE" }),
  downloadDocument: (id: string, versionId?: string) => apiFetchBlob(`/api/exporter/documents/${id}/download${query({ version_id: versionId })}`),
  startAiCheck: (importRequestId: string, categories: CategoryCode[]) =>
    apiFetch<AiCheckRun>("/api/exporter/documents/ai-check", { method: "POST", body: { import_request_id: importRequestId, categories } }),
  aiCheckRuns: (importRequestId: string) => apiFetch<AiCheckRun[]>(`/api/exporter/documents/ai-check${query({ import_request_id: importRequestId })}`),
  aiCheckRun: (runId: string) => apiFetch<AiCheckRun>(`/api/exporter/documents/ai-check/${runId}`),
};

export const sharingApi = {
  targets: () => apiFetch<ShareTarget[]>("/api/documents/share-targets"),
  shareable: (importRequestId: string) => apiFetch<ShareableDocument[]>(`/api/documents/shareable${query({ import_request_id: importRequestId })}`),
  list: (direction?: "sent" | "received", importRequestId?: string) =>
    apiFetch<Share[]>(`/api/documents/shared${query({ direction, import_request_id: importRequestId })}`),
  share: (documentId: string, body: { recipient_id: string; version_id?: string; note?: string; expires_in_days?: number }) =>
    apiFetch<Share>(`/api/documents/${documentId}/share`, { method: "POST", body }),
  /** C&F agents: share a clearance record with the importer or the connected exporter. */
  shareClearance: (clearanceDocumentId: string, body: { recipient_id: string; note?: string; expires_in_days?: number }) =>
    apiFetch<Share>(`/api/clearance-documents/${clearanceDocumentId}/share`, { method: "POST", body }),
  download: (shareId: string) => apiFetchBlob(`/api/documents/shared/${shareId}/download`),
  revoke: (shareId: string) => apiFetch<Share>(`/api/documents/shared/${shareId}/revoke`, { method: "PATCH" }),
};

export const renewalsApi = {
  overview: () => apiFetch<RenewalOverview>("/api/renewals"),
  start: (body: RenewalInput) => apiFetch<Submission>("/api/renewals", { method: "POST", body }),
  get: (id: string) => apiFetch<Submission>(`/api/renewals/${id}`),
  patch: (id: string, body: { document_number?: string; issue_date?: string | null; expiry_date?: string | null }) =>
    apiFetch<Submission>(`/api/renewals/${id}`, { method: "PATCH", body }),
  upload: (id: string, file: File, onProgress: (fraction: number) => void = () => undefined) => {
    const body = new FormData();
    body.append("file", file);
    return apiUpload<Submission>(`/api/renewals/${id}/documents`, body, onProgress);
  },
  file: (id: string) => apiFetchBlob(`/api/renewals/${id}/documents`),
  /** Pass the same idempotencyKey to retry one payment attempt safely. */
  pay: (id: string, method: PaymentMethod, simulateFailure = false, idempotencyKey: string = newIdempotencyKey()) =>
    apiFetch<ApplicationPayment>(`/api/renewals/${id}/payments`, {
      method: "POST", body: { method, simulate_failure: simulateFailure }, headers: { "Idempotency-Key": idempotencyKey },
    }),
  submit: (id: string) => apiFetch<Submission>(`/api/renewals/${id}/submit`, { method: "POST" }),
};

export const adminRenewalsApi = {
  list: (params: { status?: string; purpose?: string; page?: number; size?: number }) => apiFetch<AdminSubmissionPage>(`/api/admin/renewals${query(params)}`),
  get: (id: string) => apiFetch<AdminSubmission>(`/api/admin/renewals/${id}`),
  file: (id: string) => apiFetchBlob(`/api/admin/renewals/${id}/file`),
  startReview: (id: string) => apiFetch<AdminSubmission>(`/api/admin/renewals/${id}/start-review`, { method: "POST" }),
  approve: (id: string, note: string) => apiFetch<AdminSubmission>(`/api/admin/renewals/${id}/approve`, { method: "POST", body: { note } }),
  reject: (id: string, note: string) => apiFetch<AdminSubmission>(`/api/admin/renewals/${id}/reject`, { method: "POST", body: { note } }),
  requestReverification: (userId: string, documentKind: string, reason: string) =>
    apiFetch<AdminSubmission>(`/api/admin/users/${userId}/reverification`, { method: "POST", body: { document_kind: documentKind, reason } }),
};

/** "1234.50" → "1,234.50" for display; amounts stay strings end to end. */
export function formatAmount(value: string | null | undefined, currency?: string): string {
  if (value === null || value === undefined || value === "") return "—";
  const number = Number(value);
  const text = Number.isFinite(number) ? number.toLocaleString(undefined, { maximumFractionDigits: 3 }) : value;
  return currency ? `${currency} ${text}` : text;
}
