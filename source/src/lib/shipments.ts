import { api } from "./api";

export type ShipmentStatus = "PLANNED" | "BOOKED" | "IN_TRANSIT" | "ARRIVED" | "CLEARANCE_IN_PROGRESS" | "DELIVERED" | "CANCELLED";
export type TimelineStage = "REQUEST_CREATED" | "EXPORTER_MATCHED" | "ORDER_CONFIRMED" | "DOCUMENTS_REVIEW" | "CNF_CLEARANCE" | "SHIPMENT_DELIVERY";
export type MilestoneStatus = "PENDING" | "IN_PROGRESS" | "COMPLETED" | "BLOCKED" | "NOT_APPLICABLE";
export type PartyRole = "EXPORTER" | "IMPORTER" | "CONSIGNEE" | "NOTIFY_PARTY" | "CNF_AGENT" | "SHIPPING_LINE" | "ISSUING_BANK" | "INSURER";

export type ShipmentSummary = {
  id: string;
  reference: string;
  title: string;
  status: ShipmentStatus;
  destination: string | null;
  port_of_discharge: string | null;
  estimated_arrival: string | null;
  is_priority: boolean;
  archived_at: string | null;
  created_at: string;
  updated_at: string;
};

export type Milestone = {
  id: string;
  stage: TimelineStage;
  position: number;
  status: MilestoneStatus;
  completed_at: string | null;
  note: string | null;
  responsible_party: string | null;
  updated_at: string;
  editable_by_importer: boolean;
};

export type Timeline = { shipment_id: string; current_stage: TimelineStage | null; stages: Milestone[] };

export type Party = { id: string; role: PartyRole; name: string; address: string | null; contact_email: string | null; contact_phone: string | null };

export type Shipment = ShipmentSummary & {
  product_description: string | null;
  hs_code: string | null;
  origin_country: string | null;
  port_of_loading: string | null;
  incoterms: string | null;
  estimated_departure: string | null;
  actual_departure: string | null;
  actual_arrival: string | null;
  priority_set_at: string | null;
  parties: Party[];
  timeline: Timeline;
};

export type Page<T> = { items: T[]; next_cursor: string | null };

export type NewShipment = {
  title: string;
  hs_code?: string;
  origin_country?: string;
  port_of_loading?: string;
  port_of_discharge?: string;
  destination?: string;
  incoterms?: string;
  estimated_arrival?: string;
};

export const STAGE_LABELS: Record<TimelineStage, string> = {
  REQUEST_CREATED: "Request created",
  EXPORTER_MATCHED: "Exporter matched",
  ORDER_CONFIRMED: "Order confirmed",
  DOCUMENTS_REVIEW: "Documents review",
  CNF_CLEARANCE: "C&F clearance",
  SHIPMENT_DELIVERY: "Shipment delivery",
};

export const STATUS_LABELS: Record<ShipmentStatus, string> = {
  PLANNED: "Planned",
  BOOKED: "Booked",
  IN_TRANSIT: "In transit",
  ARRIVED: "Arrived",
  CLEARANCE_IN_PROGRESS: "In clearance",
  DELIVERED: "Delivered",
  CANCELLED: "Cancelled",
};

export const STATUS_TONES: Record<ShipmentStatus, string> = {
  PLANNED: "slate",
  BOOKED: "purple",
  IN_TRANSIT: "blue",
  ARRIVED: "blue",
  CLEARANCE_IN_PROGRESS: "amber",
  DELIVERED: "green",
  CANCELLED: "grey",
};

export const MILESTONE_LABELS: Record<MilestoneStatus, string> = {
  PENDING: "Pending",
  IN_PROGRESS: "In progress",
  COMPLETED: "Completed",
  BLOCKED: "Blocked",
  NOT_APPLICABLE: "Not applicable",
};

// Statuses an importer can record by hand, in the order a shipment moves.
const MOVEMENT: ShipmentStatus[] = ["PLANNED", "BOOKED", "IN_TRANSIT", "ARRIVED", "CLEARANCE_IN_PROGRESS", "DELIVERED"];
const SETTABLE: ShipmentStatus[] = ["BOOKED", "IN_TRANSIT", "ARRIVED", "DELIVERED"];

export function nextStatuses(current: ShipmentStatus): ShipmentStatus[] {
  if (current === "DELIVERED" || current === "CANCELLED") return [];
  const after = SETTABLE.filter((status) => MOVEMENT.indexOf(status) > MOVEMENT.indexOf(current));
  return [...after, "CANCELLED"];
}

export function formatDate(value: string | null | undefined): string {
  if (!value) return "";
  const date = new Date(value.length === 10 ? `${value}T00:00:00` : value);
  return date.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}

export const shipmentsApi = {
  list: (params: Record<string, string> = {}) => api<Page<ShipmentSummary>>(`/shipments?${new URLSearchParams({ limit: "100", ...params })}`),
  get: (id: string) => api<Shipment>(`/shipments/${id}`),
  create: (body: NewShipment) => api<Shipment>("/shipments", { method: "POST", json: body }),
  changeStatus: (id: string, status: ShipmentStatus, note?: string) => api<Shipment>(`/shipments/${id}/status`, { method: "POST", json: { status, note: note || null } }),
  updateStage: (id: string, stage: TimelineStage, status: MilestoneStatus, note?: string) =>
    api<Timeline>(`/shipments/${id}/timeline/${stage}`, { method: "PATCH", json: { status, note: note || null } }),
  setPriority: (id: string, priority: boolean) => api<Shipment>(`/shipments/${id}/priority`, { method: priority ? "PUT" : "DELETE" }),
};
