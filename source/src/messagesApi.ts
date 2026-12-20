// Messaging API: conversations between trade parties, plain-text messages, attachments.

import { apiFetch, apiFetchBlob, apiUpload } from "./api";

export type ConversationKind = "DIRECT" | "IMPORT_REQUEST" | "ASSIGNMENT" | "TRADE_REQUEST";
export type Participant = { user_id: string; name: string; company: string; role: string; last_read_at: string | null; is_me: boolean };
export type Conversation = {
  id: string; kind: ConversationKind; kind_label: string; title: string; counterpart: Participant | null; participants: Participant[];
  unread_count: number; last_message: { preview: string; kind: string; is_mine: boolean; deleted: boolean; created_at: string } | null;
  last_message_at: string | null; import_request: { id: string; reference: string; title: string; status: string; port_of_entry: string } | null;
  assignment_id: string | null;
  /** The trade request negotiated here; kept after acceptance, when the conversation moves to the order. */
  trade_request?: { id: string; reference: string; status: string; status_label: string } | null;
  can_send: boolean; can_reference_documents: boolean; created_at: string;
};
export type Attachment = {
  id: string; kind: "UPLOAD" | "DOCUMENT"; filename: string; content_type: string; size: number;
  document_label: string | null; version: number | null; available: boolean;
};
export type ChatMessage = {
  id: string; sender_id: string | null; sender_company: string | null; is_mine: boolean; kind: string; body: string;
  created_at: string; deleted: boolean; can_delete_until: string | null; attachments: Attachment[];
};
export type MessagePage = { items: ChatMessage[]; has_more: boolean; next_before: string | null; participants: Participant[] };
export type SharableDocument = { document_id: string; version_id: string; label: string; filename: string; version: number; size: number };
export type OpenConversation =
  | { kind: "DIRECT"; user_id: string }
  | { kind: "IMPORT_REQUEST"; import_request_id: string }
  | { kind: "ASSIGNMENT"; assignment_id: string }
  | { kind: "TRADE_REQUEST"; trade_request_id: string };

export const MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024;
export const MAX_MESSAGE_LENGTH = 5000;

export const messagesApi = {
  list: () => apiFetch<Conversation[]>("/api/conversations"),
  /** Returns the existing conversation if there is one. */
  open: (body: OpenConversation) => apiFetch<Conversation>("/api/conversations", { method: "POST", body }),
  get: (id: string) => apiFetch<Conversation>(`/api/conversations/${id}`),
  messages: (id: string, before?: string) => apiFetch<MessagePage>(`/api/conversations/${id}/messages${before ? `?before=${encodeURIComponent(before)}` : ""}`),
  send: (id: string, body: string, documentVersionIds: string[] = []) =>
    apiFetch<ChatMessage>(`/api/conversations/${id}/messages`, { method: "POST", body: { body, document_version_ids: documentVersionIds } }),
  upload: (id: string, file: File, body: string, onProgress: (fraction: number) => void) => {
    const form = new FormData();
    form.append("file", file);
    if (body) form.append("body", body);
    return apiUpload<ChatMessage>(`/api/conversations/${id}/attachments`, form, onProgress);
  },
  remove: (id: string, messageId: string) => apiFetch<ChatMessage>(`/api/conversations/${id}/messages/${messageId}`, { method: "DELETE" }),
  read: (id: string) => apiFetch<{ unread_count: number; last_read_at: string }>(`/api/conversations/${id}/read`, { method: "POST" }),
  documents: (id: string) => apiFetch<SharableDocument[]>(`/api/conversations/${id}/documents`),
  attachmentFile: (id: string, attachmentId: string) => apiFetchBlob(`/api/conversations/${id}/attachments/${attachmentId}/file`),
};
