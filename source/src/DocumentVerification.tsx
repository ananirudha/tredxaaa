import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError, type PaymentMethod } from "./api";
import { FilePreview, LegacyDataNotice, Pill, verificationTone } from "./clearanceUi";
import {
  REQUEST_LABELS, VERIFICATION_LABELS, dismissLegacyNotice, errorText, formatDate, formatMoney, formatSize,
  hasLegacyBrowserData, startPolling, tradeApi, waitForJob,
  type DocumentList, type Exporter, type ImportRequest, type ImportRequestInput, type Issue, type IssueKind, type Requirements,
  type TradeDocument, type Verification,
} from "./tradeApi";
import { CheckMethodChoice, HumanCheckRequestForm, HumanCheckRequestList, useHumanCheckConfig, useMyHumanChecks, type CheckMethod, type CheckableDocument } from "./humanCheck/HumanCheckRequester";

const ACCEPT = ".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png";
const PAYMENT_METHODS: PaymentMethod[] = ["bKash", "Nagad", "Debit/Credit card"];
const EMPTY_REQUEST: ImportRequestInput = { title: "", hs_code: "", quantity: "", unit: "", origin_country: "", port_of_entry: "", exporter_name: "", exporter_country: "" };

type UploadStatus = "Selected" | "Uploading" | "Uploaded" | "Failed";
/** A file chosen in this session. Once stored, the server's document takes its place. */
type UploadCard = {
  id: string; file: File; documentType: string; status: UploadStatus; progress: number;
  error?: string; retryable: boolean; replaceId?: string; replaceName?: string; documentId?: string;
};
type IssueRef = { documentId: string; issueId?: string };
type Suggestion = { jobId: string; originalValue: string; suggestedValue: string; explanation: string };
type ReviewDraft = { documentId: string; verificationId?: string; issueId?: string; fee: number; currency: string; method: PaymentMethod; key: string };

function StatusBadge({ verification }: { verification: Verification | null }) {
  if (!verification) return <Pill tone="slate">Not verified yet</Pill>;
  return <Pill tone={verificationTone(verification.status)}>{VERIFICATION_LABELS[verification.status]}</Pill>;
}

const ISSUE_KIND_LABELS: Record<IssueKind, string> = {
  mismatch: "Mismatch between documents", missing: "Missing information", type: "Wrong document type", rule: "Trade rule check",
};
const ALLOWED_EXTENSIONS = /\.(pdf|jpe?g|png)$/i;
const ALLOWED_TYPES = ["application/pdf", "image/jpeg", "image/png"];
/** Client-side check before upload; the server checks the file contents again. */
function fileProblem(file: File, maxBytes: number): string | undefined {
  if (!ALLOWED_EXTENSIONS.test(file.name) || (file.type && !ALLOWED_TYPES.includes(file.type))) return "Unsupported format. Choose a PDF, JPG, JPEG or PNG file.";
  if (file.size === 0) return "This file is empty. Choose another file.";
  if (file.size > maxBytes) return `This file is larger than ${formatSize(maxBytes)}.`;
  return undefined;
}
function EyeIcon() {
  return <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/></svg>;
}
function TrashIcon() {
  return <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6"/></svg>;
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
export function DocumentVerification({ onFindAgent, initialRequestId }: { onFindAgent: (importRequestId: string, hasAgent: boolean) => void; initialRequestId?: string }) {
  const [requirements, setRequirements] = useState<Requirements>();
  const [requests, setRequests] = useState<ImportRequest[]>();
  const [selectedId, setSelectedId] = useState(initialRequestId ?? "");
  const [creating, setCreating] = useState(false);
  const [list, setList] = useState<DocumentList>();
  const listRef = useRef<DocumentList | undefined>(undefined);
  const [documentType, setDocumentType] = useState("");
  const [cards, setCards] = useState<UploadCard[]>([]);
  const [uploading, setUploading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [search, setSearch] = useState("");
  const [historyOpen, setHistoryOpen] = useState<string>();
  const [selectedIssue, setSelectedIssue] = useState<IssueRef>();
  const [suggestion, setSuggestion] = useState<Suggestion>();
  const [review, setReview] = useState<ReviewDraft>();
  const [preview, setPreview] = useState<{ file: Blob; name: string }>();
  const [legacy, setLegacy] = useState(false);
  const pickerRef = useRef<HTMLInputElement>(null);
  const [checkMethod, setCheckMethod] = useState<CheckMethod>("AI");
  const humanCheckConfig = useHumanCheckConfig();
  const humanChecks = useMyHumanChecks(selectedId || undefined);

  useEffect(() => { listRef.current = list; }, [list]);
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
  const engine = requirements?.verification_engine ?? null;
  const verificationOn = Boolean(requirements?.verification_available);
  const maxBytes = requirements?.max_file_bytes ?? 20 * 1024 * 1024;

  const selectedIssueInfo = useMemo(() => {
    if (!selectedIssue) return undefined;
    const document = documents.find((item) => item.id === selectedIssue.documentId);
    const verification = document?.verification;
    if (!document || !verification) return undefined;
    const issue = selectedIssue.issueId ? verification.issues.find((item) => item.id === selectedIssue.issueId) : undefined;
    return { document, verification, issue };
  }, [documents, selectedIssue]);

  const issues = documents.flatMap((document) => document.verification?.issues ?? []);
  const resolvedIssues = issues.filter((issue) => issue.resolved).length;
  const verifiedCount = documents.filter((document) => document.verification?.status === "VERIFIED").length;
  const issuesCount = documents.filter((document) => document.verification?.status === "ISSUES_FOUND").length;
  const missingTypes = list?.missing_types ?? [];
  const pendingCount = missingTypes.length + documents.filter((document) => !document.verification || document.verification.status === "PENDING_REVIEW" || document.verification.status === "FAILED").length;
  const hasSubmitted = Boolean(request?.submitted_at);
  const uploadingAny = uploading || cards.some((card) => card.status === "Uploading");
  const unfinished = documents.filter((document) => !document.verification || document.verification.status === "FAILED");
  const failedRun = documents.find((document) => document.verification?.status === "FAILED")?.verification;
  const lastChecked = documents.map((document) => document.verification?.recorded_at).filter((value): value is string => Boolean(value)).sort().at(-1);
  const pendingUploads = cards.filter((card) => card.status === "Selected" || (card.status === "Failed" && card.retryable));

  const agentAccessBlocker = ((): string | undefined => {
    if (!request) return "Create an import request, upload its documents and verify them.";
    if (request.assignment) return undefined;
    if (closed) return `This import request is ${REQUEST_LABELS[request.status].toLowerCase()}.`;
    if (missingTypes.length > 0) return `Upload the remaining required documents (${missingTypes.length}), then start AI verification.`;
    if (!verificationOn) return hasSubmitted ? undefined : "Submit the uploaded documents.";
    if (!hasSubmitted) return "Start AI verification of the uploaded documents.";
    if (processing) return "AI verification is in progress.";
    if (unfinished.length > 0) return `${unfinished.length} document${unfinished.length === 1 ? " hasn't" : "s haven't"} been verified yet. Start AI verification again.`;
    return undefined;
  })();
  const openIssues = issues.length - resolvedIssues;
  const checkable = documents.flatMap((document): CheckableDocument[] => {
    const current = document.versions.find((version) => version.id === document.current_version_id);
    return current ? [{ id: document.id, versionId: current.id, label: document.document_type, filename: current.filename, size: current.size, version: current.version }] : [];
  });

  const patchCard = (id: string, change: Partial<UploadCard>) => setCards((current) => current.map((card) => card.id === id ? { ...card, ...change } : card));

  /** Chosen files become cards; nothing is sent until the importer presses Upload. */
  const selectFiles = (files: FileList | null, type = documentType, replace?: TradeDocument) => {
    if (!files?.length) return;
    setError("");
    setNotice("");
    const chosen = replace ? [files[0]] : Array.from(files);
    setCards((current) => [...current, ...chosen.map((file): UploadCard => {
      const problem = fileProblem(file, maxBytes);
      return {
        id: crypto.randomUUID(), file, documentType: replace?.document_type ?? type, progress: 0,
        status: problem ? "Failed" : "Selected", error: problem, retryable: !problem,
        replaceId: replace?.id, replaceName: replace?.versions.at(-1)?.filename,
      };
    })]);
  };

  const uploadCard = async (card: UploadCard) => {
    if (!request) return;
    patchCard(card.id, { status: "Uploading", progress: 0, error: undefined });
    const before = new Set(listRef.current?.documents.map((document) => document.id));
    try {
      const next = await tradeApi.uploadWithProgress(request.id, card.documentType, card.file,
        (fraction) => patchCard(card.id, { progress: Math.min(99, Math.round(fraction * 100)) }), card.replaceId);
      listRef.current = next;
      setList(next);
      const documentId = card.replaceId ?? next.documents.find((document) => !before.has(document.id))?.id;
      patchCard(card.id, { status: "Uploaded", progress: 100, documentId });
    } catch (uploadError) {
      // A file the server refused (type, size, empty) has to be replaced; anything else may be retried.
      const refused = uploadError instanceof ApiError && [400, 413, 415, 422].includes(uploadError.status);
      patchCard(card.id, { status: "Failed", progress: 0, error: errorText(uploadError, "The file could not be uploaded."), retryable: !refused });
    }
  };

  const uploadAll = async (only?: UploadCard) => {
    setUploading(true);
    setError("");
    setNotice("");
    for (const card of only ? [only] : pendingUploads) await uploadCard(card);
    setUploading(false);
    void loadRequests();
  };

  const removeCard = (card: UploadCard) => setCards((current) => current.filter((item) => item.id !== card.id));

  const removeDocument = (document: TradeDocument) => {
    const name = document.versions.at(-1)?.filename ?? document.document_type;
    if (!window.confirm(`Remove ${name} (${document.document_type}) from this import request? Its versions and verification history stay on record.`)) return;
    void run(async () => {
      await tradeApi.removeDocument(document.id);
      setCards((current) => current.filter((card) => card.documentId !== document.id));
    }, `${name} was removed.`);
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

  const startVerification = async () => {
    if (!request) return;
    setStarting(true);
    setError("");
    setNotice("");
    try {
      const validation = await tradeApi.validateDocuments(request.id);
      if (!validation.complete) {
        setList((current) => current && { ...current, missing_types: validation.missing_types });
        throw new Error(validation.message ?? "Please upload all required documents before starting AI verification.");
      }
      const result = await tradeApi.submit(request.id);
      setRequests((current) => current?.map((item) => item.id === request.id ? result.import_request : item));
      setNotice(result.jobs.length ? "AI verification started. Each document's result appears in the table below when it's ready." : "Documents submitted.");
    } catch (startError) {
      setError(errorText(startError, "AI verification could not be started."));
    } finally {
      setStarting(false);
      void loadDocuments();
    }
  };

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
    if (!selectedIssueInfo?.issue) return;
    setSuggestion(undefined);
    const job = await waitForJob((await tradeApi.suggest(selectedIssueInfo.verification.id, selectedIssueInfo.issue.id)).id);
    if (job.status !== "SUCCEEDED" || !job.result) throw new Error(job.error_message || "No correction could be suggested. Try again.");
    setSuggestion({ jobId: job.id, originalValue: job.result.originalValue, suggestedValue: job.result.suggestedValue, explanation: job.result.explanation });
  });

  const confirmCorrection = () => run(async () => {
    if (!selectedIssueInfo?.issue || !suggestion) return;
    const job = await waitForJob((await tradeApi.confirm(selectedIssueInfo.verification.id, selectedIssueInfo.issue.id, suggestion.jobId)).id);
    if (job.status !== "SUCCEEDED") throw new Error(job.error_message || "The correction could not be confirmed.");
    setSuggestion(undefined);
    setSelectedIssue(undefined);
  }, "Correction confirmed. Your original file is unchanged; the correction is kept in the verification history.");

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

  const closeIssue = () => { setSelectedIssue(undefined); setSuggestion(undefined); };
  const rows = documents.filter((document) => `${document.document_type} ${document.versions.at(-1)?.filename ?? ""}`.toLowerCase().includes(search.toLowerCase()));
  const storedCards = documents.filter((document) => !cards.some((card) => card.documentId === document.id));
  const engineNote = engine === "local"
    ? <> Checks run on Tradexa's built-in engine: PDF text{requirements?.ocr_available ? " and OCR" : ""}, document identification, field extraction and cross-document comparison.{requirements && !requirements.ocr_available && <strong> OCR isn't installed on this server, so scanned PDFs and photos are marked Pending Review.</strong>}</>
    : engine === "external" ? <> Checks run on the connected AI verification service.</>
    : requirements ? <strong> AI verification isn't connected yet: documents are stored on Tradexa and stay Pending Review.</strong> : null;

  return <>
    <div className="page-title verification-page-title">
      <div><div className="eyebrow">IMPORT DOCUMENTS</div><h1>Document Verification</h1><p>Upload trade documents for each import request, review evidence-backed checks, and keep every version and correction.</p></div>
    </div>
    <div className="verification-disclaimer" role="note">AI verification assists document review. It does not prove authenticity or constitute official Customs approval.{engineNote}</div>
    {legacy && <LegacyDataNotice onDismiss={() => { dismissLegacyNotice(); setLegacy(false); }}/>}
    {error && <div className="verification-alert" role="alert">{error}</div>}
    {notice && <p className="profile-saved" role="status">{notice}</p>}

    <section className="panel trade-request-bar">
      <label className="verification-request-ref">Import request
        <select value={selectedId} onChange={(event) => { setSelectedId(event.target.value); setCards([]); setNotice(""); }} disabled={!requests?.length || uploadingAny}>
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
        <article><span>Unresolved issues</span><strong>{openIssues}</strong></article>
        <article><span>Resolved issues</span><strong>{resolvedIssues}</strong></article>
      </section>
      {!closed && <section className="verification-upload panel" aria-labelledby="upload-title">
        <div><span className="verification-upload-icon"><UploadIcon/></span><div><h2 id="upload-title">Add import documents</h2><p>PDF, JPG, JPEG or PNG · up to {formatSize(maxBytes)} each · several files per type allowed · every version is kept</p></div></div>
        <label className="verification-type">Document type
          <select value={documentType} onChange={(event) => setDocumentType(event.target.value)}>{requirements?.all_types.map((type) => <option key={type} value={type}>{type === "Other" ? "Other (Optional)" : type}{list?.required_types.includes(type) && list.missing_types.includes(type) ? " (required)" : ""}</option>)}</select>
        </label>
        <label className="secondary verification-file-picker"><FileIcon/>Choose Files<input ref={pickerRef} type="file" accept={ACCEPT} multiple onChange={(event) => { selectFiles(event.currentTarget.files); event.currentTarget.value = ""; }}/></label>
        <button className="primary" onClick={() => void uploadAll()} disabled={uploadingAny || pendingUploads.length === 0}><UploadIcon/>{uploadingAny ? "Uploading…" : pendingUploads.length > 1 ? `Upload ${pendingUploads.length} files` : "Upload"}</button>
        <div className="verification-upload-cards" aria-live="polite">
          {cards.map((card) => <article className={`verification-upload-card ${card.status.toLowerCase()}`} key={card.id}>
            <span className={`verification-upload-card-icon ${card.status === "Uploaded" ? "success" : card.status === "Failed" ? "failed" : ""}`}>{card.status === "Uploaded" ? <CheckIcon/> : <FileIcon/>}</span>
            <div className="verification-upload-card-details">
              <strong title={card.file.name}>{card.file.name}</strong>
              <span>{card.documentType}{card.replaceName ? ` · replaces ${card.replaceName}` : ""} · {formatSize(card.file.size)} · {card.status === "Uploading" && card.progress >= 99 ? "Saving…" : card.status}</span>
              {(card.status === "Uploading" || card.status === "Uploaded") && <div className="verification-upload-card-progress"><progress max={100} value={card.progress} aria-label={`Upload progress for ${card.file.name}`}/><small>{card.progress}%</small></div>}
              {card.error && <small role="alert">{card.error}</small>}
            </div>
            <div className="verification-upload-card-actions">
              {card.status === "Failed" && card.retryable && <button className="text-button" onClick={() => void uploadAll(card)} disabled={uploadingAny}>Retry</button>}
              {card.status !== "Uploading" && card.status !== "Uploaded" && <button className="verification-icon-action" onClick={() => setPreview({ file: card.file, name: card.file.name })} aria-label={`Preview ${card.file.name}`} title="Preview" disabled={!ALLOWED_EXTENSIONS.test(card.file.name)}><EyeIcon/></button>}
              {card.status === "Uploaded" && card.documentId && <>
                <button className="verification-icon-action" onClick={() => { const document = documents.find((item) => item.id === card.documentId); if (document) void viewFile(document); }} aria-label={`Preview ${card.file.name}`} title="Preview"><EyeIcon/></button>
                <button className="verification-icon-action" onClick={() => { const document = documents.find((item) => item.id === card.documentId); if (document) removeDocument(document); }} aria-label={`Remove ${card.file.name}`} title="Remove" disabled={busy}><TrashIcon/></button>
              </>}
              {card.status !== "Uploading" && card.status !== "Uploaded" && <button className="verification-icon-action" onClick={() => removeCard(card)} aria-label={`Remove ${card.file.name}`} title="Remove">×</button>}
            </div>
          </article>)}
          {storedCards.map((document) => {
            const latest = document.versions.at(-1);
            return <article className="verification-upload-card uploaded" key={document.id}>
              <span className="verification-upload-card-icon success"><CheckIcon/></span>
              <div className="verification-upload-card-details">
                <strong title={latest?.filename}>{latest?.filename ?? document.document_type}</strong>
                <span>{document.document_type} · {latest ? formatSize(latest.size) : "—"} · Uploaded{document.versions.length > 1 ? ` · version ${latest?.version}` : ""}</span>
              </div>
              <div className="verification-upload-card-actions">
                <button className="verification-icon-action" onClick={() => void viewFile(document)} aria-label={`Preview ${latest?.filename ?? document.document_type}`} title="Preview"><EyeIcon/></button>
                <label className="verification-replace" title="Choose a replacement file">Replace<input type="file" accept={ACCEPT} onChange={(event) => { selectFiles(event.currentTarget.files, document.document_type, document); event.currentTarget.value = ""; }}/></label>
                <button className="verification-icon-action" onClick={() => removeDocument(document)} aria-label={`Remove ${latest?.filename ?? document.document_type}`} title="Remove" disabled={busy || uploadingAny}><TrashIcon/></button>
              </div>
            </article>;
          })}
        </div>
      </section>}

      {!closed && <CheckMethodChoice value={checkMethod} onChange={setCheckMethod} fee={humanCheckConfig.config?.fee_per_file} currency={humanCheckConfig.config?.currency}/>}
      {!closed && checkMethod === "HUMAN" && <HumanCheckRequestForm documents={checkable} requests={humanChecks.requests} config={humanCheckConfig.config} onSubmitted={() => void humanChecks.reload()}
        intro={humanCheckConfig.error || "Select the uploaded files a C&F professional should check and correct."}/>}
      {!closed && checkMethod === "AI" && <section className="panel verification-start" aria-live="polite" aria-labelledby="start-title">
        <div>
          <h2 id="start-title">{missingTypes.length === 0 ? "All required documents are uploaded" : "Required documents are missing"}</h2>
          {missingTypes.length > 0
            ? <><p>Please upload all required documents before starting AI verification. Missing documents are listed here.</p>
              <ul className="verification-missing-list">{missingTypes.map((type) => <li key={type}><span>{type}</span><button className="text-button" onClick={() => { setDocumentType(type); pickerRef.current?.click(); }} disabled={uploadingAny}>Choose file</button></li>)}</ul></>
            : processing ? <p className="verification-processing" role="status"><span className="verification-spinner" aria-hidden="true"/>Processing: reading each document, identifying it, extracting its fields and comparing them across documents.</p>
            : failedRun ? <p className="verification-run-error">The last verification didn't finish{failedRun.job_error ? `: ${failedRun.job_error}` : "."} Start it again to retry.</p>
            : <p>{!verificationOn ? "Verification isn't available yet; you can still submit the documents." : lastChecked ? `Last checked ${formatDate(lastChecked)}. Start again after you add or replace documents.` : "Verification starts only when you press the button."}</p>}
        </div>
        <button className="primary" onClick={() => void startVerification()} disabled={starting || processing || uploadingAny || missingTypes.length > 0 || !list}>
          {processing ? "Verifying…" : starting ? "Starting…" : verificationOn ? "Start AI Verification" : "Submit documents"}
        </button>
      </section>}

      <section className="panel verification-results">
        <div className="verification-results-head"><div><h2>Verification results</h2><p>Only documents that pass every applicable check are shown as Verified.</p></div><label className="small-search"><span className="sr-only">Search uploaded documents</span><input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search documents"/></label></div>
        {!list ? <p className="verification-empty" role="status">Loading documents…</p> : rows.length === 0 && missingTypes.length === 0
          ? <p className="verification-empty">No documents uploaded for this request yet.</p>
          : <div className="verification-table-wrap"><table className="verification-table">
            <thead><tr><th>Document</th><th>Verification Status</th><th>Issues Found</th><th>Action</th></tr></thead>
            <tbody>{rows.flatMap((document) => {
              const latest = document.versions.at(-1);
              const verification = document.verification;
              const total = verification?.issues.length ?? 0;
              const unresolved = verification?.issues.filter((issue) => !issue.resolved).length ?? 0;
              const reason = verification?.status === "PENDING_REVIEW" ? verification.notes.find((note) => !note.startsWith("Checks run") && !note.startsWith("Text read")) : undefined;
              const row = <tr key={document.id}>
                <td><div className="verification-file-cell"><span className={`file-tile ${verification?.status === "ISSUES_FOUND" ? "red" : verification?.status === "VERIFIED" ? "green" : "blue"}`}><FileIcon/></span><div><strong>{document.document_type}</strong>{verification?.identified_document_type && <small>Identified as: {verification.identified_document_type}</small>}{latest && <p>{latest.filename} · {formatSize(latest.size)} · {document.versions.length} version{document.versions.length === 1 ? "" : "s"}</p>}</div></div></td>
                <td><StatusBadge verification={verification}/>{verification?.job_error && <p className="verification-row-error">{verification.job_error}</p>}{reason && <p className="verification-row-error">{reason}</p>}</td>
                <td>{!verification || verification.status === "PROCESSING" ? "—" : total === 0 ? "None" : `${unresolved} open${total > unresolved ? ` · ${total - unresolved} resolved` : ""}`}</td>
                <td><div className="verification-row-actions">
                  <button className="text-button" onClick={() => void viewFile(document)}>View file</button>
                  {total > 0
                    ? <button className="text-button" onClick={() => setSelectedIssue({ documentId: document.id, issueId: (verification?.issues.find((issue) => !issue.resolved) ?? verification?.issues[0])?.id })}>View issues ({total})</button>
                    : <button className="text-button" onClick={() => setSelectedIssue({ documentId: document.id })} disabled={!verification || verification.status === "PROCESSING"}>Details</button>}
                  <button className="text-button" onClick={() => setHistoryOpen(historyOpen === document.id ? undefined : document.id)}>{historyOpen === document.id ? "Hide history" : "History"}</button>
                  {verificationOn && hasSubmitted && !closed && verification && verification.status !== "PROCESSING" && <button className="text-button" disabled={busy || processing} onClick={() => void run(() => tradeApi.verify(document.id), "Verification of this document started.")}>Verify again</button>}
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
            {missingTypes.map((type) => <tr key={`missing-${type}`}><td><div className="verification-file-cell"><span className="file-tile blue"><FileIcon/></span><div><strong>{type}</strong><p>Not uploaded yet</p></div></div></td><td><Pill tone="amber">Required</Pill></td><td>—</td><td>{!closed && <button className="text-button" onClick={() => { setDocumentType(type); pickerRef.current?.click(); }} disabled={uploadingAny}>Choose file</button>}</td></tr>)}
            </tbody>
          </table></div>}
      </section>
      <HumanCheckRequestList requests={humanChecks.requests} error={humanChecks.error}/>
      {agentAccessBlocker
        ? <section className="verification-next-step locked" aria-live="polite">
          <div><span className="eyebrow">NEXT STEP</span><h2><LockIcon/>Complete document verification to access C&amp;F Agents.</h2><p>{agentAccessBlocker}</p></div>
          <button className="primary" disabled aria-disabled="true"><LockIcon/>Find C&amp;F Agent</button>
        </section>
        : <section className="verification-next-step" aria-live="polite">
          <div><span className="eyebrow">NEXT STEP</span><h2>{request.assignment ? `Your C&F agent: ${request.assignment.agent_company}` : "Document verification is complete"}</h2><p>{request.assignment ? "Follow the clearance progress on the Clearance page." : openIssues > 0 ? `${openIssues} issue${openIssues === 1 ? " is" : "s are"} still open. You can resolve ${openIssues === 1 ? "it" : "them"} first, or continue: your C&F agent sees the same results.` : "Find an agent and authorize them for this import request."}</p></div>
          <button className="primary" onClick={() => onFindAgent(request.id, Boolean(request.assignment))}>{request.assignment ? "View clearance" : "Find C&F Agent"}</button>
        </section>}
    </>}
    {requests && requests.length === 0 && !creating && <section className="verification-next-step"><div><span className="eyebrow">GET STARTED</span><h2>Create your first import request</h2><p>Each import request gets a Tradexa reference. Upload its documents, verify them and authorize a C&amp;F agent.</p></div><button className="primary" onClick={() => setCreating(true)} disabled={!requirements}>New import request</button></section>}

    {selectedIssueInfo && <div className="modal-backdrop" onClick={closeIssue}><section className="modal verification-issue-modal" role="dialog" aria-modal="true" aria-labelledby="verification-issue-title" onClick={(event) => event.stopPropagation()}>
      <div className="modal-top"><div><span className="kicker">{selectedIssueInfo.issue ? (selectedIssueInfo.issue.kind ? ISSUE_KIND_LABELS[selectedIssueInfo.issue.kind].toUpperCase() : "DOCUMENT ISSUE") : "VERIFICATION DETAILS"}</span><h2 id="verification-issue-title">{selectedIssueInfo.issue?.field ?? selectedIssueInfo.document.document_type}</h2></div><button aria-label="Close issue details" onClick={closeIssue}>×</button></div>
      <p className="verification-issue-document">{selectedIssueInfo.document.versions.at(-1)?.filename} · {selectedIssueInfo.document.document_type} · <StatusBadge verification={selectedIssueInfo.verification}/></p>
      {selectedIssueInfo.verification.issues.length > 1 && <label className="verification-issue-select">Issue<select value={selectedIssueInfo.issue?.id ?? ""} onChange={(event) => { setSuggestion(undefined); setSelectedIssue({ documentId: selectedIssueInfo.document.id, issueId: event.target.value }); }}>{selectedIssueInfo.verification.issues.map((issue) => <option value={issue.id} key={issue.id}>{issue.field}{issue.resolved ? " (resolved)" : ""}</option>)}</select></label>}
      {selectedIssueInfo.issue && <>
        <dl className="verification-issue-values"><div><dt>Extracted value</dt><dd>{selectedIssueInfo.issue.extracted_value || (selectedIssueInfo.issue.kind === "missing" ? "Not found in this document" : "Not provided")}</dd></div><div><dt>Expected / matching value</dt><dd>{selectedIssueInfo.issue.expected_value || (selectedIssueInfo.issue.kind === "missing" ? "No other document shows it" : "Not provided")}</dd></div></dl>
        <p className="verification-issue-explanation">{selectedIssueInfo.issue.explanation}</p>
        <p className="verification-source">Document: {selectedIssueInfo.document.versions.at(-1)?.filename}{selectedIssueInfo.issue.page ? ` · page ${selectedIssueInfo.issue.page}` : ""}{selectedIssueInfo.issue.source_document ? ` · Compared with: ${selectedIssueInfo.issue.source_document}` : ""}</p>
        {selectedIssueInfo.issue.corrections.map((correction, index) => <div className="verification-correction-history" key={`${correction.confirmed_at}-${index}`}><strong>Importer-confirmed correction</strong><p>{correction.original_value} → {correction.suggested_value}</p><small>{formatDate(correction.confirmed_at)} · the uploaded file is unchanged</small></div>)}
        {selectedIssueInfo.issue.human_reviews.map((item) => <div className="verification-review-history" key={item.id}><strong>Human verification · {item.status.toLowerCase().replace("_", " ")}</strong><p>{item.reviewer ? `Reviewer: ${item.reviewer}` : "Reviewer assignment pending"}</p><p>Fee paid: {formatMoney(item.fee, item.currency)}</p>{item.comments && <p>{item.comments}</p>}{item.corrected_result && <p>Corrected result: {item.corrected_result}</p>}{item.status !== "COMPLETED" && item.status !== "CANCELLED" && <button className="text-button" onClick={() => void refreshReview(item.id)} disabled={busy}>Refresh review status</button>}</div>)}
        {!selectedIssueInfo.issue.resolved && <div className="verification-resolution-actions">
          <section><h3>AI Correction</h3>
            {selectedIssueInfo.issue.can_suggest
              ? <><p>Suggestions come only from values in your other uploaded documents. Nothing changes until you confirm, and your uploaded file is never edited.</p><button className="secondary" onClick={() => void requestSuggestion()} disabled={busy || !verificationOn || Boolean(suggestion)}>{busy && !suggestion ? "Working…" : "Suggest a correction"}</button></>
              : <p>No other uploaded document shows this value, so Tradexa doesn't suggest one. Upload a corrected document or request human verification.</p>}
            {suggestion && <div className="verification-suggestion"><p><strong>Original value:</strong> {suggestion.originalValue}</p><p><strong>AI-suggested value:</strong> {suggestion.suggestedValue}</p><p>{suggestion.explanation}</p><div className="modal-actions"><button className="secondary" onClick={() => setSuggestion(undefined)} disabled={busy}>Reject</button><button className="primary" onClick={() => void confirmCorrection()} disabled={busy}>Confirm and apply correction</button></div></div>}
          </section>
          <section><h3>Human Verification (Paid)</h3><p>{requirements?.human_review_available ? "A professional reviews this issue. The fee is shown before you pay." : "Professional review isn't connected yet. No payment is taken."}</p><button className="secondary" onClick={() => void loadReviewQuote(selectedIssueInfo.document, selectedIssueInfo.verification, selectedIssueInfo.issue)} disabled={busy || !requirements?.human_review_available}>{requirements?.human_review_available ? "See review fee" : "Not available yet"}</button></section>
        </div>}
      </>}
      {Object.keys(selectedIssueInfo.verification.extracted_fields).length > 0 && <details className="verification-extracted" open={!selectedIssueInfo.issue}><summary>Values read from this document</summary><dl>{Object.entries(selectedIssueInfo.verification.extracted_fields).map(([key, field]) => <div key={key}><dt>{field.label}</dt><dd>{field.value}{field.page ? <small> · page {field.page}</small> : null}</dd></div>)}</dl></details>}
      {selectedIssueInfo.verification.notes.length > 0 && <ul className="verification-notes">{selectedIssueInfo.verification.notes.map((note) => <li key={note}>{note}</li>)}</ul>}
      <p className="verification-source">Checked {formatDate(selectedIssueInfo.verification.recorded_at)} by {selectedIssueInfo.verification.engine?.startsWith("tradexa-local") ? "Tradexa's built-in checks" : "the connected AI verification service"}. This is not a Customs decision and doesn't prove authenticity.</p>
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
