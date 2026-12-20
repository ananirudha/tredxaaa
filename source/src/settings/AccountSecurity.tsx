// Settings sections shared by every role: password, signed-in sessions, notification email
// preferences, business profile shortcut and logout. Uses the existing auth and notification APIs.

import { useCallback, useEffect, useState } from "react";
import { authApi, type SessionInfo } from "../api";
import { useAuth } from "../auth";
import { errorText, formatDate, notificationsApi, type NotificationPreference } from "../tradeApi";

const PASSWORD_RULE = "At least 8 characters with upper and lower case letters, a number and a symbol.";
function strongPassword(value: string): boolean {
  return value.length >= 8 && /[A-Z]/.test(value) && /[a-z]/.test(value) && /\d/.test(value) && /[^A-Za-z0-9]/.test(value);
}

export function AccountSecurity({ onBusinessProfile, onLogout }: { onBusinessProfile?: () => void; onLogout: () => void | Promise<void> }) {
  const auth = useAuth();
  const user = auth.user!;
  return <>
    {onBusinessProfile && <section className="profile-settings panel">
      <div><strong>Business profile</strong><p className="cf-muted">{user.company || "No business name yet"} · verification: {user.verification_status.replace(/_/g, " ").toLowerCase()}. Business details and licences are managed in Business Verification and Annual Renewal.</p></div>
      <div className="profile-settings-actions"><button className="secondary" type="button" onClick={onBusinessProfile}>Open Business Verification</button></div>
    </section>}
    <PasswordSection/>
    <SessionsSection onLogout={onLogout}/>
    <PreferencesSection/>
    <section className="profile-settings panel">
      <div><strong>Log out</strong><p className="cf-muted">Sign out of Tradexa on this device.</p></div>
      <div className="profile-settings-actions"><button className="secondary" type="button" onClick={() => void onLogout()}>Log out</button></div>
    </section>
  </>;
}

function PasswordSection() {
  const auth = useAuth();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);
  const save = async (event: React.FormEvent) => {
    event.preventDefault();
    setSaved(false);
    if (!strongPassword(next)) { setError(`The new password does not meet the rules. ${PASSWORD_RULE}`); return; }
    if (next !== confirm) { setError("Password confirmation does not match."); return; }
    if (next === current) { setError("The new password must be different from your current password."); return; }
    setBusy(true);
    try {
      await auth.changePassword(current, next);
      setCurrent(""); setNext(""); setConfirm(""); setError(""); setSaved(true);
    } catch (changeError) { setError(errorText(changeError, "Your password could not be changed.")); }
    finally { setBusy(false); }
  };
  return <form className="profile-settings panel" onSubmit={(event) => void save(event)}>
    <div><strong>Change password</strong><p className="cf-muted">{PASSWORD_RULE}</p></div>
    <div className="profile-settings-fields">
      <label>Current password<input type="password" autoComplete="current-password" value={current} onChange={(event) => setCurrent(event.target.value)} required/></label>
      <label>New password<input type="password" autoComplete="new-password" value={next} onChange={(event) => setNext(event.target.value)} required/></label>
      <label>Confirm new password<input type="password" autoComplete="new-password" value={confirm} onChange={(event) => setConfirm(event.target.value)} required/></label>
    </div>
    {error && <p className="auth-error" role="alert">{error}</p>}
    {saved && <p className="profile-saved" role="status">Password changed.</p>}
    <div className="profile-settings-actions"><button className="primary" type="submit" disabled={busy}>{busy ? "Saving…" : "Change password"}</button></div>
  </form>;
}

function deviceLabel(agent: string | null): string {
  if (!agent) return "Unknown device";
  const browser = /Edg\//.test(agent) ? "Edge" : /Chrome\//.test(agent) ? "Chrome" : /Firefox\//.test(agent) ? "Firefox" : /Safari\//.test(agent) ? "Safari" : "Browser";
  const os = /Windows/.test(agent) ? "Windows" : /Mac OS X|Macintosh/.test(agent) ? "macOS" : /Android/.test(agent) ? "Android" : /iPhone|iPad/.test(agent) ? "iOS" : /Linux/.test(agent) ? "Linux" : "";
  return os ? `${browser} on ${os}` : browser;
}

function SessionsSection({ onLogout }: { onLogout: () => void | Promise<void> }) {
  const [sessions, setSessions] = useState<SessionInfo[]>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const load = useCallback(async () => {
    try { setSessions(await authApi.sessions()); setError(""); }
    catch (loadError) { setError(errorText(loadError, "Your sessions could not be loaded.")); setSessions((current) => current ?? []); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  const revoke = async (session: SessionInfo) => {
    setBusy(true);
    try {
      await authApi.revokeSession(session.family_id);
      if (session.current) { await onLogout(); return; }
      await load();
    } catch (revokeError) { setError(errorText(revokeError, "The session could not be signed out.")); }
    finally { setBusy(false); }
  };
  const logoutAll = async () => {
    if (!window.confirm("Sign out of Tradexa on every device, including this one?")) return;
    setBusy(true);
    try { await authApi.logoutAll(); } catch (logoutError) { setError(errorText(logoutError)); setBusy(false); return; }
    await onLogout();
  };
  return <section className="profile-settings panel">
    <div><strong>Security · signed-in devices</strong><p className="cf-muted">Sign out any device you don't recognise. Changing your password also signs out your other devices.</p></div>
    {error && <p className="auth-error" role="alert">{error}</p>}
    <div className="verification-table-wrap"><table className="verification-table">
      <thead><tr><th>Device</th><th>Signed in</th><th>Last active</th><th/></tr></thead>
      <tbody>{!sessions ? <tr><td colSpan={4}>Loading…</td></tr> : sessions.length === 0 ? <tr><td colSpan={4}>No active sessions.</td></tr>
        : sessions.map((session) => <tr key={session.family_id}>
          <td>{deviceLabel(session.user_agent)}{session.current && " (this device)"}<p className="cf-muted">{session.ip ?? "IP not recorded"}{session.persistent ? " · remembered" : ""}</p></td>
          <td>{formatDate(session.started_at)}</td><td>{formatDate(session.last_active_at)}</td>
          <td><button className="text-button" type="button" disabled={busy} onClick={() => void revoke(session)}>Sign out</button></td>
        </tr>)}</tbody>
    </table></div>
    <div className="profile-settings-actions"><button className="secondary" type="button" disabled={busy} onClick={() => void logoutAll()}>Log out of all devices</button></div>
  </section>;
}

function PreferencesSection() {
  const [items, setItems] = useState<NotificationPreference[]>();
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    notificationsApi.preferences().then(setItems).catch((loadError: unknown) => { setError(errorText(loadError, "Notification preferences could not be loaded.")); setItems([]); });
  }, []);
  const save = async () => {
    if (!items) return;
    setBusy(true); setSaved(false);
    try {
      setItems(await notificationsApi.setPreferences(Object.fromEntries(items.map((item) => [item.kind, item.email]))));
      setError(""); setSaved(true);
    } catch (saveError) { setError(errorText(saveError, "Preferences could not be saved.")); }
    finally { setBusy(false); }
  };
  return <section className="profile-settings panel">
    <div><strong>Notification preferences</strong><p className="cf-muted">In-app notifications are always on. Choose which ones are also sent by email.</p></div>
    {error && <p className="auth-error" role="alert">{error}</p>}
    {!items ? <p className="cf-muted">Loading…</p> : items.length === 0 ? <p className="cf-muted">No email notifications apply to your account.</p>
      : <div className="share-document-list">{items.map((item) => <label key={item.kind}><input type="checkbox" checked={item.email} onChange={() => { setSaved(false); setItems(items.map((other) => other.kind === item.kind ? { ...other, email: !other.email } : other)); }}/><span><strong>{item.label}</strong></span></label>)}</div>}
    {saved && <p className="profile-saved" role="status">Preferences saved.</p>}
    <div className="profile-settings-actions"><button className="primary" type="button" disabled={busy || !items?.length} onClick={() => void save()}>{busy ? "Saving…" : "Save preferences"}</button></div>
  </section>;
}
