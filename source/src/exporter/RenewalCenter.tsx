// Annual Renewal and re-verification of business documents. Kept apart from the original
// registration (BusinessDashboard) and from trade documents: each renewal is its own versioned
// submission that an administrator approves before the expiry date changes.

import { useCallback, useEffect, useState } from "react";
import { type PaymentMethod } from "../api";
import { downloadBlob, errorText, formatDate, formatMoney, formatSize } from "../tradeApi";
import { renewalsApi, type BusinessDocument, type RenewalOverview, type Submission } from "./exporterApi";
import { Toast } from "./ShareDocuments";

const METHODS: PaymentMethod[] = ["bKash", "Nagad", "Debit/Credit card"];
const ACCEPT = ".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png";
const TONES: Record<string, string> = {
  ACTIVE: "green", RENEWED: "green", EXPIRING_SOON: "amber", EXPIRED: "red", REJECTED: "red",
  RENEWAL_SUBMITTED: "blue", UNDER_REVIEW: "blue", NOT_RECORDED: "slate", NO_EXPIRY: "slate",
  REQUESTED: "amber", DRAFT: "slate", SUBMITTED: "blue", APPROVED: "green",
};

function Head({ eyebrow, title, sub }: { eyebrow: string; title: string; sub: string }) {
  return <div className="tx-page-head"><span>{eyebrow}</span><h1>{title}</h1><p>{sub}</p></div>;
}

export function RenewalCenter() {
  const [data, setData] = useState<RenewalOverview>();
  const [error, setError] = useState("");
  const [toast, setToast] = useState("");
  const [starting, setStarting] = useState<BusinessDocument>();
  const load = useCallback(async () => {
    try { setData(await renewalsApi.overview()); setError(""); } catch (loadError) { setError(errorText(loadError, "Your business documents could not be loaded.")); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  const open = (data?.submissions ?? []).filter((s) => !["APPROVED", "REJECTED"].includes(s.status));
  const past = (data?.submissions ?? []).filter((s) => ["APPROVED", "REJECTED"].includes(s.status));
  return <div className="tx-page">
    <Head eyebrow="ANNUAL RENEWAL" title="Renew business documents" sub="Renew expiring licences and answer re-verification requests. Your original registration stays on file; a renewal changes the expiry date only after Tradexa approves it."/>
    {error && <p className="tx-error" role="alert">{error}</p>}
    {!data && !error && <p className="tx-renew-status">Loading…</p>}
    {data && <div className="tx-renew-layout">
      <section className="tx-card">
        <h3>Business documents{data.company ? ` · ${data.company}` : ""}</h3>
        {!data.business_verified && <p className="tx-renew-status">Renewals open once your business registration is approved.</p>}
        <div className="verification-table-wrap"><table className="verification-table">
          <thead><tr><th>Document</th><th>Validity</th><th>Status</th><th/></tr></thead>
          <tbody>{data.documents.map((document) => <tr key={document.kind}>
            <td><strong>{document.label}</strong>{document.document_number && <p className="cf-muted">No. {document.document_number}</p>}</td>
            <td>{document.expiry_date ? <>Expires {document.expiry_date}{document.days_remaining !== null && <p className="cf-muted">{document.days_remaining >= 0 ? `${document.days_remaining} day${document.days_remaining === 1 ? "" : "s"} left` : `Expired ${-document.days_remaining} day${document.days_remaining === -1 ? "" : "s"} ago`}</p>}</> : document.issue_date ? `Issued ${document.issue_date}` : "—"}</td>
            <td><span className={`badge ${TONES[document.status] ?? "blue"}`}><span className="badge-dot"/>{document.status_label}</span></td>
            <td>{document.renewable && !document.open_submission_id && data.business_verified && <button className="tx-secondary" onClick={() => setStarting(document)}>Start renewal</button>}</td>
          </tr>)}</tbody>
        </table></div>
        <div className="tx-notices">{data.reminder_days.map((days) => <span key={days}><b>{days} day{days === 1 ? "" : "s"} before expiry</b><p>A renewal reminder appears in your notifications.</p></span>)}<b>Expiry date</b><p>The document shows as Expired until a renewal is approved.</p></div>
      </section>
      <aside className="tx-card">
        <h3>Renewal fee</h3>
        <strong className="tx-fee">{formatMoney(data.fee, data.currency)} <small>/ renewal</small></strong>
        <p className="cf-muted">Re-verification requested by Tradexa has no fee.</p>
      </aside>
    </div>}
    {open.map((submission) => <SubmissionCard key={submission.id} submission={submission} onChanged={async (message) => { if (message) setToast(message); await load(); }} onError={setError}/>)}
    {past.length > 0 && <section className="tx-card">
      <h3>History</h3>
      <div className="verification-table-wrap"><table className="verification-table"><thead><tr><th>Submission</th><th>New validity</th><th>Status</th><th>Reviewed</th></tr></thead>
        <tbody>{past.map((s) => <tr key={s.id}><td><strong>{s.label}</strong><p className="cf-muted">{s.purpose_label} · submitted {formatDate(s.submitted_at)}</p></td><td>{s.expiry_date ? `${s.issue_date ?? "—"} → ${s.expiry_date}` : "—"}{s.previous_expiry_date && <p className="cf-muted">Previously {s.previous_expiry_date}</p>}</td><td><span className={`badge ${TONES[s.status] ?? "blue"}`}><span className="badge-dot"/>{s.status_label}</span>{s.review_note && <p className="cf-muted">{s.review_note}</p>}</td><td>{formatDate(s.reviewed_at)}</td></tr>)}</tbody>
      </table></div>
    </section>}
    {starting && <StartModal document={starting} onClose={() => setStarting(undefined)} onStarted={async () => { setStarting(undefined); setToast("Renewal started. Upload the renewed document next."); await load(); }}/>}
    {toast && <Toast message={toast} onDone={() => setToast("")}/>}
  </div>;
}

function StartModal({ document, onClose, onStarted }: { document: BusinessDocument; onClose: () => void; onStarted: () => void | Promise<void> }) {
  const [number, setNumber] = useState(document.document_number ?? "");
  const [issue, setIssue] = useState(document.expiry_date ?? "");
  const [expiry, setExpiry] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!issue || !expiry) { setError("Enter the issue and expiry dates of the renewed document."); return; }
    if (expiry <= issue) { setError("The expiry date must be after the issue date."); return; }
    setBusy(true);
    try { await renewalsApi.start({ document_kind: document.kind as "LICENCE" | "TRADE_LICENCE", document_number: number.trim(), issue_date: issue, expiry_date: expiry }); await onStarted(); }
    catch (startError) { setError(errorText(startError, "The renewal could not be started.")); setBusy(false); }
  };
  return <div className="modal-backdrop" onClick={onClose}><form className="modal" role="dialog" aria-modal="true" aria-labelledby="renewal-start-title" onClick={(event) => event.stopPropagation()} onSubmit={(event) => void submit(event)} noValidate>
    <div className="modal-top"><div><span className="kicker">ANNUAL RENEWAL</span><h2 id="renewal-start-title">Renew {document.label}</h2><p>Enter the details printed on the renewed document.</p></div><button type="button" aria-label="Close" onClick={onClose}>×</button></div>
    <label>Document number<input value={number} maxLength={64} onChange={(event) => setNumber(event.target.value)}/></label>
    <div className="form-row"><label>Issue date<input type="date" value={issue} onChange={(event) => setIssue(event.target.value)}/></label><label>New expiry date<input type="date" value={expiry} onChange={(event) => setExpiry(event.target.value)}/></label></div>
    {error && <p className="auth-error" role="alert">{error}</p>}
    <div className="modal-actions"><button type="button" className="secondary" onClick={onClose}>Cancel</button><button className="primary" disabled={busy}>{busy ? "Starting…" : "Start renewal"}</button></div>
  </form></div>;
}

function SubmissionCard({ submission, onChanged, onError }: { submission: Submission; onChanged: (message?: string) => void | Promise<void>; onError: (message: string) => void }) {
  const [method, setMethod] = useState<PaymentMethod>("bKash");
  const [progress, setProgress] = useState<number>();
  const [busy, setBusy] = useState(false);
  const [paymentKey, setPaymentKey] = useState<string>();
  const run = async (action: () => Promise<unknown>, message: string) => {
    setBusy(true);
    try { await action(); await onChanged(message); } catch (actionError) { onError(errorText(actionError)); } finally { setBusy(false); }
  };
  const upload = (file: File | undefined) => {
    if (!file) return;
    if (!/\.(pdf|jpe?g|png)$/i.test(file.name)) { onError("Choose a PDF, JPG or PNG file."); return; }
    setProgress(0);
    void run(() => renewalsApi.upload(submission.id, file, (fraction) => setProgress(Math.round(fraction * 100))).finally(() => setProgress(undefined)), `${submission.label} uploaded.`);
  };
  const pay = () => {
    const key = paymentKey ?? crypto.randomUUID();
    setPaymentKey(key);
    void run(async () => {
      const payment = await renewalsApi.pay(submission.id, method, false, key);
      setPaymentKey(undefined);
      if (payment.status !== "SUCCEEDED") throw new Error(payment.failure_reason ?? "The payment didn't go through. Try again.");
    }, "Payment received.");
  };
  const failed = submission.payments.find((p) => p.status === "FAILED" && !submission.paid);
  return <section className="tx-card">
    <h3>{submission.purpose_label}: {submission.label} <span className={`badge ${TONES[submission.status] ?? "blue"}`}><span className="badge-dot"/>{submission.status_label}</span></h3>
    {submission.reason && <p className="tx-renew-status">Requested by Tradexa: {submission.reason}</p>}
    {submission.expiry_date && <p className="cf-muted">New validity {submission.issue_date} → {submission.expiry_date}{submission.document_number ? ` · No. ${submission.document_number}` : ""}{submission.previous_expiry_date ? ` · currently expires ${submission.previous_expiry_date}` : ""}</p>}
    <div className="tx-notices">
      <b>1. Upload the document</b>
      <p>{submission.file ? `${submission.file.filename} · ${formatSize(submission.file.size)} · uploaded ${formatDate(submission.file.uploaded_at)}` : "No documents uploaded yet."}</p>
      {submission.file && <button className="tx-secondary" type="button" onClick={() => void renewalsApi.file(submission.id).then((blob) => downloadBlob(blob, submission.file!.filename)).catch((e: unknown) => onError(errorText(e)))}>Download</button>}
      {submission.can_edit && <label className="tx-secondary">{progress !== undefined ? `Uploading ${progress}%` : submission.file ? "Replace file" : "Choose file"}<input type="file" accept={ACCEPT} hidden disabled={busy} onChange={(event) => { upload(event.currentTarget.files?.[0]); event.currentTarget.value = ""; }}/></label>}
      {submission.fee > 0 && <>
        <b>2. Pay the renewal fee · {formatMoney(submission.fee, submission.currency)}</b>
        {submission.paid ? <p>Paid.</p> : <>
          {failed && <p className="tx-error">{failed.failure_reason ?? "The last payment attempt failed."}</p>}
          <label>Payment method<select value={method} onChange={(event) => setMethod(event.target.value as PaymentMethod)}>{METHODS.map((m) => <option key={m}>{m}</option>)}</select></label>
          <button className="tx-primary" type="button" disabled={busy || !submission.can_pay} onClick={pay}>{busy ? "Processing…" : `Pay ${formatMoney(submission.fee, submission.currency)}`}</button>
          {!submission.file && <p className="cf-muted">Upload the document first.</p>}
        </>}
      </>}
      <b>{submission.fee > 0 ? "3" : "2"}. Submit for review</b>
      {submission.status === "SUBMITTED" || submission.status === "UNDER_REVIEW"
        ? <div className="tx-renew-success"><b>{submission.status === "UNDER_REVIEW" ? "Under review" : "Submitted"}</b><p>Submitted {formatDate(submission.submitted_at)}. You will be notified when Tradexa decides.</p></div>
        : <button className="tx-primary" type="button" disabled={busy || !submission.can_submit} onClick={() => void run(() => renewalsApi.submit(submission.id), "Submitted for review.")}>Submit for review</button>}
    </div>
  </section>;
}
