import { api } from "./api";
import type { Page as ListPage } from "./shipments";
import type { Page } from "../types";

export type Notification = {
  id: string;
  kind: string;
  level: "HIGH" | "UPDATE";
  title: string;
  body: string;
  shipment_id: string | null;
  target_type: string | null;
  target_id: string | null;
  page: Page;
  read: boolean;
  created_at: string;
};

export type SearchResult = {
  type: "shipment" | "order" | "import_request" | "document" | "clearance";
  id: string;
  reference: string;
  title: string;
  subtitle: string | null;
  shipment_id: string | null;
  page: Page;
};

export const SEARCH_TYPE_LABEL: Record<SearchResult["type"], string> = {
  shipment: "Shipment",
  order: "Order",
  import_request: "Import request",
  document: "Document",
  clearance: "Clearance",
};

export function timeAgo(iso: string): string {
  const minutes = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  if (minutes < 1) return "Just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  return new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

export const notificationsApi = {
  list: (unreadOnly: boolean, cursor?: string) => api<ListPage<Notification>>(`/notifications?limit=30${unreadOnly ? "&unread_only=true" : ""}${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`),
  unread: () => api<{ unread: number }>("/notifications/unread-count"),
  read: (id: string) => api<Notification>(`/notifications/${id}/read`, { method: "POST" }),
  readAll: () => api<{ marked: number }>("/notifications/read-all", { method: "POST" }),
  search: (q: string) => api<{ query: string; results: SearchResult[] }>(`/search?q=${encodeURIComponent(q)}`),
};
