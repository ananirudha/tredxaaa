import { useCallback, useEffect, useMemo, useState } from "react";
import type { PaymentMethod } from "./api";
import { FilePreview, LegacyDataNotice, Pill, verificationTone } from "./clearanceUi";
import {
  REQUEST_LABELS, VERIFICATION_LABELS, dismissLegacyNotice, errorText, formatDate, formatMoney, formatSize,
  hasLegacyBrowserData, startPolling, tradeApi, waitForJob,
  type DocumentList, type Exporter, type ImportRequest, type ImportRequestInput, type Issue, type Requirements,
  type TradeDocument, type Verification,
} from "./tradeApi";

const ACCEPT = ".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png";
const PAYMENT_METHODS: PaymentMethod[] = ["bKash", "Nagad", "Debit/Credit card"];
const EMPTY_REQUEST: ImportRequestInput = { title: "", hs_code: "", quantity: "", unit: "", origin_country: "", port_of_entry: "", exporter_name: "", exporter_country: "" };

type UploadCard = { id: string; name: string; size: number; documentType: string; status: "Uploading" | "Uploaded" | "Failed"; error?: string };
type IssueRef = { documentId: string; issueId: string };
type Suggestion = { jobId: string; originalValue: string; suggestedValue: string; explanation: string };
type ReviewDraft = { documentId: string; verificationId?: string; issueId?: string; fee: number; currency: string; method: PaymentMethod; key: string };

function StatusBadge({ verification }: { verification: Verification | null }) {
  const status = verification?.status ?? "PENDING_REVIEW";
  return <Pill tone={verificationTone(status)}>{VERIFICATION_LABELS[status]}</Pill>;
}

function FileIcon() {
  return <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8Z"/><path d="M14 2v6h6"/></svg>;
}
function UploadIcon() {
  return <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 16V4M7 9l5-5 5 5"/><path d="M20 15v5H4v-5"/></svg>;
}
function CheckIcon() {
  return <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m5 12 4 4L19 6"/></svg>;
}
function LockIcon() {
  return <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg>;
}

function fieldErrors(error: unknown): Record<string, string> {
  return error && typeof error === "object" && "fields" in error ? (error as { fields: Record<string, string> }).fields : {};
}

/** New import request form (Document Center and the agent assignment dialog). */
export function NewImportRequestForm({ ports, onCreated, onCancel }: { ports: string[]; onCreated: (request: ImportRequest) => void; onCancel: () => void }) {
  const [values, setValues] = useState<ImportRequestInput>({ ...EMPTY_REQUEST, port_of_entry: ports[0] ?? "" });
  const [fields, setFields] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const set = (key: keyof ImportRequestInput) => (event: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setValues((current) => ({ ...current, [key]: event.target.value }));
  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setSaving(true);
    setError("");
    setFields({});
    try {
      const body = Object.fromEntries(Object.entries(values).map(([key, value]) => [key, typeof value === "string" && value.trim() === "" ? null : value])) as ImportRequestInput;
      onCreated(await tradeApi.createRequest(body));
    } catch (createError) {
      setError(errorText(createError, "The import request could not be created."));
      setFields(fieldErrors(createError));
    } finally {
      setSaving(false);
    }
  };
  return <form className="trade-request-form" onSubmit={submit}>
    <label>Goods / title<input value={values.title} onChange={set("title")} placeholder="e.g. Raw cotton, 100 tonnes" required minLength={3}/>{fields.title && <small role="alert">{fields.title}</small>}</label>
    <label>HS code<input value={values.hs_code ?? ""} onChange={set("hs_code")} placeholder="e.g. 5201.00"/>{fields.hs_code && <small role="alert">{fields.hs_code}</small>}</label>
    <label>Quantity<input value={values.quantity ?? ""} onChange={set("quantity")} inputMode="decimal" placeholder="100"/>{fields.quantity && <small role="alert">{fields.quantity}</small>}</label>
    <label>Unit<input value={values.unit ?? ""} onChange={set("unit")} placeholder="MT, pcs, kg"/></label>
    <label>Country of origin<input value={values.origin_country} onChange={set("origin_country")} required/>{fields.origin_country && <small role="alert">{fields.origin_country}</small>}</label>
    <label>Port of entry<select value={values.port_of_entry} onChange={set("port_of_entry")}>{ports.map((port) => <option key={port}>{port}</option>)}</select></label>
    <label>Exporter (if not on Tradexa)<input value={values.exporter_name ?? ""} onChange={set("exporter_name")} placeholder="Supplier name"/></label>
    <label>Exporter country<input value={values.exporter_country ?? ""} onChange={set("exporter_country")}/></label>
    {error && <p className="auth-error" role="alert">{error}</p>}
    <div className="modal-actions"><button type="button" className="secondary" onClick={onCancel}>Cancel</button><button className="primary" disabled={saving}>{saving ? "Creating…" : "Create import request"}</button></div>
  </form>;
}

function ExporterLinkPanel({ request, onChange }: { request: ImportRequest; onChange: (request: ImportRequest) => void }) {
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<Exporter[]>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const link = request.exporter_link;
  const closed = request.status === "COMPLETED" || request.status === "CANCELLED";
  const search = async (event: React.FormEvent) => {
    event.preventDefault();
    setError("");
    try { setResults(await tradeApi.searchExporters(query.trim())); } catch (searchError) { setError(errorText(searchError)); }
  };
  const run = async (action: () => Promise<ImportRequest>) => {
    setBusy(true);
    setError("");
    try { onChange(await action()); setResults(undefined); } catch (actionError) { setError(errorText(actionError)); } finally { setBusy(false); }
  };
  return <div className="trade-exporter-link">
    <div><strong>Exporter</strong>
      {link ? <p>{link.exporter_company} · <Pill tone={link.status === "CONFIRMED" ? "green" : link.status === "DECLINED" ? "red" : "amber"}>{link.status === "CONFIRMED" ? "Confirmed" : link.status === "DECLINED" ? "Declined" : "Waiting for confirmation"}</Pill></p>
        : <p className="cf-muted">{request.exporter_name ? `${request.exporter_name} (not on Tradexa)` : "No exporter linked. Link a verified exporter on Tradexa so they can confirm this request."}</p>}
    </div>
    {!closed && (link
      ? <button className="text-button" disabled={busy} onClick={() => void run(() => tradeApi.unlinkExporter(request.id))}>Remove link</button>
      : <form className="trade-inline-search" onSubmit={search}><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search verified exporters"/><button className="secondary">Search</button></form>)}
    {results && <ul className="trade-results">{results.length === 0 ? <li className="cf-muted">No verified exporters match.</li> : results.map((exporter) => <li key={exporter.id}><span>{exporter.company}{exporter.city || exporter.country ? ` · ${[exporter.city, exporter.country].filter(Boolean).join(", ")}` : ""}</span><button className="text-button" disabled={busy} onClick={() => void run(() => tradeApi.linkExporter(request.id, exporter.id))}>Link</button></li>)}</ul>}
    {error && <p className="auth-error" role="alert">{error}</p>}
  </div>;
}

/** Importer Document Center: import requests, their documents and AI verification. */
export function DocumentVerification({ onFindAgent }: { onFindAgent: (importRequestId: string, hasAgent: boolean) => void }) {
  const [requirements, setRequirements] = useState<Requirements>();
  const [requests, setRequests] = useState<ImportRequest[]>();
  const [selectedId, setSelectedId] = useState("");
  const [creating, setCreating] = useState(false);
  const [list, setList] = useState<DocumentList>();
  const [documentType, setDocumentType] = useState("");
  const [cards, setCards] = useState<UploadCard[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [search, setSearch] = useState("");
  const [historyOpen, setHistoryOpen] = useState<string>();
  const [selectedIssue, setSelectedIssue] = useState<IssueRef>();
  const [suggestion, setSuggestion] = useState<Suggestion>();
  const [review, setReview] = useState<ReviewDraft>();
  const [preview, setPreview] = useState<{ file: Blob; name: string }>();
  const [legacy, setLegacy] = useState(false);

  useEffect(() => { void hasLegacyBrowserData().then(setLegacy); }, []);
  useEffect(() => {
    tradeApi.requirements()
      .then((value) => { setRequirements(value); setDocumentType((current) => current || value.all_types[0] || ""); })
      .catch((loadError: unknown) => setError(errorText(loadError)));
  }, []);

  const loadRequests = useCallback(async () => {
    try {
      const next = await tradeApi.listRequests();
      setRequests(next);
      setSelectedId((current) => current && next.some((item) => item.id === current) ? current : next.find((item) => item.status !== "CANCELLED")?.id ?? "");
    } catch (loadError) {
      setError(errorText(loadError, "Your import requests could not be loaded."));
      setRequests([]);
    }
  }, []);
  useEffect(() => { void loadRequests(); }, [loadRequests]);

  const loadDocuments = useCallback(async () => {
    if (!selectedId) { setList(undefined); return; }
    try {
      setList(await tradeApi.documents(selectedId));
    } catch (loadError) {
      setError(errorText(loadError, "Documents could not be loaded."));
    }
  }, [selectedId]);
  useEffect(() => { setList(undefined); void loadDocuments(); return startPolling(() => void loadDocuments()); }, [loadDocuments]);

  const processing = Boolean(list?.documents.some((document) => document.verification?.status === "PROCESSING" || document.verification?.job_status === "QUEUED" || document.verification?.job_status === "RUNNING"));
  useEffect(() => {
    if (!processing) return;
    const timer = window.setInterval(() => void loadDocuments(), 3000);
    return () => window.clearInterval(timer);
  }, [processing, loadDocuments]);

  const request = requests?.find((item) => item.id === selectedId);
  const closed = request?.status === "COMPLETED" || request?.status === "CANCELLED";
  const documents = useMemo(() => list?.documents ?? [], [list]);
  const verificationOn = Boolean(requirements?.verification_available);

  const selectedIssueInfo = useMemo(() => {
    if (!selectedIssue) return undefined;
    const document = documents.find((item) => item.id === selectedIssue.documentId);
    const issue = document?.verification?.issues.find((item) => item.id === selectedIssue.issueId);
    return document && document.verification && issue ? { document, verification: document.verification, issue } : undefined;
  }, [documents, selectedIssue]);

  const issues = documents.flatMap((document) => document.verification?.issues ?? []);
  const resolvedIssues = issues.filter((issue) => issue.resolved).length;
  const verifiedCount = documents.filter((document) => document.verification?.status === "VERIFIED").length;
  const issuesCount = documents.filter((document) => document.verification?.status === "ISSUES_FOUND").length;
  const missingTypes = list?.missing_types ?? [];
  const pendingCount = missingTypes.length + documents.filter((document) => !document.verification || document.verification.status === "PENDING_REVIEW" || document.verification.status === "FAILED").length;
  const hasSubmitted = Boolean(request?.submitted_at);

  const agentAccessBlocker = ((): string | undefined => {
    if (!request) return "Create an import request, upload its documents and submit them.";
    if (request.assignment) return undefined;
    if (closed) return `This import request is ${REQUEST_LABELS[request.status].toLowerCase()}.`;
    if (missingTypes.length > 0) return `Upload the remaining required documents (${missingTypes.length}), then submit them.`;
    if (!hasSubmitted) return verificationOn ? "Submit the uploaded documents for AI verification." : "Submit the uploaded documents.";
    if (!verificationOn) return undefined; // no AI service: the agent reviews the documents
    if (list?.reported_missing.length) return `The verification service reported missing documents: ${list.reported_missing.join(", ")}.`;
    if (processing) return "AI verification is in progress.";
    const withIssues = documents.filter((document) => document.verification?.issues.some((issue) => !issue.resolved)).length;
    if (withIssues > 0) return `Verification found issues in ${withIssues} document${withIssues === 1 ? "" : "s"}. Resolve them or verify again.`;
    const unverified = documents.filter((document) => document.verification?.status !== "VERIFIED" && document.verification?.status !== "ISSUES_FOUND");
    if (unverified.length > 0) return "Some documents haven't been verified yet. Use Verify again on them.";
    return undefined;
  })();

  const uploadFiles = async (files: FileList | null, replace?: TradeDocument, typeOverride?: string) => {
    if (!files?.length || !request) return;
    setError("");
    setNotice("");
    const type = replace?.document_type ?? typeOverride ?? documentType;
    const max = requirements?.max_file_bytes ?? 20 * 1024 * 1024;
    for (const file of Array.from(files)) {
      const id = crypto.randomUUID();
      if (file.size === 0 || file.size > max) {
        setCards((current) => [...current, { id, name: file.name, size: file.size, documentType: type, status: "Failed", error: file.size === 0 ? "The file is empty." : `Files can be up to ${formatSize(max)}.` }]);
        continue;
      }
      setCards((current) => [...current, { id, name: file.name, size: file.size, documentType: type, status: "Uploading" }]);
      try {
        setList(await tradeApi.upload(request.id, type, file, replace?.id));
        setCards((current) => current.map((card) => card.id === id ? { ...card, status: "Uploaded" } : card));
      } catch (uploadError) {
        const message = errorText(uploadError, "The file could not be uploaded.");
        setCards((current) => current.map((card) => card.id === id ? { ...card, status: "Failed", error: message } : card));
      }
    }
    void loadRequests();
  };

  const run = async (action: () => Promise<unknown>, success?: string) => {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await action();
      if (success) setNotice(success);
    } catch (actionError) {
      setError(errorText(actionError));
    } finally {
      setBusy(false);
      void loadDocuments();
    }
  };

  const submit = () => run(async () => {
    if (!request) return;
    const result = await tradeApi.submit(request.id);
    setRequests((current) => current?.map((item) => item.id === request.id ? result.import_request : item));
  }, verificationOn ? "Documents submitted. AI verification has started; results appear below." : "Documents submitted.");

  const viewFile = async (document: TradeDocument, versionId = document.current_version_id) => {
    const version = document.versions.find((item) => item.id === versionId);
    if (!version) return;
    try {
      setPreview({ file: await tradeApi.versionFile(document.id, version.id), name: version.filename });
    } catch (viewError) {
      setError(errorText(viewError, "The file could not be opened."));
    }
  };

  const requestSuggestion = () => run(async () => {
    if (!selectedIssueInfo) return;
    setSuggestion(undefined);
    const job = await waitForJob((await tradeApi.suggest(selectedIssueInfo.verification.id, selectedIssueInfo.issue.id)).id);
    if (job.status !== "SUCCEEDED" || !job.result) throw new Error(job.error_message || "The AI service didn't return a suggestion. Try again.");
    setSuggestion({ jobId: job.id, originalValue: job.result.originalValue, suggestedValue: job.result.suggestedValue, explanation: job.result.explanation });
  });

  const confirmCorrection = () => run(async () => {
    if (!selectedIssueInfo || !suggestion) return;
    const job = await waitForJob((await tradeApi.confirm(selectedIssueInfo.verification.id, selectedIssueInfo.issue.id, suggestion.jobId)).id);
    if (job.status !== "SUCCEEDED") throw new Error(job.error_message || "The correction could not be confirmed.");
    setSuggestion(undefined);
    setSelectedIssue(undefined);
  }, "Correction confirmed. Your original file is unchanged; the correction is kept in the history.");

  const loadReviewQuote = (document: TradeDocument, verification?: Verification, issue?: Issue) => run(async () => {
    const quote = await tradeApi.reviewQuote(document.id, issue?.id);
    setReview({ documentId: document.id, verificationId: verification?.id, issueId: issue?.id, fee: quote.fee, currency: quote.currency, method: "bKash", key: crypto.randomUUID() });
  });

  const payForReview = () => run(async () => {
    if (!review) return;
    await tradeApi.requestReview({ document_id: review.documentId, verification_id: review.verificationId, issue_id: review.issueId, method: review.method }, review.key);
    setReview(undefined);
  }, "Payment received. Your human review request was sent; its status appears with the issue.");

  const refreshReview = (reviewId: string) => run(async () => { await waitForJob((await tradeApi.refreshReview(reviewId)).id, 30_000); });

  const rows = documents.filter((document) => `${document.document_type} ${document.versions.at(-1)?.filename ?? ""}`.toLowerCase().includes(search.toLowerCase()));

  return <>
    <div className="page-title verification-page-title">
      <div><div className="eyebrow">IMPORT DOCUMENTS</div><h1>Document Verification</h1><p>Upload trade documents for each import request, review evidence-backed checks, and keep every version and correction.</p></div>
    </div>
    <div className="verification-disclaimer" role="note">AI verification assists document review. It does not prove authenticity or constitute official Customs approval.{requirements && !verificationOn && <strong> AI verification isn't connected yet: documents are stored on Tradexa and stay Pending Review.</strong>}</div>
    {legacy && <LegacyDataNotice onDismiss={() => { dismissLegacyNotice(); setLegacy(false); }}/>}
    {error && <div className="verification-alert" role="alert">{error}</div>}
    {notice && <p className="profile-saved" role="status">{notice}</p>}

    <section className="panel trade-request-bar">
      <label className="verification-request-ref">Import request
        <select value={selectedId} onChange={(event) => { setSelectedId(event.target.value); setCards([]); setNotice(""); }} disabled={!requests?.length}>
          {!requests?.length && <option value="">No import requests yet</option>}
          {requests?.map((item) => <option key={item.id} value={item.id}>{item.reference} · {item.title}{item.status !== "OPEN" ? ` (${REQUEST_LABELS[item.status]})` : ""}</option>)}
        </select>
      </label>
      <button className="secondary" onClick={() => setCreating(true)} disabled={!requirements}>New import request</button>
      {request && <dl className="cf-facts">
        <div><dt>Status</dt><dd><Pill tone={request.status === "COMPLETED" ? "green" : request.status === "CANCELLED" ? "slate" : request.status === "IN_CLEARANCE" ? "blue" : "amber"}>{REQUEST_LABELS[request.status]}</Pill></dd></div>
        <div><dt>Goods</dt><dd>{request.title}{request.hs_code ? ` · HS ${request.hs_code}` : ""}</dd></div>
        <div><dt>Port</dt><dd>{request.port_of_entry} · from {request.origin_country}</dd></div>
        {request.assignment && <div><dt>C&amp;F agent</dt><dd>{request.assignment.agent_company}</dd></div>}
      </dl>}
      {request && <ExporterLinkPanel request={request} onChange={(next) => setRequests((current) => current?.map((item) => item.id === next.id ? next : item))}/>}
      {request && !closed && !request.assignment && <button className="text-button" disabled={busy} onClick={() => {
        const reason = window.prompt(`Cancel ${request.reference}? Optionally say why.`, "");
        if (reason !== null) void run(async () => { const next = await tradeApi.cancelRequest(request.id, reason); setRequests((current) => current?.map((item) => item.id === next.id ? next : item)); }, "Import request cancelled.");
      }}>Cancel this request</button>}
    </section>
    {creating && requirements && <div className="modal-backdrop" onClick={() => setCreating(false)}><section className="modal" role="dialog" aria-modal="true" aria-labelledby="new-request-title" onClick={(event) => event.stopPropagation()}>
      <div className="modal-top"><div><span className="kicker">IMPORT REQUEST</span><h2 id="new-request-title">New import request</h2><p>Tradexa gives it a reference (IR-…) that your documents, agent and exporter share.</p></div><button aria-label="Close" onClick={() => setCreating(false)}>×</button></div>
      <NewImportRequestForm ports={requirements.ports} onCancel={() => setCreating(false)} onCreated={(created) => { setCreating(false); setRequests((current) => [created, ...(current ?? [])]); setSelectedId(created.id); }}/>
    </section></div>}

    {request && <>
      <section className="verification-summary" aria-label="Verification summary">
        <article><span>Total documents uploaded</span><strong>{documents.length}</strong></article>
        <article><span>Verified documents</span><strong>{verifiedCount}</strong></article>
        <article><span>Documents with issues</span><strong>{issuesCount}</strong></article>
        <article><span>Pending documents</span><strong>{pendingCount}</strong></article>
        <article><span>Unresolved issues</span><strong>{issues.length - resolvedIssues}</strong></article>
        <article><span>Resolved issues</span><strong>{resolvedIssues}</strong></article>
      </section>
      {!closed && <section className="verification-upload panel">
        <div><span className="verification-upload-icon"><UploadIcon/></span><div><h2>Add import documents</h2><p>PDF, JPG, JPEG, or PNG · up to {formatSize(requirements?.max_file_bytes ?? 20971520)} each · every version is kept</p></div></div>
        <label className="verification-type">Document type
          <select value={documentType} onChange={(event) => setDocumentType(event.target.value)}>{requirements?.all_types.map((type) => <option key={type} value={type}>{type === "Other" ? "Other (Optional)" : type}</option>)}</select>
        </label>
        <label className="primary verification-file-picker"><UploadIcon/>Choose and upload files<input type="file" accept={ACCEPT} multiple onChange={(event) => { void uploadFiles(event.currentTarget.files); event.currentTarget.value = ""; }}/></label>
        <div className="verification-upload-cards" aria-live="polite">
          {cards.map((card) => <article className={`verification-upload-card ${card.status.toLowerCase()}`} key={card.id}>
            <span className={`verification-upload-card-icon ${card.status === "Uploaded" ? "success" : card.status === "Failed" ? "failed" : ""}`}>{card.status === "Uploaded" ? <CheckIcon/> : <FileIcon/>}</span>
            <div className="verification-upload-card-details"><strong title={card.name}>{card.name}</strong><span>{card.documentType} · {formatSize(card.size)} · {card.status === "Uploaded" ? "Saved to Tradexa" : card.status === "Uploading" ? "Uploading…" : "Failed"}</span>{card.error && <small role="alert">{card.error}</small>}</div>
            <div className="verification-upload-card-actions"><button className="verification-icon-action" onClick={() => setCards((current) => current.filter((item) => item.id !== card.id))} aria-label={`Dismiss ${card.name}`} title="Dismiss">×</button></div>
          </article>)}
        </div>
        <div className="verification-submit-controls">
          <div><strong>{missingTypes.length === 0 ? "All required document types are uploaded." : "Required documents are still missing."}</strong>
            {missingTypes.length > 0 && <p>Upload at least one file for: {missingTypes.join(", ")}.</p>}
          </div>
          <button className="primary" onClick={() => void submit()} disabled={busy || missingTypes.length > 0 || cards.some((card) => card.status === "Uploading")}>{hasSubmitted ? (verificationOn ? "Rerun AI Verification" : "Submit again") : verificationOn ? "Submit for AI Verification" : "Submit documents"}</button>
        </div>
      </section>}
      <section className="panel verification-results">
        <div className="verification-results-head"><div><h2>Verification results</h2><p>Only outcomes returned by the verification service are shown as verified.</p></div><label className="small-search"><span className="sr-only">Search uploaded documents</span><input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search documents"/></label></div>
        {!list ? <p className="verification-empty" role="status">Loading documents…</p> : rows.length === 0 && missingTypes.length === 0
          ? <p className="verification-empty">No documents uploaded for this request yet.</p>
          : <div className="verification-table-wrap"><table className="verification-table">
            <thead><tr><th>Document</th><th>Verification Status</th><th>Issues Found</th><th>Action</th></tr></thead>
            <tbody>{rows.flatMap((document) => {
              const latest = document.versions.at(-1);
              const verification = document.verification;
              const unresolved = verification?.issues.filter((issue) => !issue.resolved).length ?? 0;
              const row = <tr key={document.id}>
                <td><div className="verification-file-cell"><span className={`file-tile ${verification?.status === "ISSUES_FOUND" ? "red" : verification?.status === "VERIFIED" ? "green" : "blue"}`}><FileIcon/></span><div><strong>{document.document_type}</strong>{verification?.identified_document_type && <small>AI identified: {verification.identified_document_type}</small>}{latest && <p>{latest.filename} · {formatSize(latest.size)} · {document.versions.length} version{document.versions.length === 1 ? "" : "s"}</p>}</div></div></td>
                <td><StatusBadge verification={verification}/>{verification?.job_error && <p className="verification-row-error">{verification.job_error}</p>}</td>
                <td>{unresolved}</td>
                <td><div className="verification-row-actions">
                  <button className="text-button" onClick={() => void viewFile(document)}>View</button>
                  <button className="text-button" onClick={() => setSelectedIssue({ documentId: document.id, issueId: verification?.issues[0]?.id ?? "" })} disabled={!verification?.issues.length}>View issues ({verification?.issues.length ?? 0})</button>
                  <button className="text-button" onClick={() => setHistoryOpen(historyOpen === document.id ? undefined : document.id)}>{historyOpen === document.id ? "Hide history" : "History"}</button>
                  {verificationOn && hasSubmitted && !closed && verification?.status !== "PROCESSING" && <button className="text-button" disabled={busy} onClick={() => void run(() => tradeApi.verify(document.id), "Verification started.")}>Verify again</button>}
                  {!closed && <button className="text-button" disabled={busy} onClick={() => { if (window.confirm(`Remove ${document.document_type} from this request? Its versions stay in the record.`)) void run(() => tradeApi.removeDocument(document.id)); }}>Remove</button>}
                  {!closed && <label className="verification-replace">Replace / add version<input type="file" accept={ACCEPT} onChange={(event) => { void uploadFiles(event.currentTarget.files, document); event.currentTarget.value = ""; }}/></label>}
                </div></td>
              </tr>;
              if (historyOpen !== document.id) return [row];
              return [row, <tr className="verification-history-row" key={`${document.id}-history`}><td colSpan={4}><strong>Version and verification history</strong><div>{[...document.versions].reverse().map((version) => {
                const checks = document.history.filter((item) => item.version_id === version.id);
                return <article key={version.id}><div><strong>v{version.version} · {version.filename}</strong><small>Uploaded {formatDate(version.uploaded_at)}</small><button className="text-button" onClick={() => void viewFile(document, version.id)}>Open</button></div>
                  {checks.map((check) => <section key={check.id}><StatusBadge verification={check}/><span>Checked {formatDate(check.recorded_at)}</span>{check.issues.map((issue) => <p key={issue.id}>{issue.field}{issue.corrections.map((correction) => ` · Correction confirmed: ${correction.original_value} → ${correction.suggested_value}`)}{issue.human_reviews.map((item) => ` · Human review ${item.status.toLowerCase().replace("_", " ")}${item.comments ? `: ${item.comments}` : ""}`)}</p>)}</section>)}
                </article>;
              })}</div></td></tr>];
            })}
            {missingTypes.map((type) => <tr key={`missing-${type}`}><td><div className="verification-file-cell"><span className="file-tile blue"><FileIcon/></span><div><strong>{type}</strong><p>Not uploaded yet</p></div></div></td><td><Pill tone="amber">Required</Pill></td><td>—</td><td>{!closed && <label className="verification-replace">Upload<input type="file" accept={ACCEPT} onChange={(event) => { void uploadFiles(event.currentTarget.files, undefined, type); event.currentTarget.value = ""; }}/></label>}</td></tr>)}
            </tbody>
          </table></div>}
      </section>
      {agentAccessBlocker
        ? <section className="verification-next-step locked" aria-live="polite">
          <div><span className="eyebrow">NEXT STEP</span><h2><LockIcon/>Complete document verification to access C&amp;F Agents.</h2><p>{agentAccessBlocker}</p></div>
          <button className="primary" disabled aria-disabled="true"><LockIcon/>Find C&amp;F Agent</button>
        </section>
        : <section className="verification-next-step" aria-live="polite">
          <div><span className="eyebrow">NEXT STEP</span><h2>{request.assignment ? `Your C&F agent: ${request.assignment.agent_company}` : "Continue with a clearing & forwarding agent"}</h2><p>{request.assignment ? "Follow the clearance progress on the Clearance page." : verificationOn ? "Find an agent and authorize them for this import request." : "AI verification isn't connected, so your agent reviews the documents. Find an agent and authorize them for this import request."}</p></div>
          <button className="primary" onClick={() => onFindAgent(request.id, Boolean(request.assignment))}>{request.assignment ? "View clearance" : "Find C&F Agent"}</button>
        </section>}
    </>}
    {requests && requests.length === 0 && !creating && <section className="verification-next-step"><div><span className="eyebrow">GET STARTED</span><h2>Create your first import request</h2><p>Each import request gets a Tradexa reference. Upload its documents, verify them and authorize a C&amp;F agent.</p></div><button className="primary" onClick={() => setCreating(true)} disabled={!requirements}>New import request</button></section>}

    {selectedIssueInfo && <div className="modal-backdrop" onClick={() => { setSelectedIssue(undefined); setSuggestion(undefined); }}><section className="modal verification-issue-modal" role="dialog" aria-modal="true" aria-labelledby="verification-issue-title" onClick={(event) => event.stopPropagation()}>
      <div className="modal-top"><div><span className="kicker">DOCUMENT ISSUE</span><h2 id="verification-issue-title">{selectedIssueInfo.issue.field}</h2></div><button aria-label="Close issue details" onClick={() => { setSelectedIssue(undefined); setSuggestion(undefined); }}>×</button></div>
      <p className="verification-issue-document">{selectedIssueInfo.document.versions.at(-1)?.filename} · {selectedIssueInfo.document.document_type}</p>
      {selectedIssueInfo.verification.issues.length > 1 && <label className="verification-issue-select">Affected issue<select value={selectedIssueInfo.issue.id} onChange={(event) => { setSuggestion(undefined); setSelectedIssue({ documentId: selectedIssueInfo.document.id, issueId: event.target.value }); }}>{selectedIssueInfo.verification.issues.map((issue) => <option value={issue.id} key={issue.id}>{issue.field}{issue.resolved ? " (resolved)" : ""}</option>)}</select></label>}
      <dl className="verification-issue-values"><div><dt>Extracted value</dt><dd>{selectedIssueInfo.issue.extracted_value || "Not provided by verification service"}</dd></div><div><dt>Expected / matching value</dt><dd>{selectedIssueInfo.issue.expected_value || "Not provided by verification service"}</dd></div></dl>
      <p className="verification-issue-explanation">{selectedIssueInfo.issue.explanation}</p>
      <p className="verification-source">Source: {selectedIssueInfo.issue.source_document || selectedIssueInfo.document.versions.at(-1)?.filename || "Not provided"}{selectedIssueInfo.issue.page ? ` · Page ${selectedIssueInfo.issue.page}` : ""}</p>
      {selectedIssueInfo.issue.corrections.map((correction, index) => <div className="verification-correction-history" key={`${correction.confirmed_at}-${index}`}><strong>Importer-confirmed correction</strong><p>{correction.original_value} → {correction.suggested_value}</p><small>{formatDate(correction.confirmed_at)}</small></div>)}
      {selectedIssueInfo.issue.human_reviews.map((item) => <div className="verification-review-history" key={item.id}><strong>Human verification · {item.status.toLowerCase().replace("_", " ")}</strong><p>{item.reviewer ? `Reviewer: ${item.reviewer}` : "Reviewer assignment pending"}</p><p>Fee paid: {formatMoney(item.fee, item.currency)}</p>{item.comments && <p>{item.comments}</p>}{item.corrected_result && <p>Corrected result: {item.corrected_result}</p>}{item.status !== "COMPLETED" && item.status !== "CANCELLED" && <button className="text-button" onClick={() => void refreshReview(item.id)} disabled={busy}>Refresh review status</button>}</div>)}
      {!selectedIssueInfo.issue.resolved && <div className="verification-resolution-actions">
        <section><h3>AI correction</h3><p>AI suggestions use the document evidence. Your uploaded file is never edited.</p><button className="secondary" onClick={() => void requestSuggestion()} disabled={busy || !verificationOn}>{busy && !suggestion ? "Working…" : "Suggest a correction"}</button>
          {suggestion && <div className="verification-suggestion"><p><strong>Original:</strong> {suggestion.originalValue}</p><p><strong>Suggested:</strong> {suggestion.suggestedValue}</p><p>{suggestion.explanation}</p><button className="primary" onClick={() => void confirmCorrection()} disabled={busy}>Confirm and apply correction</button></div>}
        </section>
        <section><h3>Human verification · paid</h3><p>A professional reviews this issue. The fee is shown before you pay.</p><button className="secondary" onClick={() => void loadReviewQuote(selectedIssueInfo.document, selectedIssueInfo.verification, selectedIssueInfo.issue)} disabled={busy || !requirements?.human_review_available}>{requirements?.human_review_available ? "Get review fee" : "Not available yet"}</button></section>
      </div>}
      {error && <p className="verification-alert" role="alert">{error}</p>}
    </section></div>}

    {review && <div className="modal-backdrop" onClick={() => setReview(undefined)}><section className="modal" role="dialog" aria-modal="true" aria-labelledby="review-quote-title" onClick={(event) => event.stopPropagation()}>
      <div className="modal-top"><div><span className="kicker">PAID HUMAN VERIFICATION</span><h2 id="review-quote-title">Review fee</h2><p>Charged by Tradexa. The review starts once payment succeeds.</p></div><button aria-label="Close fee quote" onClick={() => setReview(undefined)}>×</button></div>
      <div className="verification-review-fee"><span>Professional review</span><strong>{formatMoney(review.fee, review.currency)}</strong></div>
      <label className="verification-type">Pay with<select value={review.method} onChange={(event) => setReview({ ...review, method: event.target.value as PaymentMethod })}>{PAYMENT_METHODS.map((method) => <option key={method}>{method}</option>)}</select></label>
      {error && <p className="verification-alert" role="alert">{error}</p>}
      <button className="primary full" onClick={() => void payForReview()} disabled={busy}>{busy ? "Processing payment…" : `Pay ${formatMoney(review.fee, review.currency)} and request review`}</button>
    </section></div>}
    {preview && <FilePreview file={preview.file} name={preview.name} onClose={() => setPreview(undefined)}/>}
  </>;
}
