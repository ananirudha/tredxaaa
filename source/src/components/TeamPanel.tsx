import { useCallback, useEffect, useState } from "react";
import { Badge } from "./ui";
import { errorMessage, type Me } from "../lib/api";
import { formatDate } from "../lib/shipments";
import { ROLE_HELP, ROLE_NAMES, teamApi, type Invitation, type Member, type TeamRole } from "../lib/team";

const INVITE_TONE = { PENDING: "amber", ACCEPTED: "green", EXPIRED: "gray" } as const;

/** Team section of Settings. Everyone in the company sees the members; owners can manage them. */
export function TeamPanel({ me }: { me: Me }) {
  const manage = me.permissions.includes("members:manage");
  const [members, setMembers] = useState<Member[] | null>(null);
  const [invitations, setInvitations] = useState<Invitation[]>([]);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<TeamRole>("IMPORTER_STAFF");
  const [confirmRemove, setConfirmRemove] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const load = useCallback(() => {
    teamApi.members().then(setMembers).catch((e) => { setError(errorMessage(e, "The team could not be loaded.")); setMembers([]); });
    if (manage) teamApi.invitations().then(setInvitations).catch(() => setInvitations([]));
  }, [manage]);
  useEffect(() => { load(); }, [load]);

  const run = async (action: () => Promise<string>) => {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      setNotice(await action());
      load();
    } catch (e) {
      setError(errorMessage(e, "That could not be saved."));
    } finally {
      setBusy(false);
      setConfirmRemove("");
    }
  };
  const sentText = (i: Invitation) => i.email_sent
    ? `Invitation sent to ${i.email}. The link works until ${formatDate(i.expires_at)}.`
    : `Invitation created for ${i.email}, but email isn't set up on this server, so it wasn't sent. Ask your Tradexa operator to send the link.`;

  const invite = (e: React.FormEvent) => {
    e.preventDefault();
    void run(async () => { const i = await teamApi.invite(email.trim(), role); setEmail(""); return sentText(i); });
  };
  const pending = invitations.filter((i) => i.status !== "ACCEPTED");

  return <section className="profile-settings panel team-panel">
    <div className="profile-settings-photo"><div><strong>Team</strong><p>{manage ? "Invite colleagues, change what they can do, or remove them." : "People in your company. Ask an owner to invite or remove someone."}</p></div></div>
    {members === null ? <p className="panel-empty">Loading…</p> : <div className="team-list">
      {members.map((m) => {
        const self = m.user_id === me.id;
        return <div className="team-row" key={m.id}>
          <div><strong>{m.full_name || m.email}{self ? " (you)" : ""}</strong><p>{m.email} · joined {formatDate(m.joined_at)}</p></div>
          {manage && !self
            ? <select aria-label={`Role for ${m.email}`} value={m.role} disabled={busy} onChange={(e) => { const next = e.target.value as TeamRole; void run(async () => { await teamApi.setRole(m.id, next); return `${m.full_name || m.email} is now ${ROLE_NAMES[next].toLowerCase()}.`; }); }}>{(Object.keys(ROLE_NAMES) as TeamRole[]).map((r) => <option key={r} value={r}>{ROLE_NAMES[r]}</option>)}</select>
            : <Badge tone={m.role === "IMPORTER_OWNER" ? "blue" : "gray"}>{ROLE_NAMES[m.role] ?? m.role}</Badge>}
          {manage && !self && (confirmRemove === m.id
            ? <span className="team-confirm">Remove? They're signed out at once. <button className="text-button danger" disabled={busy} onClick={() => { void run(async () => { await teamApi.remove(m.id); return `${m.full_name || m.email} was removed.`; }); }}>Remove</button><button className="text-button" onClick={() => setConfirmRemove("")}>Keep</button></span>
            : <button className="text-button" onClick={() => setConfirmRemove(m.id)}>Remove</button>)}
        </div>;
      })}
    </div>}
    {manage && <>
      {pending.length > 0 && <div className="team-list"><h3>Invitations</h3>{pending.map((i) => <div className="team-row" key={i.id}>
        <div><strong>{i.email}</strong><p>{ROLE_NAMES[i.role]}{i.invited_by_name ? ` · invited by ${i.invited_by_name}` : ""} · {i.status === "EXPIRED" ? `expired ${formatDate(i.expires_at)}` : `expires ${formatDate(i.expires_at)}`}</p></div>
        <Badge tone={INVITE_TONE[i.status]}>{i.status === "PENDING" ? "Pending" : "Expired"}</Badge>
        <span className="team-actions"><button className="text-button" disabled={busy} onClick={() => { void run(async () => sentText(await teamApi.resend(i.id))); }}>Resend</button><button className="text-button" disabled={busy} onClick={() => { void run(async () => { await teamApi.revoke(i.id); return `Invitation for ${i.email} revoked. Its link no longer works.`; }); }}>Revoke</button></span>
      </div>)}</div>}
      <form className="team-invite" onSubmit={invite}>
        <label>Invite by email<input type="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="colleague@company.com" required/></label>
        <label>Role<select value={role} onChange={(e) => setRole(e.target.value as TeamRole)}>{(Object.keys(ROLE_NAMES) as TeamRole[]).map((r) => <option key={r} value={r}>{ROLE_NAMES[r]}</option>)}</select></label>
        <button className="primary" type="submit" disabled={busy}>{busy ? "Working..." : "Send invitation"}</button>
      </form>
      <p className="modal-note">{ROLE_NAMES[role]}: {ROLE_HELP[role]}</p>
    </>}
    {error && <p className="auth-error" role="alert">{error}</p>}
    {notice && <p className="profile-saved" role="status">{notice}</p>}
  </section>;
}
