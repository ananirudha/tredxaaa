import { useState } from "react";
import type { AccountStatus, AdminUser, Role, VerificationState } from "../api";
import { adminApi, APPLICATION_LABELS, type UserQuery } from "./adminApi";
import { ReverificationDialog } from "./AdminRenewals";
import { AdminHead, AdminOnly, Drawer, KeyValues, Pager, ReasonDialog, StatusPill, errorOf, formatDateTime, humanize, useAdminLoad } from "./shared";

type Action = { kind: "suspend" | "reactivate" | "deactivate" | "reject"; user: AdminUser };
const ACTION_TEXT: Record<Action["kind"], { title: string; label: string; confirm: string; danger?: boolean }> = {
  suspend: { title: "Suspend account", label: "Reason (sent to the user and kept in the audit log)", confirm: "Suspend", danger: true },
  reactivate: { title: "Reactivate account", label: "Reason (kept in the audit log)", confirm: "Reactivate" },
  deactivate: { title: "Deactivate account", label: "Reason (kept in the audit log). The user can no longer sign in.", confirm: "Deactivate", danger: true },
  reject: { title: "Reject application", label: "Reason (sent to the applicant)", confirm: "Reject", danger: true },
};

/** User management: search, filters, account actions and a per-user record. */
export function AdminUsers({ go, currentUserId, initialUserId }: { go: (page: string, id?: string) => void; currentUserId: string; initialUserId?: string }) {
  const [filters, setFilters] = useState<UserQuery>({ sort: "-created_at", page: 1, size: 20 });
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState<string | undefined>(initialUserId);
  const [action, setAction] = useState<Action>();
  const [notice, setNotice] = useState("");
  const { data, setData, error, forbidden, loading, reload } = useAdminLoad(() => adminApi.users(filters), [JSON.stringify(filters)]);
  if (forbidden) return <AdminOnly/>;
  const set = (change: Partial<UserQuery>) => setFilters((current) => ({ ...current, page: 1, ...change }));
  const replace = (user: AdminUser) => setData((current) => current && { ...current, items: current.items.map((item) => item.id === user.id ? user : item) });

  const run = async (kind: Action["kind"], user: AdminUser, reason: string) => {
    const updated = kind === "suspend" ? await adminApi.suspend(user.id, reason)
      : kind === "reactivate" ? await adminApi.reactivate(user.id, reason)
      : kind === "deactivate" ? await adminApi.deactivate(user.id, reason)
      : await adminApi.reject(user.id, reason);
    replace(updated);
    setAction(undefined);
    const done = { suspend: "suspended", reactivate: "reactivated", deactivate: "deactivated", reject: "rejected" }[kind];
    setNotice(`${user.company || user.name}: ${done}.`);
  };

  return <>
    <AdminHead eyebrow="ADMINISTRATION" title="User management" sub="Every account on Tradexa. Suspending or deactivating signs the user out everywhere."/>
    <div className="admin-filters">
      <form onSubmit={(event) => { event.preventDefault(); set({ q: search.trim() || undefined }); }}><input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Name, email, company or reference"/><button className="secondary">Search</button></form>
      <select value={filters.role ?? ""} onChange={(event) => set({ role: (event.target.value || undefined) as Role | undefined })} aria-label="Role"><option value="">All roles</option>{(["Importer", "Exporter", "C&F Agent", "Administrator", "Developer"] as Role[]).map((role) => <option key={role}>{role}</option>)}</select>
      <select value={filters.status ?? ""} onChange={(event) => set({ status: (event.target.value || undefined) as VerificationState | undefined })} aria-label="Verification"><option value="">Any verification</option>{(["EMAIL_UNVERIFIED", "PENDING_VERIFICATION", "APPROVED", "VERIFIED", "REJECTED"] as VerificationState[]).map((status) => <option key={status} value={status}>{humanize(status)}</option>)}</select>
      <select value={filters.account_status ?? ""} onChange={(event) => set({ account_status: (event.target.value || undefined) as AccountStatus | undefined })} aria-label="Account status"><option value="">Any account status</option>{(["ACTIVE", "SUSPENDED", "DEACTIVATED"] as AccountStatus[]).map((status) => <option key={status} value={status}>{humanize(status)}</option>)}</select>
      <select value={filters.application_status ?? ""} onChange={(event) => set({ application_status: (event.target.value || undefined) as UserQuery["application_status"] })} aria-label="Application"><option value="">Any application</option><option value="NONE">No application</option>{Object.entries(APPLICATION_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select>
      <label>Registered from<input type="date" value={filters.registered_from ?? ""} onChange={(event) => set({ registered_from: event.target.value || undefined })}/></label>
      <label>to<input type="date" value={filters.registered_to ?? ""} onChange={(event) => set({ registered_to: event.target.value || undefined })}/></label>
      <select value={filters.sort} onChange={(event) => set({ sort: event.target.value })} aria-label="Sort"><option value="-created_at">Newest first</option><option value="created_at">Oldest first</option><option value="name">Name A–Z</option><option value="-name">Name Z–A</option><option value="-last_login">Recent sign-in</option><option value="last_login">Oldest sign-in</option></select>
    </div>
    {error && <div className="verification-alert" role="alert">{error}</div>}
    {notice && <p className="profile-saved" role="status">{notice}</p>}
    <section className="panel">
      {loading && !data ? <p className="verification-empty" role="status">Loading users…</p> : data && data.items.length === 0 ? <p className="verification-empty">No users match these filters.</p> : data && <>
        <div className="verification-table-wrap"><table className="verification-table admin-table">
          <thead><tr><th>User</th><th>Role</th><th>Verification</th><th>Account</th><th>Application</th><th>Activity</th><th>Last sign-in</th><th/></tr></thead>
          <tbody>{data.items.map((user) => {
            const staff = user.role === "Administrator" || user.role === "Developer";
            const self = user.id === currentUserId;
            return <tr key={user.id}>
              <td><button className="text-button admin-link" onClick={() => setSelected(user.id)}><strong>{user.company || user.name}</strong></button><p className="cf-muted">{user.name} · {user.email}{!user.email_verified && " · email not verified"}</p></td>
              <td>{user.role}</td>
              <td><StatusPill status={user.verification_status}/></td>
              <td><StatusPill status={user.account_status}/></td>
              <td>{user.application_status ? <button className="text-button" onClick={() => user.application_id && go("AdminVerification", user.application_id)}>{APPLICATION_LABELS[user.application_status]}{user.application_reference ? ` · ${user.application_reference}` : ""}</button> : "—"}</td>
              <td>{user.import_request_count} requests · {user.assignment_count} assignments</td>
              <td>{formatDateTime(user.last_login_at)}</td>
              <td><div className="verification-row-actions">
                {!staff && !self && user.account_status === "ACTIVE" && <button className="text-button" onClick={() => setAction({ kind: "suspend", user })}>Suspend</button>}
                {!staff && !self && user.account_status !== "ACTIVE" && <button className="text-button" onClick={() => setAction({ kind: "reactivate", user })}>Reactivate</button>}
                {!staff && !self && user.account_status !== "DEACTIVATED" && <button className="text-button" onClick={() => setAction({ kind: "deactivate", user })}>Deactivate</button>}
              </div></td>
            </tr>;
          })}</tbody>
        </table></div>
        <Pager page={data.page} size={data.size} total={data.total} onPage={(page) => setFilters((current) => ({ ...current, page }))}/>
      </>}
    </section>
    {selected && <UserDrawer id={selected} go={go} onClose={() => setSelected(undefined)} onAction={(kind, user) => setAction({ kind, user })} currentUserId={currentUserId}/>}
    {action && <ReasonDialog {...ACTION_TEXT[action.kind]} onCancel={() => setAction(undefined)} onSubmit={async (reason) => { await run(action.kind, action.user, reason); void reload(); }}/>}
  </>;
}

function UserDrawer({ id, go, onClose, onAction, currentUserId }: { id: string; go: (page: string, id?: string) => void; onClose: () => void; onAction: (kind: Action["kind"], user: AdminUser) => void; currentUserId: string }) {
  const { data, error } = useAdminLoad(() => adminApi.user(id), [id]);
  const [approveError, setApproveError] = useState("");
  const [reverify, setReverify] = useState(false);
  const [notice, setNotice] = useState("");
  const user = data?.user;
  const staff = user?.role === "Administrator" || user?.role === "Developer";
  return <Drawer title={user ? user.company || user.name : "User"} kicker="USER RECORD" onClose={onClose}>
    {(error || approveError) && <div className="verification-alert" role="alert">{error || approveError}</div>}
    {notice && <p className="profile-saved" role="status">{notice}</p>}
    {reverify && user && <ReverificationDialog userId={user.id} company={user.company || user.name} onClose={() => setReverify(false)} onDone={(message) => { setReverify(false); setNotice(message); }}/>}
    {!data ? <p className="cf-muted">Loading…</p> : user && <>
      <div className="admin-actions">
        {user.application_id && <button className="secondary" onClick={() => go("AdminVerification", user.application_id ?? undefined)}>Open application</button>}
        {!staff && user.application_status === "APPROVED" && <button className="secondary" onClick={() => setReverify(true)}>Request re-verification</button>}
        {user.application_status === "SUBMITTED" && <button className="primary" onClick={() => void adminApi.approve(user.id).then(onClose).catch((approveFailure: unknown) => setApproveError(errorOf(approveFailure)))}>Approve</button>}
        {!staff && user.id !== currentUserId && user.account_status === "ACTIVE" && <button className="secondary" onClick={() => onAction("suspend", user)}>Suspend</button>}
        {!staff && user.id !== currentUserId && user.account_status !== "ACTIVE" && <button className="secondary" onClick={() => onAction("reactivate", user)}>Reactivate</button>}
      </div>
      <KeyValues data={{ email: user.email, phone: user.phone, role: user.role, verification: humanize(user.verification_status), account_status: humanize(user.account_status), email_verified: user.email_verified, registered: user.created_at, last_sign_in: user.last_login_at, active_sessions: data.active_sessions }}/>
      {data.active_agent_assignments.length > 0 && <section><h3>Active assignments as C&amp;F agent</h3><ul className="admin-list">{data.active_agent_assignments.map((item) => <li key={item.id}>{item.reference} · {item.importer_company} <StatusPill status={item.status}/></li>)}</ul><p className="cf-muted">Suspending this agent notifies these importers.</p></section>}
      {data.history.length > 0 && <section><h3>Application decisions</h3><ul className="admin-list">{data.history.map((item) => <li key={item.id}><StatusPill status={item.decision}/> {formatDateTime(item.created_at)}{item.reviewer ? ` · ${item.reviewer}` : ""}{item.note && <p>{item.note}</p>}</li>)}</ul></section>}
      {data.import_requests.length > 0 && <section><h3>Import requests</h3><ul className="admin-list">{data.import_requests.map((item) => <li key={item.id}><button className="text-button" onClick={() => go("AdminTrades", item.id)}>{item.reference}</button> {item.title} <StatusPill status={item.status}/></li>)}</ul></section>}
      {data.assignments.length > 0 && <section><h3>Assignments</h3><ul className="admin-list">{data.assignments.map((item) => <li key={item.id}>{item.reference} · {item.title} <StatusPill status={item.status}/></li>)}</ul></section>}
      {data.complaints.length > 0 && <section><h3>Complaints</h3><ul className="admin-list">{data.complaints.map((item, index) => <li key={index}>{String(item.category ?? "")} <StatusPill status={String(item.status ?? "")}/> {String(item.description ?? "")}</li>)}</ul></section>}
      {data.recent_audit.length > 0 && <section><h3>Recent activity</h3><ul className="admin-activity">{data.recent_audit.map((event) => <li key={event.id}><strong>{event.action}</strong><span>{event.actor_name ?? "System"}</span><time>{formatDateTime(event.created_at)}</time></li>)}</ul><button className="text-button" onClick={() => go("AdminAudit", user.id)}>Full audit trail</button></section>}
    </>}
  </Drawer>;
}
