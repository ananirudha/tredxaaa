// Renewal and re-verification review for administrators, plus the "request re-verification"
// dialog used from the user record. Separate from the registration queue: approving a renewal
// updates only the document's number and dates on the approved application.

import { useState } from "react";
import { FilePreview } from "../clearanceUi";
import { adminRenewalsApi, type AdminSubmission } from "../exporter/exporterApi";
import { Drawer, Pager, StatusPill, Tabs, errorOf, formatDateTime, taka, useAdminLoad } from "./shared";

type RenewalTab = "SUBMITTED" | "UNDER_REVIEW" | "REQUESTED" | "APPROVED" | "REJECTED";
const TABS: { value: RenewalTab; label: string }[] = [
  { value: "SUBMITTED", label: "Awaiting review" }, { value: "UNDER_REVIEW", label: "Under review" }, { value: "REQUESTED", label: "Requested by us" },
  { value: "APPROVED", label: "Approved" }, { value: "REJECTED", label: "Rejected" },
];

export function RenewalQueue({ initialSubmissionId }: { initialSubmissionId?: string }) {
  const [tab, setTab] = useState<RenewalTab>("SUBMITTED");
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<string | undefined>(initialSubmissionId);
  const { data, error, loading, reload } = useAdminLoad(() => adminRenewalsApi.list({ status: tab, page, size: 20 }), [tab, page]);
  return <>
    <div className="admin-toolbar"><Tabs value={tab} options={TABS} onChange={(value) => { setTab(value); setPage(1); }}/></div>
    {error && <div className="verification-alert" role="alert">{error}</div>}
    <section className="panel">
      {loading && !data ? <p className="verification-empty" role="status">Loading…</p> : data && data.items.length === 0 ? <p className="verification-empty">No renewals or re-verifications in this list.</p> : data && <>
        <div className="verification-table-wrap"><table className="verification-table admin-table">
          <thead><tr><th>Business</th><th>Document</th><th>Purpose</th><th>New validity</th><th>Fee</th><th>Submitted</th><th>Status</th></tr></thead>
          <tbody>{data.items.map((row) => <tr key={row.id} className="admin-clickable" onClick={() => setSelected(row.id)}>
            <td><strong>{row.company}</strong><p className="cf-muted">{row.account_type}</p></td>
            <td>{row.label}{row.document_number && <p className="cf-muted">No. {row.document_number}</p>}</td>
            <td>{row.purpose_label}</td>
            <td>{row.expiry_date ? `${row.issue_date ?? "—"} → ${row.expiry_date}` : "—"}{row.previous_expiry_date && <p className="cf-muted">Was {row.previous_expiry_date}</p>}</td>
            <td>{row.fee ? `${taka(row.fee)}${row.paid ? " · paid" : " · unpaid"}` : "No fee"}</td>
            <td>{formatDateTime(row.submitted_at)}</td>
            <td><StatusPill status={row.status}/></td>
          </tr>)}</tbody>
        </table></div>
        <Pager page={data.page} size={data.size} total={data.total} onPage={setPage}/>
      </>}
    </section>
    {selected && <SubmissionDrawer id={selected} onClose={() => setSelected(undefined)} onDecided={() => void reload()}/>}
  </>;
}

function SubmissionDrawer({ id, onClose, onDecided }: { id: string; onClose: () => void; onDecided: () => void }) {
  const { data, setData, error } = useAdminLoad(() => adminRenewalsApi.get(id), [id]);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState("");
  const [preview, setPreview] = useState<{ file: Blob; name: string }>();
  const act = async (action: () => Promise<AdminSubmission>) => {
    setBusy(true); setActionError("");
    try { setData(await action()); onDecided(); } catch (actionFailure) { setActionError(errorOf(actionFailure)); } finally { setBusy(false); }
  };
  const open = data && (data.status === "SUBMITTED" || data.status === "UNDER_REVIEW");
  return <Drawer title={data ? `${data.label} · ${data.company}` : "Submission"} kicker={data?.purpose_label.toUpperCase() ?? "SUBMISSION"} onClose={onClose}>
    {(error || actionError) && <div className="verification-alert" role="alert">{error || actionError}</div>}
    {!data ? <p className="cf-muted">Loading…</p> : <>
      <dl className="admin-kv">
        <div><dt>Status</dt><dd><StatusPill status={data.status}/> {data.status_label}</dd></div>
        <div><dt>Account type</dt><dd>{data.account_type}</dd></div>
        {data.reason && <div><dt>Requested because</dt><dd>{data.reason}</dd></div>}
        <div><dt>Document number</dt><dd>{data.document_number ?? "—"}</dd></div>
        <div><dt>New issue date</dt><dd>{data.issue_date ?? "—"}</dd></div>
        <div><dt>New expiry date</dt><dd>{data.expiry_date ?? "—"}</dd></div>
        <div><dt>Current expiry</dt><dd>{data.previous_expiry_date ?? "—"}</dd></div>
        <div><dt>Fee</dt><dd>{data.fee ? `${taka(data.fee)} · ${data.paid ? "paid" : "unpaid"}` : "No fee"}</dd></div>
        <div><dt>Submitted</dt><dd>{formatDateTime(data.submitted_at)}</dd></div>
        {data.reviewed_at && <div><dt>Reviewed</dt><dd>{formatDateTime(data.reviewed_at)}{data.review_note ? ` · ${data.review_note}` : ""}</dd></div>}
      </dl>
      {data.file ? <button className="secondary" onClick={() => void adminRenewalsApi.file(data.id).then((file) => setPreview({ file, name: data.file!.filename })).catch((e: unknown) => setActionError(errorOf(e)))}>Open {data.file.filename}</button> : <p className="cf-muted">No document uploaded yet.</p>}
      {open && <>
        <label>Note to the business (required to reject)<textarea rows={3} maxLength={1000} value={note} onChange={(event) => setNote(event.target.value)}/></label>
        <div className="admin-actions">
          {data.status === "SUBMITTED" && <button className="secondary" disabled={busy} onClick={() => void act(() => adminRenewalsApi.startReview(data.id))}>Start review</button>}
          <button className="primary" disabled={busy} onClick={() => void act(() => adminRenewalsApi.approve(data.id, note.trim()))}>Approve</button>
          <button className="primary danger" disabled={busy || note.trim().length < 3} onClick={() => void act(() => adminRenewalsApi.reject(data.id, note.trim()))}>Reject</button>
        </div>
      </>}
    </>}
    {preview && <FilePreview file={preview.file} name={preview.name} onClose={() => setPreview(undefined)}/>}
  </Drawer>;
}

const REVERIFY_KINDS = [["LICENCE", "Import/Export licence (IRC/ERC)"], ["TRADE_LICENCE", "Trade licence"], ["ETIN", "e-TIN certificate"], ["BIN", "BIN / VAT certificate"]] as const;

export function ReverificationDialog({ userId, company, onClose, onDone }: { userId: string; company: string; onClose: () => void; onDone: (message: string) => void }) {
  const [kind, setKind] = useState<string>("LICENCE");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (reason.trim().length < 10) { setError("Explain what you need, in at least 10 characters."); return; }
    setBusy(true);
    try { await adminRenewalsApi.requestReverification(userId, kind, reason.trim()); onDone(`Re-verification requested from ${company}.`); } catch (requestError) { setError(errorOf(requestError)); setBusy(false); }
  };
  return <div className="modal-backdrop" onClick={onClose}><form className="modal" role="dialog" aria-modal="true" aria-label="Request re-verification" onClick={(event) => event.stopPropagation()} onSubmit={(event) => void submit(event)}>
    <div className="modal-top"><div><span className="kicker">RE-VERIFICATION</span><h2>Ask {company} for one document</h2><p>The business stays verified; only the requested document is reviewed again.</p></div><button type="button" aria-label="Close" onClick={onClose}>×</button></div>
    <label>Document<select value={kind} onChange={(event) => setKind(event.target.value)}>{REVERIFY_KINDS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
    <label>Reason shown to the business<textarea rows={4} maxLength={1000} value={reason} onChange={(event) => setReason(event.target.value)} required/></label>
    {error && <p className="auth-error" role="alert">{error}</p>}
    <div className="modal-actions"><button type="button" className="secondary" onClick={onClose}>Cancel</button><button className="primary" disabled={busy}>{busy ? "Sending…" : "Request document"}</button></div>
  </form></div>;
}
