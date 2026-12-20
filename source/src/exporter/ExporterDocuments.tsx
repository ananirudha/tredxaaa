// Exporter Document Center: per confirmed order, Transaction and Shipment documents uploaded
// progressively (every version kept), documents the importer shared, an on-demand AI Check
// over whatever is uploaded so far, its run history, and the Share Documents section.

import { useCallback, useEffect, useMemo, useState } from "react";
import { Badge, Icon, PageTitle } from "../ui";
import { Tabs } from "../admin/shared";
import { downloadBlob, errorText, formatDate, formatSize, openBlob, startPolling } from "../tradeApi";
import { exporterApi, ISSUER_LABELS, type AiCheckRun, type CategoryCode, type DocumentIssuer, type ExporterDocument, type ExporterDocumentList, type Order } from "./exporterApi";
import { ShareDocuments, Toast } from "./ShareDocuments";
import { CheckMethodChoice, HumanCheckRequestForm, HumanCheckRequestList, useHumanCheckConfig, useMyHumanChecks, type CheckMethod, type CheckableDocument } from "../humanCheck/HumanCheckRequester";

const ACCEPT = ".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png";
const ALLOWED = /\.(pdf|jpe?g|png)$/i;
const STATUS_TONES: Record<string, string> = {
  UPLOADED: "blue", RECEIVED: "purple", PROCESSING: "blue", VERIFIED: "green", DISCREPANCY_FOUND: "red",
  PENDING_MANUAL_REVIEW: "amber", REJECTED: "red", RESUBMISSION_REQUIRED: "amber", CHECK_FAILED: "amber", NOT_UPLOADED: "slate",
};
const EMPTY_TAB: Record<CategoryCode, string> = {
  TRANSACTION: "No transaction documents uploaded yet.",
  SHIPMENT: "No shipment documents uploaded yet.",
};

type Focus = { id?: string; requestId?: string };

export function ExporterDocuments({ initialRequestId, go }: { initialRequestId?: string; go: (page: string, focus?: Focus) => void }) {
  const [orders, setOrders] = useState<Order[]>();
  const [orderId, setOrderId] = useState(initialRequestId ?? "");
  const [tab, setTab] = useState<CategoryCode>("TRANSACTION");
  const [list, setList] = useState<ExporterDocumentList>();
  const [runs, setRuns] = useState<AiCheckRun[]>([]);
  const [error, setError] = useState("");
  const [toast, setToast] = useState("");
  const [busy, setBusy] = useState(false);
  const [historyOpen, setHistoryOpen] = useState<string>();
  const [runOpen, setRunOpen] = useState<string>();
  const [checkMethod, setCheckMethod] = useState<CheckMethod>("AI");
  const humanCheckConfig = useHumanCheckConfig();
  const humanChecks = useMyHumanChecks(orderId || undefined);

  useEffect(() => {
    exporterApi.orders()
      .then((value) => { setOrders(value); setOrderId((current) => current && value.some((order) => order.id === current) ? current : value[0]?.id ?? ""); })
      .catch((loadError: unknown) => { setError(errorText(loadError, "Your orders could not be loaded.")); setOrders([]); });
  }, []);

  const load = useCallback(async () => {
    if (!orderId) return;
    try {
      const [documents, history] = await Promise.all([exporterApi.documents(orderId), exporterApi.aiCheckRuns(orderId)]);
      setList(documents);
      setRuns(history);
      setError("");
    } catch (loadError) {
      setError(errorText(loadError, "Documents could not be loaded."));
    }
  }, [orderId]);
  useEffect(() => { setList(undefined); setRuns([]); void load(); return startPolling(() => void load(), 60_000); }, [load]);

  // While a check runs, poll it until it finishes.
  const running = list?.running_run_id ?? runs.find((run) => run.status === "PROCESSING")?.id;
  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(() => {
      exporterApi.aiCheckRun(running).then((run) => { if (run.status !== "PROCESSING") { setRunOpen(run.id); void load(); } }).catch(() => undefined);
    }, 3000);
    return () => window.clearInterval(timer);
  }, [running, load]);

  const order = list?.order ?? orders?.find((item) => item.id === orderId);
  const closed = order?.status === "CANCELLED";
  const category = list?.categories.find((item) => item.code === tab);
  const documents = useMemo(() => (list?.documents ?? []).filter((document) => document.category === tab), [list, tab]);
  const counts = useMemo(() => ({
    TRANSACTION: (list?.documents ?? []).filter((document) => document.category === "TRANSACTION").length,
    SHIPMENT: (list?.documents ?? []).filter((document) => document.category === "SHIPMENT").length,
  }), [list]);

  const run = async (action: () => Promise<unknown>, done?: string) => {
    setBusy(true);
    try { await action(); if (done) setToast(done); await load(); } catch (actionError) { setError(errorText(actionError)); } finally { setBusy(false); }
  };
  const view = async (document: ExporterDocument, versionId?: string) => {
    try { openBlob(await exporterApi.downloadDocument(document.id, versionId)); } catch (viewError) { setError(errorText(viewError, "The file could not be opened.")); }
  };
  const save = async (document: ExporterDocument, versionId?: string) => {
    const version = document.versions.find((item) => item.id === versionId) ?? document.current_version;
    try { downloadBlob(await exporterApi.downloadDocument(document.id, versionId), version?.filename ?? "document"); } catch (viewError) { setError(errorText(viewError, "The file could not be downloaded.")); }
  };
  const startCheck = () => run(async () => {
    const started = await exporterApi.startAiCheck(orderId, ["TRANSACTION", "SHIPMENT"]);
    setRunOpen(started.id);
  }, "AI Check started.");

  const latestRun = runs[0];
  const openRun = runs.find((item) => item.id === runOpen) ?? (latestRun && latestRun.status !== "PROCESSING" ? latestRun : undefined);

  return <>
    <PageTitle eyebrow={order ? `ORDER ${order.reference}` : "DOCUMENT CENTER"} title="Document Center" sub="Upload transaction and shipment documents as they become available. Every version is kept, and AI Check runs on whatever you have uploaded so far."/>
    {error && <div className="verification-alert" role="alert">{error}</div>}
    <section className="panel trade-request-bar">
      <label className="verification-request-ref">Order
        <select value={orderId} onChange={(event) => setOrderId(event.target.value)} disabled={!orders?.length}>
          {!orders?.length && <option value="">{orders ? "No confirmed orders yet." : "Loading…"}</option>}
          {orders?.map((item) => <option key={item.id} value={item.id}>{item.reference} · {item.title} · {item.importer.company}</option>)}
        </select>
      </label>
      {order && <dl className="cf-facts">
        <div><dt>Importer</dt><dd>{order.importer.company}{order.importer.country ? ` · ${order.importer.country}` : ""}</dd></div>
        <div><dt>Status</dt><dd>{order.status.replace("_", " ").toLowerCase().replace(/^./, (c) => c.toUpperCase())}</dd></div>
        {order.trade_request_reference && <div><dt>Trade request</dt><dd>{order.trade_request_reference}</dd></div>}
      </dl>}
      {order && <button className="text-button" onClick={() => go("Shipments", { id: order.id })}>Shipment tracking</button>}
    </section>

    {orders && orders.length === 0 && <section className="verification-next-step"><div><span className="eyebrow">NO ORDERS</span><h2>No confirmed orders yet.</h2><p>When an importer accepts one of your trade requests, the confirmed order appears here with its Document Center.</p></div><button className="primary" onClick={() => go("Marketplace")}>Find importers</button></section>}

    {order && list && <>
      <section className="verification-summary" aria-label="Document summary">
        <article><span>Transaction documents</span><strong>{counts.TRANSACTION}</strong></article>
        <article><span>Shipment documents</span><strong>{counts.SHIPMENT}</strong></article>
        <article><span>Received from importer</span><strong>{list.documents.filter((d) => d.origin === "RECEIVED").length}</strong></article>
        <article><span>Verified</span><strong>{list.documents.filter((d) => d.status === "VERIFIED").length}</strong></article>
        <article><span>Discrepancies</span><strong>{list.documents.filter((d) => d.status === "DISCREPANCY_FOUND").length}</strong></article>
        <article><span>AI Checks run</span><strong>{runs.length}</strong></article>
      </section>

      <Tabs value={tab} onChange={setTab} options={list.categories.map((item) => ({ value: item.code, label: item.label }))} counts={counts}/>

      {!closed && category && <UploadForm key={`${orderId}-${tab}`} orderId={orderId} category={category} maxBytes={list.max_file_bytes} onUploaded={async (label) => { setToast(`${label} uploaded.`); await load(); }}/>}

      <section className="panel verification-results">
        <div className="verification-results-head"><div><h2>{category?.label ?? "Documents"}</h2><p>Your uploads and documents the importer shared with you on this order.</p></div></div>
        {documents.length === 0 ? <p className="verification-empty">{EMPTY_TAB[tab]}</p>
          : <div className="verification-table-wrap"><table className="verification-table">
            <thead><tr><th>Document</th><th>Source</th><th>Status</th><th>Action</th></tr></thead>
            <tbody>{documents.flatMap((document) => {
              const latest = document.current_version;
              const row = <tr key={document.id}>
                <td><div className="verification-file-cell"><span className={`file-tile ${document.status === "DISCREPANCY_FOUND" ? "red" : document.status === "VERIFIED" ? "green" : "blue"}`}><Icon name="file"/></span><div>
                  <strong>{document.document_type}</strong>
                  {latest && <p>{latest.filename} · {formatSize(latest.size)} · {document.versions.length} version{document.versions.length === 1 ? "" : "s"} · {formatDate(latest.uploaded_at)}</p>}
                  {(document.issue_date || document.expiry_date) && <small>{document.issue_date ? `Issued ${document.issue_date}` : ""}{document.issue_date && document.expiry_date ? " · " : ""}{document.expiry_date ? `Expires ${document.expiry_date}` : ""}</small>}
                </div></div></td>
                <td>{document.source_label}{document.issuer_label && document.origin === "OWN" ? <p className="cf-muted">{document.issuer_label}</p> : null}{document.shared_with.length > 0 && <p className="cf-muted">Shared with {document.shared_with.map((share) => `${share.recipient_company} (${share.status_label.toLowerCase()})`).join(", ")}</p>}</td>
                <td><Badge tone={STATUS_TONES[document.status] ?? "blue"}>{document.status_label}</Badge>{document.verification && document.verification.issues.length > 0 && <p className="verification-row-error">{document.verification.issues.length} issue{document.verification.issues.length === 1 ? "" : "s"} found</p>}</td>
                <td><div className="verification-row-actions">
                  <button className="text-button" onClick={() => void view(document)}>View</button>
                  <button className="text-button" onClick={() => void save(document)}>Download</button>
                  {document.origin === "OWN" && <button className="text-button" onClick={() => setHistoryOpen(historyOpen === document.id ? undefined : document.id)}>{historyOpen === document.id ? "Hide versions" : "Versions"}</button>}
                  {document.origin === "OWN" && !closed && <label className="verification-replace" title="Upload a new version">Replace<input type="file" accept={ACCEPT} onChange={(event) => {
                    const file = event.currentTarget.files?.[0];
                    event.currentTarget.value = "";
                    if (!file) return;
                    if (!ALLOWED.test(file.name)) { setError("Choose a PDF, JPG or PNG file."); return; }
                    if (file.size > list.max_file_bytes) { setError(`The file must be ${formatSize(list.max_file_bytes)} or smaller.`); return; }
                    void run(() => exporterApi.upload({ importRequestId: orderId, documentType: document.document_type, replaceId: document.id }, file, () => undefined), `New version of ${document.document_type} uploaded.`);
                  }}/></label>}
                  {document.origin === "OWN" && !closed && <button className="text-button" disabled={busy} onClick={() => { if (window.confirm(`Remove ${document.document_type}? Earlier versions stay in the audit history.`)) void run(() => exporterApi.removeDocument(document.id), "Document removed."); }}>Remove</button>}
                </div></td>
              </tr>;
              if (historyOpen !== document.id) return [row];
              return [row, <tr className="verification-history-row" key={`${document.id}-versions`}><td colSpan={4}><strong>Versions</strong><div>{[...document.versions].reverse().map((version) => <article key={version.id}><div>
                <strong>v{version.version} · {version.filename}</strong><small>Uploaded {formatDate(version.uploaded_at)} · {formatSize(version.size)}</small>
                <button className="text-button" onClick={() => void view(document, version.id)}>Open</button><button className="text-button" onClick={() => void save(document, version.id)}>Download</button>
              </div></article>)}</div>
              <DocumentDetails document={document} disabled={closed || busy} onSave={(body) => run(() => exporterApi.patchDocument(document.id, body), "Document details saved.")}/></td></tr>];
            })}</tbody>
          </table></div>}
      </section>

      {!closed && <CheckMethodChoice value={checkMethod} onChange={setCheckMethod} fee={humanCheckConfig.config?.fee_per_file} currency={humanCheckConfig.config?.currency} aiNote="Tradexa's AI Check across the documents of this order, as before."/>}
      {!closed && checkMethod === "HUMAN" && <HumanCheckRequestForm
        documents={list.documents.filter((document) => document.origin === "OWN" && document.current_version).map((document): CheckableDocument => ({
          id: document.id, versionId: document.current_version!.id, label: document.document_type, filename: document.current_version!.filename, size: document.current_version!.size, version: document.current_version!.version,
        }))}
        requests={humanChecks.requests} config={humanCheckConfig.config} onSubmitted={() => void humanChecks.reload()}
        intro={humanCheckConfig.error || "Select the documents you uploaded that a C&F professional should check and correct."}/>}
      {(closed || checkMethod === "AI") && list.eligible_count > 0 && <section className="panel verification-start" aria-live="polite" aria-labelledby="ai-check-title">
        <div>
          <h2 id="ai-check-title">AI Check</h2>
          {running ? <p className="verification-processing" role="status"><span className="verification-spinner" aria-hidden="true"/>Processing: reading each document, extracting its fields and comparing them across the documents uploaded so far.</p>
            : !list.verification_available ? <p>AI Check isn't available right now. Your documents are stored and you can run it later.</p>
            : <p>Checks the {list.eligible_count} document{list.eligible_count === 1 ? "" : "s"} available on this order, including any the importer shared with you. Documents not uploaded yet are listed as possibly needed, not as defects.</p>}
        </div>
        <button className="primary" disabled={busy || Boolean(running) || !list.verification_available || closed} onClick={() => void startCheck()}><Icon name="sparkle" size={16}/>{running ? "Checking…" : "AI Check"}</button>
      </section>}

      {openRun && <AiCheckResult run={openRun}/>}
      {runs.length > 1 && <section className="panel verification-results"><div className="verification-results-head"><div><h2>AI Check history</h2><p>Each run keeps the exact document versions it checked.</p></div></div>
        <div className="verification-table-wrap"><table className="verification-table"><thead><tr><th>Run</th><th>Documents</th><th>Result</th><th/></tr></thead>
          <tbody>{runs.map((item) => <tr key={item.id}><td>{formatDate(item.created_at)}</td><td>{item.items.length}</td><td><Badge tone={item.status === "FAILED" ? "red" : item.summary.discrepancies ? "red" : item.status === "PROCESSING" ? "blue" : "green"}>{item.status === "COMPLETED" ? (item.summary.discrepancies ? `${item.summary.discrepancies} with discrepancies` : `${item.summary.verified} verified`) : item.status_label}</Badge></td><td><button className="text-button" onClick={() => setRunOpen(item.id)} disabled={openRun?.id === item.id}>{openRun?.id === item.id ? "Shown" : "View"}</button></td></tr>)}</tbody>
        </table></div></section>}

      <HumanCheckRequestList requests={humanChecks.requests} error={humanChecks.error}/>
      <ShareDocuments importRequestId={orderId} onChanged={() => void load()}/>
    </>}
    {order && !list && !error && <p className="verification-empty" role="status">Loading documents…</p>}
    {toast && <Toast message={toast} onDone={() => setToast("")}/>}
  </>;
}

function UploadForm({ orderId, category, maxBytes, onUploaded }: {
  orderId: string; category: ExporterDocumentList["categories"][number]; maxBytes: number; onUploaded: (label: string) => void | Promise<void>;
}) {
  const [type, setType] = useState(category.types[0]?.label ?? "");
  const [issuer, setIssuer] = useState("");
  const [issueDate, setIssueDate] = useState("");
  const [expiryDate, setExpiryDate] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [progress, setProgress] = useState<number>();
  const [error, setError] = useState("");
  const selected = category.types.find((item) => item.label === type);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!file) { setError("Choose a file to upload."); return; }
    if (!ALLOWED.test(file.name)) { setError("Choose a PDF, JPG or PNG file."); return; }
    if (file.size > maxBytes) { setError(`The file must be ${formatSize(maxBytes)} or smaller.`); return; }
    if (issueDate && expiryDate && expiryDate < issueDate) { setError("The expiry date can't be before the issue date."); return; }
    setProgress(0);
    try {
      await exporterApi.upload({ importRequestId: orderId, documentType: type, issuer: issuer || undefined, issueDate: issueDate || undefined, expiryDate: expiryDate || undefined }, file, (fraction) => setProgress(Math.round(fraction * 100)));
      setFile(null); setIssueDate(""); setExpiryDate(""); setIssuer(""); setError("");
      await onUploaded(type);
    } catch (uploadError) {
      setError(errorText(uploadError, "The file could not be uploaded."));
    } finally {
      setProgress(undefined);
    }
  };

  return <form className="verification-upload panel" onSubmit={(event) => void submit(event)} aria-labelledby="exporter-upload-title">
    <div><span className="verification-upload-icon"><Icon name="upload"/></span><div><h2 id="exporter-upload-title">Add {category.label.toLowerCase()}</h2><p>PDF, JPG or PNG · up to {formatSize(maxBytes)} · upload each document whenever it is ready</p></div></div>
    <label className="verification-type">Document type
      <select value={type} onChange={(event) => setType(event.target.value)}>{category.types.map((item) => <option key={item.code} value={item.label}>{item.label}{item.issued_by_buyer_side ? " (copy)" : ""}</option>)}</select>
    </label>
    <label className="verification-type">Issued by
      <select value={issuer} onChange={(event) => setIssuer(event.target.value)}><option value="">Default for this type</option>{(Object.keys(ISSUER_LABELS) as DocumentIssuer[]).map((key) => <option key={key} value={key}>{ISSUER_LABELS[key]}</option>)}</select>
    </label>
    <label className="verification-type">Issue date<input type="date" value={issueDate} onChange={(event) => setIssueDate(event.target.value)}/></label>
    <label className="verification-type">Expiry date<input type="date" value={expiryDate} onChange={(event) => setExpiryDate(event.target.value)}/></label>
    <label className="secondary verification-file-picker"><Icon name="file"/>{file ? file.name : "Choose File"}<input type="file" accept={ACCEPT} onChange={(event) => { setFile(event.currentTarget.files?.[0] ?? null); setError(""); event.currentTarget.value = ""; }}/></label>
    <button className="primary" disabled={progress !== undefined || !file}><Icon name="upload"/>{progress !== undefined ? (progress >= 99 ? "Saving…" : `Uploading ${progress}%`) : "Upload"}</button>
    {selected?.issued_by_buyer_side && <p className="cf-muted">This document is normally issued by the importer or its bank. Ask the importer to share it with you, or upload your copy here.</p>}
    {error && <p className="auth-error" role="alert">{error}</p>}
  </form>;
}

function DocumentDetails({ document, disabled, onSave }: { document: ExporterDocument; disabled: boolean; onSave: (body: { issuer: string | null; issue_date: string | null; expiry_date: string | null }) => Promise<void> }) {
  const [issuer, setIssuer] = useState(document.issuer ?? "");
  const [issueDate, setIssueDate] = useState(document.issue_date ?? "");
  const [expiryDate, setExpiryDate] = useState(document.expiry_date ?? "");
  return <form className="admin-filters" onSubmit={(event) => { event.preventDefault(); void onSave({ issuer: issuer || null, issue_date: issueDate || null, expiry_date: expiryDate || null }); }}>
    <label>Issued by<select value={issuer} onChange={(event) => setIssuer(event.target.value)} disabled={disabled}><option value="">Not set</option>{(Object.keys(ISSUER_LABELS) as DocumentIssuer[]).map((key) => <option key={key} value={key}>{ISSUER_LABELS[key]}</option>)}</select></label>
    <label>Issue date<input type="date" value={issueDate} onChange={(event) => setIssueDate(event.target.value)} disabled={disabled}/></label>
    <label>Expiry date<input type="date" value={expiryDate} onChange={(event) => setExpiryDate(event.target.value)} disabled={disabled}/></label>
    <button className="secondary" disabled={disabled}>Save details</button>
  </form>;
}

function AiCheckResult({ run }: { run: AiCheckRun }) {
  return <section className="panel verification-results" aria-labelledby="ai-result-title">
    <div className="verification-results-head"><div><h2 id="ai-result-title">AI Check results</h2><p>Run of {formatDate(run.created_at)} · {run.status_label}{run.finished_at ? ` · finished ${formatDate(run.finished_at)}` : ""}</p></div>
      <Badge tone={run.status === "FAILED" ? "red" : run.summary.discrepancies ? "red" : run.status === "PROCESSING" ? "blue" : "green"}>{run.status === "COMPLETED" ? `${run.summary.verified} verified · ${run.summary.discrepancies} discrepancies · ${run.summary.needs_review} need review` : run.status_label}</Badge></div>
    {run.error_message && <p className="verification-run-error">{run.error_message}</p>}
    <div className="verification-table-wrap"><table className="verification-table">
      <thead><tr><th>Document checked</th><th>Result</th><th>Findings</th></tr></thead>
      <tbody>{run.items.map((item) => <tr key={item.version_id}>
        <td><strong>{item.label}</strong><p className="cf-muted">{item.filename} · v{item.version} · {item.source_label}</p>{item.identified_document_type && <small>Identified as: {item.identified_document_type}</small>}</td>
        <td><Badge tone={STATUS_TONES[item.status] ?? "blue"}>{item.status_label}</Badge></td>
        <td>{item.issues.length === 0 ? (item.notes[0] ?? "None") : <ul className="verification-notes">{item.issues.map((issue, index) => <li key={index}><strong>{issue.field ?? "Issue"}</strong>{issue.explanation ? `: ${issue.explanation}` : ""}{issue.extracted_value || issue.expected_value ? ` (${issue.extracted_value ?? "—"} vs ${issue.expected_value ?? "—"})` : ""}</li>)}</ul>}</td>
      </tr>)}</tbody>
    </table></div>
    {run.possibly_missing.length > 0 && <div className="verification-notes"><strong>May still be needed</strong><ul>{run.possibly_missing.map((item) => <li key={item}>{item}</li>)}</ul></div>}
    <p className="verification-disclaimer">{run.disclaimer}</p>
  </section>;
}
