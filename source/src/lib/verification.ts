import { api } from "./api";

export type Severity = "PASS" | "NEEDS_REVIEW" | "MISMATCH";

export type Evidence = {
  source: "document" | "shipment";
  label: string;
  value: string;
  page: number | null;
  quote: string | null;
  document_id: string | null;
  version_id: string | null;
  field_key: string | null;
};

export type Finding = {
  id: string;
  check_code: string;
  field_label: string;
  severity: Severity;
  title: string;
  message: string;
  evidence: Evidence[];
  document_ids: string[];
  acknowledged: boolean;
  accepted_note?: string | null;
  accepted_in_review?: string | null;
};

export type Verification = {
  run: { id: string; created_at: string; trigger: string; rules_version: string; summary: Record<string, number> } | null;
  findings: Finding[];
};

export const isProblem = (finding: Finding) => finding.severity !== "PASS" && !finding.acknowledged;

export const verificationApi = {
  get: (shipmentId: string) => api<Verification>(`/shipments/${shipmentId}/verification`),
  run: (shipmentId: string) => api<Verification>(`/shipments/${shipmentId}/verification`, { method: "POST" }),
  acknowledge: (findingId: string, note: string) => api<Verification>(`/verification-findings/${findingId}/acknowledge`, { method: "POST", json: { note } }),
};
