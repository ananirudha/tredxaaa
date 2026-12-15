import { api } from "./api";

export type Conversation = {
  id: string;
  kind: "TEAM" | "REVIEW";
  subject: string;
  counterpart: string;
  shipment_id: string | null;
  shipment_reference: string | null;
  review_request_id: string | null;
  review_reference: string | null;
  last_message_preview: string | null;
  last_message_sender: string | null;
  last_message_at: string | null;
  unread: number;
  can_post: boolean;
  created_at: string;
};

export type ChatMessage = { id: string; body: string; sender_name: string; sender_company: string | null; mine: boolean; from_my_company: boolean; created_at: string };

export function initials(name: string): string {
  return name.replace(/[^A-Za-z0-9 ]/g, " ").split(" ").filter(Boolean).slice(0, 2).map((p) => p[0]).join("").toUpperCase() || "TX";
}

export function shortTime(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  const today = new Date();
  if (d.toDateString() === today.toDateString()) return d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
  const yesterday = new Date(today.getTime() - 86400000);
  if (d.toDateString() === yesterday.toDateString()) return "Yesterday";
  return d.toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

export const messagingApi = {
  list: () => api<Conversation[]>("/conversations"),
  unread: () => api<{ conversations: number }>("/conversations/unread-count"),
  create: (body: Record<string, unknown>) => api<Conversation>("/conversations", { method: "POST", json: body }),
  messages: (id: string) => api<ChatMessage[]>(`/conversations/${id}/messages`),
  send: (id: string, body: string) => api<ChatMessage>(`/conversations/${id}/messages`, { method: "POST", json: { body } }),
  read: (id: string) => api<Conversation>(`/conversations/${id}/read`, { method: "POST" }),
};
