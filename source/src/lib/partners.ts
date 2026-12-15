import { api } from "./api";

export type PartnerKind = "EXPORTER" | "CNF_AGENT";

export type PartnerUsage = {
  orders: number;
  active_orders: number;
  clearances: number;
  open_clearances: number;
  last_used_at: string | null;
};

export type Partner = {
  id: string;
  kind: PartnerKind;
  name: string;
  country: string | null;
  location: string | null;
  contact_name: string | null;
  email: string | null;
  phone: string | null;
  license_number: string | null;
  customs_stations: string | null;
  specialties: string | null;
  notes: string | null;
  preferred: boolean;
  archived_at: string | null;
  created_at: string;
  usage: PartnerUsage | null;
};

export type PartnerHistoryItem = { type: "order" | "clearance"; id: string; reference: string; title: string; status: string; at: string };
export type PartnerDetail = Partner & { history: PartnerHistoryItem[] };

export type PartnerSuggestion = {
  kind: PartnerKind;
  name: string;
  country: string | null;
  contact_name: string | null;
  email: string | null;
  phone: string | null;
  license_number: string | null;
  customs_stations: string | null;
  times_used: number;
  last_used_at: string;
};

export const PARTNER_FIELDS = ["name", "country", "location", "contact_name", "email", "phone", "license_number", "customs_stations", "specialties", "notes"] as const;
export type PartnerField = (typeof PARTNER_FIELDS)[number];
export type PartnerForm = Partial<Record<PartnerField, string>> & { preferred?: boolean };

export const KIND_LABEL: Record<PartnerKind, string> = { EXPORTER: "exporter", CNF_AGENT: "C&F agent" };

export function partnerInitials(name: string): string {
  const words = name.replace(/[^\p{L}\p{N} ]/gu, " ").split(/\s+/).filter(Boolean);
  return ((words[0]?.[0] ?? "") + (words[1]?.[0] ?? "")).toUpperCase() || "?";
}

export const partnersApi = {
  list: (kind: PartnerKind, includeArchived = false) => api<Partner[]>(`/partners?kind=${kind}${includeArchived ? "&include_archived=true" : ""}`),
  get: (id: string) => api<PartnerDetail>(`/partners/${id}`),
  suggestions: (kind: PartnerKind) => api<PartnerSuggestion[]>(`/partners/suggestions?kind=${kind}`),
  create: (body: Record<string, unknown>) => api<PartnerDetail>("/partners", { method: "POST", json: body }),
  update: (id: string, body: Record<string, unknown>) => api<PartnerDetail>(`/partners/${id}`, { method: "PATCH", json: body }),
  archive: (id: string) => api<PartnerDetail>(`/partners/${id}/archive`, { method: "POST" }),
  restore: (id: string) => api<PartnerDetail>(`/partners/${id}/restore`, { method: "POST" }),
};
