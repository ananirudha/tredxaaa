import { useEffect, useState } from "react";
import { aiApi, type AiStatus } from "../lib/ai";
import { errorMessage } from "../lib/api";
import { formatDate } from "../lib/shipments";

export function AiConsentModal({ status, onClose, onDone }: { status: AiStatus; onClose: () => void; onDone: () => void }) {
  const [agreed, setAgreed] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const submit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSaving(true);
    setError("");
    try {
      await aiApi.grant(status.policy_version);
      onDone();
    } catch (grantError) {
      setError(errorMessage(grantError, "AI reading could not be turned on."));
    } finally {
      setSaving(false);
    }
  };
  return <div className="modal-backdrop" onClick={onClose}><form className="modal" onClick={(e) => e.stopPropagation()} onSubmit={submit}>
    <div className="modal-top"><div><span className="kicker">AI DOCUMENT READING</span><h2>Turn on AI reading</h2></div><button type="button" onClick={onClose}>×</button></div>
    <p className="consent-text">{status.policy_text}</p>
    <label className="consent-check"><input type="checkbox" checked={agreed} onChange={(e) => setAgreed(e.target.checked)}/><span>I agree, for my company, that uploaded documents are sent to {status.provider} for reading.</span></label>
    {error && <p className="auth-error" role="alert">{error}</p>}
    <div className="modal-actions"><button type="button" className="secondary" onClick={onClose}>Cancel</button><button className="primary" type="submit" disabled={!agreed || saving}>{saving ? "Turning on..." : "Turn on AI reading"}</button></div>
  </form></div>;
}

/** Owner-facing on/off control, used in Profile settings. */
export function AiSettingsPanel() {
  const [status, setStatus] = useState<AiStatus | null>(null);
  const [consenting, setConsenting] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const load = () => aiApi.status().then(setStatus).catch(() => setStatus(null));
  useEffect(() => { void load(); }, []);
  if (!status || !status.can_manage) return null;

  const withdraw = async () => {
    setBusy(true);
    setError("");
    try {
      setMessage((await aiApi.withdraw()).message);
      await load();
    } catch (withdrawError) {
      setError(errorMessage(withdrawError));
    } finally {
      setBusy(false);
    }
  };

  const on = status.consent?.current;
  return <section className="profile-settings panel profile-password ai-settings">
    <div className="profile-settings-photo"><div>
      <strong>AI document reading</strong>
      <p>{!status.configured
        ? "Not available on this Tradexa server yet. Nothing is sent to an AI provider."
        : on
          ? `On since ${formatDate(status.consent?.granted_at)}${status.consent?.granted_by ? `, turned on by ${status.consent.granted_by}` : ""}. Uploaded documents are sent to ${status.provider} to be read.`
          : status.consent
            ? "The terms have changed since AI reading was turned on. Please review and agree again."
            : `Off. Documents are stored privately and not sent to ${status.provider}.`}</p>
    </div></div>
    {error && <p className="auth-error" role="alert">{error}</p>}
    {message && <p className="profile-saved" role="status">{message}</p>}
    {status.configured && <div className="profile-settings-actions">
      {on
        ? <button type="button" className="secondary" disabled={busy} onClick={() => { void withdraw(); }}>{busy ? "Turning off..." : "Turn off AI reading"}</button>
        : <button type="button" className="primary" onClick={() => { setMessage(""); setConsenting(true); }}>Review and turn on</button>}
    </div>}
    {consenting && <AiConsentModal status={status} onClose={() => setConsenting(false)} onDone={() => { setConsenting(false); setMessage("AI reading is on."); void load(); }}/>}
  </section>;
}
