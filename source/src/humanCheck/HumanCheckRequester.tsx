// Requester side of human document checking, used inside the existing Document Centers
// (Importer: Document Verification; C&F agent: Document Review). Choosing files, confirming
// the per-file fee, and following each file's request until the corrected file is released.

import { useCallback, useEffect, useMemo, useState } from "react";
import type { PaymentMethod } from "../api";
import { FilePreview, Pill } from "../clearanceUi";
import { downloadBlob, errorText, formatDate, formatMoney, formatSize, startPolling } from "../tradeApi";
import {
  HUMAN_CHECK_TONES, humanCheckApi,
  type HumanCheckConfig, type HumanCheckRequest, type Quote,
} from "../humanCheckApi";

const PAYMENT_METHODS: PaymentMethod[] = ["bKash", "Nagad", "Debit/Credit card"];
const OPEN: HumanCheckRequest["status"][] = ["SUBMITTED", "AWAITING_ASSIGNMENT", "ASSIGNED", "UNDER_REVIEW", "SUBMITTED_TO_ADMIN", "REVISION_REQUIRED"];

export type CheckableDocument = { id: string; versionId: string; label: string; filename: string; size: number; version: number };
export type CheckMethod = "AI" | "HUMAN";

/** Load the fee configuration once per page. */
export function useHumanCheckConfig() {
  const [config, setConfig] = useState<HumanCheckConfig>();
  const [error, setError] = useState("");
  useEffect(() => {
    humanCheckApi.config().then(setConfig).catch((loadError: unknown) => setError(errorText(loadError, "Human checking is unavailable right now.")));
  }, []);
  return { config, error };
}

/** The requester's human check requests (optionally for one import request), refreshed periodically. */
export function useMyHumanChecks(importRequestId?: string) {
  const [requests, setRequests] = useState<HumanCheckRequest[]>();
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try { setRequests(await humanCheckApi.mine(importRequestId)); setError(""); }
    catch (loadError) { setError(errorText(loadError, "Your human check requests could not be loaded.")); }
  }, [importRequestId]);
  useEffect(() => { setRequests(undefined); void load(); return startPolling(() => void load()); }, [load]);
  return { requests, error, reload: load };
}

/** AI Check / Human Check choice. AI Check stays the default and keeps its existing controls. */
export function CheckMethodChoice({ value, onChange, fee, currency, aiNote }: { value: CheckMethod; onChange: (value: CheckMethod) => void; fee?: number; currency?: string; aiNote?: string }) {
  return <section className="panel hc-choice" aria-labelledby="check-method-title">
    <div><h2 id="check-method-title">How should your documents be checked?</h2><p className="cf-muted">Choose one for the files you send. Human checking is never started automatically.</p></div>
    <div className="hc-choice-options" role="radiogroup" aria-label="Check method">
      <label className={`hc-choice-option ${value === "AI" ? "selected" : ""}`}>
        <input type="radio" name="check-method" value="AI" checked={value === "AI"} onChange={() => onChange("AI")}/>
        <span><strong>AI Check</strong><small>{aiNote ?? "Tradexa's AI document verification, as before."}</small></span>
      </label>
      <label className={`hc-choice-option ${value === "HUMAN" ? "selected" : ""}`}>
        <input type="radio" name="check-method" value="HUMAN" checked={value === "HUMAN"} onChange={() => onChange("HUMAN")}/>
        <span><strong>Human Check</strong><small>Manual checking and correction by a C&amp;F professional, managed by the Tradexa administrator.</small>
          <em className="hc-fee">Human Checking Fee: {fee !== undefined ? formatMoney(fee, currency) : "৳1,250"} per file</em></span>
      </label>
    </div>
  </section>;
}

/** Pick files, see the total, confirm the fee, pay, submit. */
export function HumanCheckRequestForm({ documents, requests, config, onSubmitted, intro }: {
  documents: CheckableDocument[]; requests: HumanCheckRequest[] | undefined; config: HumanCheckConfig | undefined;
  onSubmitted: () => void; intro?: string;
}) {
  const [selected, setSelected] = useState<string[]>([]);
  const [quote, setQuote] = useState<Quote>();
  const [method, setMethod] = useState<PaymentMethod>("bKash");
  const [agreed, setAgreed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [key, setKey] = useState(() => crypto.randomUUID());

  // A file whose current version already has an open request can't be sent again.
  const openVersions = useMemo(() => new Map((requests ?? []).filter((r) => OPEN.includes(r.status)).map((r) => [r.document_version_id, r])), [requests]);
  const available = documents.filter((doc) => !openVersions.has(doc.versionId));
  useEffect(() => { setSelected((current) => current.filter((id) => available.some((doc) => doc.id === id))); }, [documents, requests]); // eslint-disable-line react-hooks/exhaustive-deps

  const fee = config?.fee_per_file ?? 0;
  const currency = config?.currency ?? "BDT";
  const total = fee * selected.length;
  const toggle = (id: string) => setSelected((current) => current.includes(id) ? current.filter((item) => item !== id) : [...current, id]);

  const review = async () => {
    setBusy(true); setError(""); setNotice("");
    try {
      setQuote(await humanCheckApi.quote(selected));
      setAgreed(false);
      setKey(crypto.randomUUID());
    } catch (quoteError) { setError(errorText(quoteError, "The fee could not be calculated.")); }
    finally { setBusy(false); }
  };
  const submit = async () => {
    if (!quote) return;
    setBusy(true); setError("");
    try {
      const result = await humanCheckApi.submit({ document_ids: quote.lines.map((line) => line.document_id), method, expected_total: quote.total }, key);
      setQuote(undefined);
      setSelected([]);
      const count = result.requests.length;
      setNotice(result.payment_status === "SUCCEEDED"
        ? `Your human check request${count === 1 ? " has" : "s have"} been sent to the Administrator (${result.reference}: ${count} file${count === 1 ? "" : "s"}, ${formatMoney(result.total, result.currency)}${result.payment_is_test ? ", test payment, no money moved" : ""}). Follow the status below.`
        : `Your request ${result.reference} was created. It is sent to the Administrator once the payment is confirmed.`);
      onSubmitted();
    } catch (submitError) {
      setError(errorText(submitError, "The request could not be submitted."));
      setKey(crypto.randomUUID());
      onSubmitted();
    } finally { setBusy(false); }
  };

  return <section className="panel hc-request" aria-labelledby="human-check-title">
    <div className="verification-results-head"><div><h2 id="human-check-title">Request human checking</h2>
      <p>{intro ?? "Select the files a C&F professional should check and correct."} The fee is {formatMoney(fee, currency)} per file; each file gets its own request and status.</p></div></div>
    {notice && <div className="verification-notice" role="status">{notice}</div>}
    {error && !quote && <div className="verification-alert" role="alert">{error}</div>}
    {documents.length === 0 ? <p className="verification-empty">Upload a document first; it can then be sent for human checking.</p> : <>
      <ul className="hc-file-list">{documents.map((doc) => {
        const open = openVersions.get(doc.versionId);
        return <li key={doc.id} className={open ? "disabled" : ""}>
          <label><input type="checkbox" checked={selected.includes(doc.id)} disabled={Boolean(open) || busy} onChange={() => toggle(doc.id)}/>
            <span><strong>{doc.label}</strong><small>{doc.filename} · v{doc.version} · {formatSize(doc.size)}</small></span></label>
          {open ? <Pill tone={HUMAN_CHECK_TONES[open.status]}>{open.reference}: {open.status_label}</Pill> : <span className="hc-line-fee">{formatMoney(fee, currency)}</span>}
        </li>;
      })}</ul>
      <div className="hc-total"><span>{selected.length} file{selected.length === 1 ? "" : "s"} selected × {formatMoney(fee, currency)}</span><strong>Total: {formatMoney(total, currency)}</strong></div>
      <div className="modal-actions"><button className="primary" disabled={busy || selected.length === 0 || !config} onClick={() => void review()}>{busy && !quote ? "Calculating…" : "Review and confirm"}</button></div>
    </>}

    {quote && <div className="modal-backdrop" onClick={() => !busy && setQuote(undefined)}><section className="modal" role="dialog" aria-modal="true" aria-labelledby="hc-confirm-title" onClick={(event) => event.stopPropagation()}>
      <div className="modal-top"><div><span className="kicker">HUMAN CHECK</span><h2 id="hc-confirm-title">Confirm human checking</h2><p>Each file is checked by a C&amp;F professional chosen by the Tradexa administrator. The corrected file reaches you after the administrator approves it.</p></div><button aria-label="Close" disabled={busy} onClick={() => setQuote(undefined)}>×</button></div>
      <div className="verification-table-wrap"><table className="verification-table"><thead><tr><th>File</th><th>Order</th><th>Fee</th></tr></thead>
        <tbody>{quote.lines.map((line) => <tr key={line.document_id}><td><strong>{line.document_label}</strong><p className="cf-muted">{line.filename}</p></td><td>{line.import_request_reference ?? "—"}</td><td>{formatMoney(line.fee, quote.currency)}</td></tr>)}</tbody>
        <tfoot><tr><td colSpan={2}><strong>Total ({quote.file_count} file{quote.file_count === 1 ? "" : "s"} × {formatMoney(quote.fee_per_file, quote.currency)})</strong></td><td><strong>{formatMoney(quote.total, quote.currency)}</strong></td></tr></tfoot>
      </table></div>
      {quote.payment_test_mode && <p className="cf-pending-note" role="note">Payments are in test mode on this server: the payment is recorded as a test and no money is collected.</p>}
      <label className="verification-type">Pay with<select value={method} onChange={(event) => setMethod(event.target.value as PaymentMethod)} disabled={busy}>{PAYMENT_METHODS.map((item) => <option key={item}>{item}</option>)}</select></label>
      <label className="cf-confirm"><input type="checkbox" checked={agreed} onChange={(event) => setAgreed(event.target.checked)} disabled={busy}/>I choose Human Check and agree to the fee of {formatMoney(quote.total, quote.currency)}.</label>
      {error && <p className="verification-alert" role="alert">{error}</p>}
      <div className="modal-actions"><button className="secondary" onClick={() => setQuote(undefined)} disabled={busy}>Cancel</button>
        <button className="primary" onClick={() => void submit()} disabled={busy || !agreed}>{busy ? "Submitting…" : `Pay ${formatMoney(quote.total, quote.currency)} and submit`}</button></div>
    </section></div>}
  </section>;
}

/** The requester's requests: status, history, original and (once completed) corrected file. */
export function HumanCheckRequestList({ requests, error, title = "Human check requests" }: { requests: HumanCheckRequest[] | undefined; error?: string; title?: string }) {
  const [open, setOpen] = useState<string>();
  const [preview, setPreview] = useState<{ file: Blob; name: string }>();
  const [actionError, setActionError] = useState("");
  if (!requests?.length && !error) return null;
  const fetchFile = async (request: HumanCheckRequest, kind: "original" | "corrected", action: "preview" | "download") => {
    setActionError("");
    try {
      const file = kind === "original" ? await humanCheckApi.original(request.id) : await humanCheckApi.corrected(request.id);
      const name = kind === "original" ? request.filename : request.corrected_file?.filename ?? "corrected";
      if (action === "preview") setPreview({ file, name }); else downloadBlob(file, name);
    } catch (fileError) { setActionError(errorText(fileError, "The file could not be opened.")); }
  };
  return <section className="panel hc-list" aria-labelledby="hc-list-title">
    <div className="verification-results-head"><div><h2 id="hc-list-title">{title}</h2><p>Each file has its own request. The corrected file appears here after the administrator approves it; your original stays available.</p></div></div>
    {(error || actionError) && <div className="verification-alert" role="alert">{error || actionError}</div>}
    {requests && <div className="verification-table-wrap"><table className="verification-table">
      <thead><tr><th>Request</th><th>File</th><th>Submitted</th><th>Fee</th><th>Status</th><th>Files</th></tr></thead>
      <tbody>{requests.flatMap((request) => {
        const row = <tr key={request.id}>
          <td><strong>{request.reference}</strong><p className="cf-muted">{request.import_request_reference ?? "—"}</p></td>
          <td><strong>{request.document_label}</strong><p className="cf-muted">{request.filename}</p></td>
          <td>{formatDate(request.submitted_at)}</td>
          <td>{formatMoney(request.fee, request.currency)}<p className="cf-muted">{request.payment_status === "SUCCEEDED" ? (request.payment_is_test ? "Test payment" : "Paid") : request.payment_status === "FAILED" ? "Payment failed" : "Payment pending"}</p></td>
          <td><Pill tone={HUMAN_CHECK_TONES[request.status]}>{request.status_label}</Pill></td>
          <td><div className="verification-row-actions">
            <button className="text-button" onClick={() => void fetchFile(request, "original", "preview")}>Original</button>
            {request.corrected_file && <>
              <button className="text-button" onClick={() => void fetchFile(request, "corrected", "preview")}>Preview corrected</button>
              <button className="text-button" onClick={() => void fetchFile(request, "corrected", "download")}>Download corrected</button>
            </>}
            <button className="text-button" onClick={() => setOpen(open === request.id ? undefined : request.id)}>{open === request.id ? "Hide history" : "History"}</button>
          </div></td>
        </tr>;
        if (open !== request.id) return [row];
        return [row, <tr key={`${request.id}-history`} className="verification-history-row"><td colSpan={6}><ol className="hc-timeline">{request.events.map((event, index) => <li key={`${event.created_at}-${index}`}><Pill tone={HUMAN_CHECK_TONES[event.status]}>{event.status_label}</Pill><span>{formatDate(event.created_at)}</span>{event.note && <p>{event.note}</p>}</li>)}</ol></td></tr>];
      })}</tbody>
    </table></div>}
    {preview && <FilePreview file={preview.file} name={preview.name} onClose={() => setPreview(undefined)}/>}
  </section>;
}
