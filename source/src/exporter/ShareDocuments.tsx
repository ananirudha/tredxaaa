// "Share Documents" section used in both Document Centers (importer and exporter): share one
// of your own documents with the other party of an order, see what was shared with you and
// what you shared, download received files and revoke your shares. A share points at one
// stored version; no file is copied.

import { useCallback, useEffect, useState } from "react";
import { Badge } from "../ui";
import { Tabs } from "../admin/shared";
import { downloadBlob, errorText, formatDate, formatSize, startPolling } from "../tradeApi";
import { sharingApi, type Share, type ShareableDocument, type ShareTarget } from "./exporterApi";

export function Toast({ message, onDone }: { message: string; onDone: () => void }) {
  useEffect(() => { const timer = window.setTimeout(onDone, 4000); return () => window.clearTimeout(timer); }, [message, onDone]);
  return <div className="tx-toast" role="status" aria-live="polite">{message}</div>;
}

const STATUS_TONES: Record<string, string> = { SHARED: "blue", DOWNLOADED: "green", REVOKED: "slate", EXPIRED: "slate" };

/** `importRequestId` limits the section to one order; without it every order is listed. */
export function ShareDocuments({ importRequestId, onChanged }: { importRequestId?: string; onChanged?: () => void }) {
  const [tab, setTab] = useState<"received" | "sent">("received");
  const [shares, setShares] = useState<Share[]>();
  const [targets, setTargets] = useState<ShareTarget[]>([]);
  const [error, setError] = useState("");
  const [toast, setToast] = useState("");
  const [busy, setBusy] = useState<string>();
  const [sharing, setSharing] = useState(false);

  const load = useCallback(async () => {
    try {
      const [list, available] = await Promise.all([sharingApi.list(undefined, importRequestId), sharingApi.targets()]);
      setShares(list);
      setTargets(importRequestId ? available.filter((target) => target.order.id === importRequestId) : available);
      setError("");
    } catch (loadError) {
      setError(errorText(loadError, "Shared documents could not be loaded."));
      setShares((current) => current ?? []);
    }
  }, [importRequestId]);
  useEffect(() => { void load(); return startPolling(() => void load(), 60_000); }, [load]);

  const received = (shares ?? []).filter((share) => share.direction === "RECEIVED");
  const sent = (shares ?? []).filter((share) => share.direction === "SENT");
  const rows = tab === "received" ? received : sent;

  const download = async (share: Share) => {
    setBusy(share.id);
    try { downloadBlob(await sharingApi.download(share.id), share.filename); await load(); onChanged?.(); } catch (downloadError) { setError(errorText(downloadError, "The file could not be downloaded.")); } finally { setBusy(undefined); }
  };
  const revoke = async (share: Share) => {
    if (!window.confirm(`Stop sharing ${share.document_type} with ${share.recipient.company}? They will no longer be able to download it.`)) return;
    setBusy(share.id);
    try { await sharingApi.revoke(share.id); setToast("Access revoked."); await load(); onChanged?.(); } catch (revokeError) { setError(errorText(revokeError)); } finally { setBusy(undefined); }
  };

  return <section className="panel verification-results" aria-labelledby="share-documents-title">
    <div className="verification-results-head">
      <div><h2 id="share-documents-title">Share Documents</h2><p>Share documents with the parties of an order: importer, exporter or assigned C&amp;F agent. They get access to the stored version; nothing is copied, and you can revoke access at any time.</p></div>
      <button className="primary" disabled={targets.length === 0} title={targets.length === 0 ? "Sharing opens once an exporter is confirmed or a C&F agent has accepted an order." : undefined} onClick={() => setSharing(true)}>Share a document</button>
    </div>
    {error && <div className="verification-alert" role="alert">{error}</div>}
    <Tabs value={tab} onChange={setTab} options={[{ value: "received", label: "Received" }, { value: "sent", label: "Shared by me" }]} counts={{ received: received.length, sent: sent.length }}/>
    {!shares ? <p className="verification-empty" role="status">Loading shared documents…</p> : rows.length === 0
      ? <p className="verification-empty">No shared documents yet.</p>
      : <div className="verification-table-wrap"><table className="verification-table">
        <thead><tr><th>Document</th><th>{tab === "received" ? "Shared by" : "Shared with"}</th><th>Order</th><th>Status</th><th>Action</th></tr></thead>
        <tbody>{rows.map((share) => <tr key={share.id}>
          <td><div className="verification-file-cell"><div><strong>{share.document_type}</strong><p>{share.filename} · v{share.version} · {formatSize(share.size)} · {share.category_label}</p>{share.note && <small>“{share.note}”</small>}</div></div></td>
          <td>{tab === "received" ? share.sender.company : share.recipient.company}<p className="cf-muted">{tab === "received" ? share.sender.role : share.recipient.role} · {formatDate(share.shared_at)}</p></td>
          <td>{share.order.reference}{share.trade_request_reference ? <p className="cf-muted">{share.trade_request_reference}</p> : null}</td>
          <td><Badge tone={STATUS_TONES[share.status] ?? "blue"}>{share.status_label}</Badge>{share.download_count > 0 && <p className="cf-muted">Downloaded {share.download_count}×{share.last_downloaded_at ? ` · last ${formatDate(share.last_downloaded_at)}` : ""}</p>}{share.expires_at && share.status !== "REVOKED" && <p className="cf-muted">Expires {formatDate(share.expires_at)}</p>}</td>
          <td><div className="verification-row-actions">
            {share.can_download && <button className="text-button" disabled={busy === share.id} onClick={() => void download(share)}>Download</button>}
            {share.can_revoke && <button className="text-button" disabled={busy === share.id} onClick={() => void revoke(share)}>Revoke</button>}
          </div></td>
        </tr>)}</tbody>
      </table></div>}
    {sharing && <ShareModal targets={targets} onClose={() => setSharing(false)} onShared={async (count) => { setSharing(false); setToast(count > 1 ? `${count} Documents Shared Successfully` : "Document Shared Successfully"); setTab("sent"); await load(); onChanged?.(); }}/>}
    {toast && <Toast message={toast} onDone={() => setToast("")}/>}
  </section>;
}

function ShareModal({ targets, onClose, onShared }: { targets: ShareTarget[]; onClose: () => void; onShared: (count: number) => void | Promise<void> }) {
  const [orderId, setOrderId] = useState(targets[0]?.order.id ?? "");
  const [search, setSearch] = useState("");
  const [recipientId, setRecipientId] = useState("");
  const [documents, setDocuments] = useState<ShareableDocument[]>();
  const [chosen, setChosen] = useState<string[]>([]);
  const [note, setNote] = useState("");
  const [expires, setExpires] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const target = targets.find((item) => item.order.id === orderId);
  const parties = (target?.parties ?? []).filter((party) => party.company.toLowerCase().includes(search.trim().toLowerCase()));
  const recipient = target?.parties.find((party) => party.id === recipientId);

  useEffect(() => {
    if (!orderId) return;
    let active = true;
    setDocuments(undefined);
    setChosen([]);
    setRecipientId("");
    sharingApi.shareable(orderId)
      .then((list) => { if (active) setDocuments(list); })
      .catch((loadError: unknown) => { if (active) { setError(errorText(loadError, "Your documents could not be loaded.")); setDocuments([]); } });
    return () => { active = false; };
  }, [orderId]);

  const sharedWithRecipient = (item: ShareableDocument) => Boolean(recipientId) && item.shared_with.includes(recipientId);
  const selected = (documents ?? []).filter((item) => chosen.includes(item.version_id));
  const toggle = (item: ShareableDocument) => setChosen((current) => current.includes(item.version_id) ? current.filter((id) => id !== item.version_id) : [...current, item.version_id]);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!target || !recipient) { setError("Choose who receives the documents."); return; }
    if (selected.length === 0) { setError("Choose at least one document."); return; }
    setBusy(true);
    setError("");
    // Nothing is shared until Submit: each document becomes one share record on the server.
    const failures: string[] = [];
    let done = 0;
    for (const item of selected) {
      try {
        const body = { recipient_id: recipient.id, note: note.trim() || undefined, expires_in_days: expires ? Number(expires) : undefined };
        if (item.source === "CLEARANCE") await sharingApi.shareClearance(item.document_id, body);
        else await sharingApi.share(item.document_id, { ...body, version_id: item.version_id });
        done += 1;
      } catch (shareError) {
        failures.push(`${item.label}: ${errorText(shareError)}`);
      }
    }
    if (failures.length === 0) { await onShared(done); return; }
    setError(`${done ? `${done} shared. ` : ""}Not shared: ${failures.join(" · ")}`);
    setChosen(selected.filter((item) => failures.some((f) => f.startsWith(`${item.label}:`))).map((item) => item.version_id));
    setBusy(false);
  };

  return <div className="modal-backdrop" onClick={onClose}><form className="modal" role="dialog" aria-modal="true" aria-labelledby="share-modal-title" onClick={(event) => event.stopPropagation()} onSubmit={(event) => void submit(event)}>
    <div className="modal-top"><div><span className="kicker">SHARE DOCUMENTS</span><h2 id="share-modal-title">Share with a party of this order</h2><p>Only companies connected to the selected order can receive documents. Nothing is shared until you press Submit.</p></div><button type="button" aria-label="Close" onClick={onClose}>×</button></div>
    <label>Order / goods<select value={orderId} onChange={(event) => setOrderId(event.target.value)}>{targets.map((item) => <option key={item.order.id} value={item.order.id}>{item.order.reference} · {item.order.title}</option>)}</select></label>
    <label>Search connected party by business name<input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Type a business name"/></label>
    <fieldset className="share-document-list" aria-label="Recipient">
      {parties.length === 0 ? <p className="cf-muted">No connected party matches “{search}”.</p>
        : parties.map((party) => <label key={party.id}><input type="radio" name="share-recipient" checked={recipientId === party.id} onChange={() => { setRecipientId(party.id); setChosen([]); }}/><span><strong>{party.company}</strong><small>{party.role}</small></span></label>)}
    </fieldset>
    <fieldset className="share-document-list" aria-label="Documents" disabled={!recipient}>
      {!documents ? <p className="cf-muted">Loading your documents…</p> : documents.length === 0 ? <p className="cf-muted">No documents uploaded yet.</p>
        : documents.map((item) => <label key={item.version_id}><input type="checkbox" checked={chosen.includes(item.version_id)} disabled={sharedWithRecipient(item)} onChange={() => toggle(item)}/><span><strong>{item.label}</strong><small>{item.filename} · v{item.version} · {formatSize(item.size)} · {item.category_label}{sharedWithRecipient(item) ? " · already shared with this party" : ""}</small></span></label>)}
    </fieldset>
    {selected.length > 0 && <p className="cf-muted">Selected: {selected.map((item) => item.label).join(", ")}{recipient ? ` → ${recipient.company}` : ""}</p>}
    <div className="form-row">
      <label>Note (optional)<input value={note} maxLength={500} onChange={(event) => setNote(event.target.value)} placeholder="e.g. Final signed copy"/></label>
      <label>Access expires<select value={expires} onChange={(event) => setExpires(event.target.value)}><option value="">Never</option><option value="7">After 7 days</option><option value="30">After 30 days</option><option value="90">After 90 days</option></select></label>
    </div>
    {error && <p className="auth-error" role="alert">{error}</p>}
    <div className="modal-actions"><button type="button" className="secondary" onClick={onClose}>Cancel</button><button className="primary" disabled={busy || !recipient || selected.length === 0}>{busy ? "Submitting…" : `Submit${selected.length > 1 ? ` (${selected.length})` : ""}`}</button></div>
  </form></div>;
}
