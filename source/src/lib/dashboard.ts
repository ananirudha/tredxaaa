import { api } from "./api";
import type { Page as ListPage, Shipment } from "./shipments";

export type AttentionItem = {
  level: "HIGH" | "DUE_SOON" | "UPDATE";
  kind: "mismatch" | "unreadable" | "needs_review" | "missing_documents" | "unconfirmed_conditions" | "review_payment" | "clearance_blocked";
  title: string;
  detail: string;
  shipment_id: string;
  shipment_reference: string;
  estimated_arrival: string | null;
  page: "Documents" | "Shipments" | "Clearance";
};

export type DashboardSummary = {
  generated_at: string;
  stats: {
    active_imports: { count: number; added_this_month: number };
    in_transit: { count: number; arriving_soon: number; arriving_soon_days: number };
    document_health: { percent: number | null; ready: number; needed: number; needs_attention: number; missing: number };
    open_requests: { available: boolean; count: number | null; drafts: number; active_orders: number };
  };
  priority: {
    shipment: Shipment;
    readiness_percent: number;
    issue: { severity: "MISMATCH" | "NEEDS_REVIEW" | "UNREADABLE"; title: string; message: string; count: number } | null;
  } | null;
  attention: AttentionItem[];
  attention_total: number;
};

export type ActivityEvent = {
  id: string;
  occurred_at: string;
  event_type: string;
  description: string;
  shipment_id: string | null;
  shipment_reference: string | null;
  actor_label: string;
};

export const dashboardApi = {
  summary: () => api<DashboardSummary>("/dashboard/summary"),
  activity: (limit: number) => api<ListPage<ActivityEvent>>(`/activity?limit=${limit}`),
};

/** Icon and colour for an activity row, from its event type. */
export function activityLook(eventType: string): [icon: string, tone: string] {
  if (eventType === "verification.completed") return ["alert", "amber"];
  if (eventType.startsWith("verification.")) return ["check", "green"];
  if (eventType === "document.processed") return ["sparkle", "purple"];
  if (eventType.startsWith("document")) return ["file", "green"];
  if (eventType === "shipment.status_changed") return ["truck", "blue"];
  if (eventType.startsWith("ai.")) return ["sparkle", "purple"];
  if (eventType.startsWith("review.")) return ["users", "purple"];
  if (eventType.startsWith("timeline.")) return ["check", "blue"];
  return ["box", "blue"];
}

export function timeAgo(value: string, now = Date.now()): string {
  const seconds = Math.max(0, Math.round((now - new Date(value).getTime()) / 1000));
  if (seconds < 60) return "Just now";
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} hour${hours === 1 ? "" : "s"} ago`;
  const days = Math.round(hours / 24);
  if (days === 1) return "Yesterday";
  if (days < 7) return `${days} days ago`;
  return new Date(value).toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

export function greeting(date = new Date()): string {
  const hour = date.getHours();
  if (hour < 12) return "Good morning";
  if (hour < 17) return "Good afternoon";
  return "Good evening";
}
