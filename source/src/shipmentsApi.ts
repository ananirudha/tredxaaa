// Shipment tracking API: one shipment per import request, party-reported milestones and the
// C&F agent's clearance stages on one timeline. Milestones travel as the labels shown on screen.

import { apiFetch, apiFetchBlob } from "./api";
import type { ImportRequestStatus } from "./tradeApi";

export type Shipment = {
  id: string; carrier: string | null; bill_of_lading_number: string | null; vessel_name: string | null;
  voyage_number: string | null; container_numbers: string[]; port_of_loading: string | null; port_of_discharge: string | null;
  etd: string | null; atd: string | null; eta: string | null; ata: string | null; created_at: string; updated_at: string;
};
export type ShipmentInput = Omit<Shipment, "id" | "created_at" | "updated_at">;
export type ShipmentRequest = {
  id: string; reference: string; title: string; hs_code: string | null; origin_country: string; port_of_entry: string;
  importer_company: string; exporter_company: string | null; exporter_confirmed: boolean; status: ImportRequestStatus;
};
export type ShipmentAgent = {
  assignment_id: string; agent_id: string; company: string; status: string; customs_station: string | null;
  city: string | null; district: string | null; licence_valid: boolean | null; accepted_at: string | null;
};
export type TimelineItem = {
  id: string; at: string; kind: "shipment_event" | "clearance"; milestone: string; title: string; note: string | null;
  reporter: string | null; reported_by_label: string; source: string | null; verified: boolean;
  document: { id: string; label: string } | null;
};
export type ShipmentDetail = {
  request: ShipmentRequest; shipment: Shipment | null; agent: ShipmentAgent | null; timeline: TimelineItem[];
  tracking: { connected: boolean; provider: string | null; message: string };
  permissions: { can_edit_details: boolean; milestones: string[] }; viewer_role: string;
};
export type ShipmentSummary = {
  request: ShipmentRequest; shipment: Shipment | null; latest_milestone: string | null; latest_at: string | null; agent_company: string | null;
};

export const shipmentsApi = {
  list: () => apiFetch<ShipmentSummary[]>("/api/shipments"),
  get: (requestId: string) => apiFetch<ShipmentDetail>(`/api/import-requests/${requestId}/shipment`),
  save: (requestId: string, body: ShipmentInput) => apiFetch<ShipmentDetail>(`/api/import-requests/${requestId}/shipment`, { method: "PUT", body }),
  report: (requestId: string, body: { milestone: string; occurred_at: string; note?: string | null; document_id?: string | null }) =>
    apiFetch<ShipmentDetail>(`/api/import-requests/${requestId}/shipment/events`, { method: "POST", body }),
  reportPdf: (requestId: string) => apiFetchBlob(`/api/import-requests/${requestId}/shipment/report`),
};
