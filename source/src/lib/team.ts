import { api } from "./api";

export type TeamRole = "IMPORTER_OWNER" | "IMPORTER_STAFF";
export type Member = { id: string; user_id: string; email: string; full_name: string; role: TeamRole; joined_at: string };
export type Invitation = { id: string; email: string; role: TeamRole; expires_at: string; accepted_at: string | null; status: "PENDING" | "ACCEPTED" | "EXPIRED"; invited_by_name: string | null; created_at: string | null; email_sent: boolean | null };

export const ROLE_NAMES: Record<TeamRole, string> = { IMPORTER_OWNER: "Owner", IMPORTER_STAFF: "Staff" };
export const ROLE_HELP: Record<TeamRole, string> = {
  IMPORTER_OWNER: "Everything staff can do, plus manage the team and company details and record customs releases.",
  IMPORTER_STAFF: "Works on shipments, documents, orders and clearance. Can't manage the team or record customs releases.",
};

export const teamApi = {
  members: () => api<Member[]>("/company/members"),
  invitations: () => api<Invitation[]>("/company/invitations"),
  invite: (email: string, role: TeamRole) => api<Invitation>("/company/invitations", { method: "POST", json: { email, role } }),
  resend: (id: string) => api<Invitation>(`/company/invitations/${id}/resend`, { method: "POST" }),
  revoke: (id: string) => api<{ message: string }>(`/company/invitations/${id}`, { method: "DELETE" }),
  setRole: (id: string, role: TeamRole) => api<Member>(`/company/members/${id}`, { method: "PATCH", json: { role } }),
  remove: (id: string) => api<{ message: string }>(`/company/members/${id}`, { method: "DELETE" }),
};
