import { api } from "./api";

export type ImportRequestStatus = "DRAFT" | "OPEN" | "ORDERED" | "CLOSED" | "CANCELLED";
export type OrderStatus = "DRAFT" | "CONFIRMED" | "COMPLETED" | "CANCELLED";

export type ImportRequest = {
  id: string;
  reference: string;
  title: string;
  product_description: string | null;
  hs_code: string | null;
  quantity: string | null;
  quantity_unit: string | null;
  target_price_note: string | null;
  preferred_origin_country: string | null;
  incoterms: string | null;
  port_of_discharge: string | null;
  target_delivery_date: string | null;
  notes: string | null;
  status: ImportRequestStatus;
  opened_at: string | null;
  closed_at: string | null;
  close_reason: string | null;
  created_at: string;
  updated_at: string;
  order_ids: string[];
};

export type Order = {
  id: string;
  reference: string;
  title: string;
  hs_code: string | null;
  exporter_name: string | null;
  exporter_country: string | null;
  exporter_contact_email: string | null;
  quantity: string | null;
  quantity_unit: string | null;
  total_amount: string | null;
  currency: string | null;
  incoterms: string | null;
  payment_terms: string | null;
  proforma_number: string | null;
  port_of_loading: string | null;
  port_of_discharge: string | null;
  order_date: string | null;
  notes: string | null;
  status: OrderStatus;
  confirmed_at: string | null;
  completed_at: string | null;
  cancelled_at: string | null;
  cancel_reason: string | null;
  created_at: string;
  updated_at: string;
  import_request_id: string | null;
  import_request_reference: string | null;
  shipment_id: string | null;
  shipment_reference: string | null;
};

export type RequestForm = Partial<Record<"title" | "product_description" | "hs_code" | "quantity" | "quantity_unit" | "target_price_note" | "preferred_origin_country" | "incoterms" | "port_of_discharge" | "target_delivery_date" | "notes", string>>;
export type OrderForm = Partial<Record<"title" | "hs_code" | "exporter_name" | "exporter_country" | "exporter_contact_email" | "quantity" | "quantity_unit" | "total_amount" | "currency" | "incoterms" | "payment_terms" | "proforma_number" | "port_of_loading" | "port_of_discharge" | "order_date" | "notes", string>>;

export const REQUEST_STATUS: Record<ImportRequestStatus, [string, string]> = {
  DRAFT: ["Draft", "slate"],
  OPEN: ["Open", "blue"],
  ORDERED: ["Ordered", "green"],
  CLOSED: ["Closed", "grey"],
  CANCELLED: ["Cancelled", "grey"],
};

export const ORDER_STATUS: Record<OrderStatus, [string, string]> = {
  DRAFT: ["Draft", "slate"],
  CONFIRMED: ["Confirmed", "blue"],
  COMPLETED: ["Completed", "green"],
  CANCELLED: ["Cancelled", "grey"],
};

export const UNITS = ["", "KG", "MT", "PCS", "BALES", "CARTONS", "LITRES", "METRES"];
export const CURRENCIES = ["USD", "EUR", "CNY", "INR", "BDT", "GBP", "JPY"];

/** Empty strings become "not set"; two-letter country codes are upper-cased. */
export function clean<T extends Record<string, string | undefined>>(form: T, keepEmpty = false): Record<string, string | null> {
  const out: Record<string, string | null> = {};
  for (const [key, raw] of Object.entries(form)) {
    const value = (raw ?? "").trim();
    if (!value) {
      if (keepEmpty) out[key] = null;
      continue;
    }
    out[key] = key.endsWith("country") ? value.toUpperCase() : value;
  }
  return out;
}

export function formatQuantity(quantity: string | null, unit: string | null): string {
  if (!quantity) return "";
  return `${Number(quantity).toLocaleString(undefined, { maximumFractionDigits: 3 })}${unit ? ` ${unit}` : ""}`;
}

export function formatAmount(amount: string | null, currency: string | null): string {
  if (!amount) return "—";
  const value = Number(amount);
  const cents = !Number.isInteger(value);
  const n = value.toLocaleString(undefined, { minimumFractionDigits: cents ? 2 : 0, maximumFractionDigits: 2 });
  return currency === "BDT" ? `৳${n}` : `${currency ?? ""} ${n}`.trim();
}

export const requestsApi = {
  list: () => api<ImportRequest[]>("/import-requests"),
  create: (body: Record<string, unknown>) => api<ImportRequest>("/import-requests", { method: "POST", json: body }),
  update: (id: string, body: Record<string, unknown>) => api<ImportRequest>(`/import-requests/${id}`, { method: "PATCH", json: body }),
  open: (id: string) => api<ImportRequest>(`/import-requests/${id}/open`, { method: "POST" }),
  close: (id: string, status: "CLOSED" | "CANCELLED", reason: string) => api<ImportRequest>(`/import-requests/${id}/close`, { method: "POST", json: { status, reason } }),
};

export const ordersApi = {
  list: () => api<Order[]>("/orders"),
  create: (body: Record<string, unknown>) => api<Order>("/orders", { method: "POST", json: body }),
  update: (id: string, body: Record<string, unknown>) => api<Order>(`/orders/${id}`, { method: "PATCH", json: body }),
  confirm: (id: string, createShipment: boolean, estimatedArrival: string) => api<Order>(`/orders/${id}/confirm`, { method: "POST", json: { create_shipment: createShipment, estimated_arrival: estimatedArrival || null } }),
  createShipment: (id: string, estimatedArrival: string) => api<Order>(`/orders/${id}/shipment`, { method: "POST", json: { estimated_arrival: estimatedArrival || null } }),
  complete: (id: string) => api<Order>(`/orders/${id}/complete`, { method: "POST" }),
  cancel: (id: string, reason: string) => api<Order>(`/orders/${id}/cancel`, { method: "POST", json: { reason } }),
};
