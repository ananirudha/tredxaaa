import { api } from "./api";

export type ClearanceStatus = "IN_PROGRESS" | "RELEASED" | "CANCELLED";
export type StepKey = "DOCUMENTS_REVIEWED" | "BILL_OF_ENTRY_SUBMITTED" | "ASSESSMENT_RECEIVED" | "DUTY_PAID" | "PHYSICAL_INSPECTION" | "RELEASE_ORDER_ISSUED";
export type StepStatus = "PENDING" | "COMPLETED" | "BLOCKED" | "NOT_APPLICABLE";

export type ClearanceStep = {
  key: StepKey;
  label: string;
  position: number;
  status: StepStatus;
  note: string | null;
  completed_on: string | null;
  updated_by_name: string | null;
  updated_at: string | null;
};

export type Clearance = {
  id: string;
  reference: string;
  status: ClearanceStatus;
  agent_name: string;
  agent_contact_name: string | null;
  agent_email: string | null;
  agent_phone: string | null;
  agent_license_number: string | null;
  customs_station: string | null;
  bill_of_entry_number: string | null;
  bill_of_entry_date: string | null;
  assessed_duty: string | null;
  duty_payment_reference: string | null;
  duty_paid_on: string | null;
  release_order_number: string | null;
  released_on: string | null;
  notes: string | null;
  cancel_reason: string | null;
  opened_at: string;
  closed_at: string | null;
  steps: ClearanceStep[];
  completed_steps: number;
  applicable_steps: number;
  next_step: StepKey | null;
  blocked: boolean;
  can_release: boolean;
  shipment: { id: string; reference: string; title: string; hs_code: string | null; port_of_discharge: string | null; status: string; estimated_arrival: string | null; actual_arrival: string | null };
  documents: { readiness_percent: number; needed: number; ready: number; missing: number; open_mismatches: number; documents_review: string } | null;
};

export type ClearanceCandidate = { id: string; reference: string; title: string; status: string; port_of_discharge: string | null; agent_name: string | null };

export const CLEARANCE_STATUS: Record<ClearanceStatus, { label: string; tone: string }> = {
  IN_PROGRESS: { label: "In progress", tone: "amber" },
  RELEASED: { label: "Released", tone: "green" },
  CANCELLED: { label: "Cancelled", tone: "gray" },
};

export const STATIONS = ["Chattogram Custom House", "Mongla Custom House", "Dhaka Custom House (Airport)", "ICD Kamalapur", "Benapole Custom House"];

export function formatTaka(amount: string | null): string {
  if (amount === null) return "Not recorded";
  const value = Number(amount);
  return `৳${value.toLocaleString("en-IN", { minimumFractionDigits: Number.isInteger(value) ? 0 : 2, maximumFractionDigits: 2 })}`;
}

export const clearanceApi = {
  list: () => api<Clearance[]>("/clearances"),
  get: (id: string) => api<Clearance>(`/clearances/${id}`),
  candidates: () => api<ClearanceCandidate[]>("/clearances/candidates"),
  create: (body: Record<string, unknown>) => api<Clearance>("/clearances", { method: "POST", json: body }),
  update: (id: string, body: Record<string, unknown>) => api<Clearance>(`/clearances/${id}`, { method: "PATCH", json: body }),
  step: (id: string, key: StepKey, body: Record<string, unknown>) => api<Clearance>(`/clearances/${id}/steps/${key}`, { method: "POST", json: body }),
  cancel: (id: string, reason: string) => api<Clearance>(`/clearances/${id}/cancel`, { method: "POST", json: { reason } }),
};
