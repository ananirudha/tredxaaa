import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Icon } from "../components/Icon";
import { Badge, PageTitle } from "../components/ui";
import { AiConsentModal } from "../components/AiConsent";
import { ReviewBanner, ReviewModal } from "../components/HumanReview";
import { aiApi, processingErrorMessage, type AiStatus, type DocumentExtraction } from "../lib/ai";
import { apiLink, errorMessage } from "../lib/api";
import {
  ACCEPTED_TYPES,
  documentBadge,
  documentsApi,
  formatSize,
  MAX_UPLOAD_MB,
  REQUIREMENT_LABELS,
  type DocumentCategory,
  type DocumentType,
  type DocumentVersion,
  type Readiness,
  type Requirement,
  type TradeDocument,
  type UploadResult,
} from "../lib/documents";
import { formatDate, shipmentsApi, type ShipmentSummary } from "../lib/shipments";
import { isProblem, verificationApi, type Finding, type Verification } from "../lib/verification";
import { formatMoney, isOpen, reviewsApi, type Review, type ReviewOffer } from "../lib/reviews";
import type { Page } from "../types";

const CATEGORY_ICONS: Record<string, string> = { VERIFICATION_REPORTS: "shield" };
const CATEGORY_HINTS: Record<string, string> = {
  IMPORT_DOCUMENTS: "Payment, permit and insurance documents for this import.",
  EXPORT_DOCUMENTS: "Exporter-side documents will appear here once the Exporter workspace is available.",
  SHIPMENT_DOCUMENTS: "Invoice, packing list, transport and origin documents.",
  PRODUCT_CERTIFICATES: "Certificates and test reports for the goods.",
  VERIFICATION_REPORTS: "Tradexa will produce verification reports here once AI checks are available.",
  UNSORTED: "Uploaded files that still need a document type.",
};

type Row =
  | { kind: "document"; key: string; doc: TradeDocument; requirement?: Requirement }
  | { kind: "missing"; key: string; requirement: Requirement };

function UploadModal({ shipment, types, files: initialFiles, documentType, onClose, onDone }: {
  shipment: ShipmentSummary;
  types: DocumentType[];
  files: File[];
  documentType: string;
  onClose: () => void;
  onDone: () => void;
}) {
  const [files, setFiles] = useState<File[]>(initialFiles);
  const [type, setType] = useState(documentType);
  const [progress, setProgress] = useState<number | null>(null);
  const [results, setResults] = useState<UploadResult[] | null>(null);
  const [error, setError] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const tooBig = files.filter((file) => file.size > MAX_UPLOAD_MB * 1024 * 1024);

  const submit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!files.length || tooBig.length) return;
    setError("");
    setProgress(0);
    try {
      const response = await documentsApi.upload(shipment.id, files, type, setProgress);
      setResults(response.results);
      if (response.results.some((result) => result.ok)) onDone();
    } catch (uploadError) {
      setError(errorMessage(uploadError, "The upload failed."));
    } finally {
      setProgress(null);
    }
  };

  return <div className="modal-backdrop" onClick={onClose}><form className="modal upload-modal" onClick={(e) => e.stopPropagation()} onSubmit={submit}>
    <div className="modal-top"><div><span className="kicker">{shipment.reference}</span><h2>Upload documents</h2></div><button type="button" onClick={onClose}>×</button></div>
    {results ? <>
      <ul className="upload-results">{results.map((result, index) => <li key={`${result.filename}-${index}`} className={result.ok ? "ok" : "failed"}><Icon name={result.ok ? "check" : "alert"} size={14}/><div><strong>{result.filename}</strong><span>{result.ok ? `Uploaded as ${result.document?.document_type_name}` : result.error?.message}</span></div></li>)}</ul>
      <div className="modal-actions"><button type="button" className="primary" onClick={onClose}>Done</button></div>
    </> : <>
      <label>Document type<select value={type} onChange={(e) => setType(e.target.value)}>{types.filter((t) => t.uploadable).map((t) => <option key={t.code} value={t.code}>{t.code === "UNCLASSIFIED" ? "Not sure yet (choose later)" : t.name}</option>)}</select></label>
      <input ref={input} type="file" multiple accept={ACCEPTED_TYPES} hidden onChange={(e) => { setFiles(Array.from(e.target.files ?? [])); e.target.value = ""; }}/>
      <button type="button" className="upload-zone upload-picker" onClick={() => input.current?.click()}><Icon name="upload"/><strong>{files.length ? "Choose different files" : "Choose files"}</strong><span>PDF, JPG or PNG · {MAX_UPLOAD_MB}MB max each</span></button>
      {files.length > 0 && <ul className="upload-files">{files.map((file) => <li key={`${file.name}-${file.size}`}><span>{file.name}</span><small className={file.size > MAX_UPLOAD_MB * 1024 * 1024 ? "too-big" : ""}>{formatSize(file.size)}</small></li>)}</ul>}
      {tooBig.length > 0 && <p className="auth-error" role="alert">{tooBig.length === 1 ? `${tooBig[0].name} is` : `${tooBig.length} files are`} over {MAX_UPLOAD_MB} MB.</p>}
      {progress !== null && <div className="upload-progress"><div className="progress"><i style={{ width: `${Math.round(progress * 100)}%` }}/></div><span>{progress < 1 ? `Uploading ${Math.round(progress * 100)}%` : "Saving..."}</span></div>}
      <p className="modal-hint">Files are stored privately and are only shared with people you choose. Uploading does not check a document: AI verification is not available yet.</p>
      {error && <p className="auth-error" role="alert">{error}</p>}
      <div className="modal-actions"><button type="button" className="secondary" onClick={onClose}>Cancel</button><button className="primary" type="submit" disabled={!files.length || tooBig.length > 0 || progress !== null}>{progress !== null ? "Uploading..." : `Upload ${files.length || ""} ${files.length === 1 ? "file" : "files"}`.replace("  ", " ")}</button></div>
    </>}
  </form></div>;
}

function AiSection({ doc, ai, onAiChanged, onChanged }: { doc: TradeDocument; ai: AiStatus | null; onAiChanged: () => void; onChanged: () => void }) {
  const [data, setData] = useState<DocumentExtraction | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [consenting, setConsenting] = useState(false);
  const versionId = doc.current_version?.id;

  useEffect(() => {
    setError("");
    aiApi.extraction(doc.id).then(setData).catch(() => setData(null));
  }, [doc.id, versionId, doc.processing_status]);

  const run = async (action: () => Promise<unknown>) => {
    setBusy(true);
    setError("");
    try {
      await action();
      onChanged();
    } catch (actionError) {
      setError(errorMessage(actionError));
    } finally {
      setBusy(false);
    }
  };

  const status = doc.processing_status;
  const extraction = data?.extraction;
  const consented = !!ai?.consent?.current;
  let body: React.ReactNode;
  if (status === "QUEUED" || status === "PROCESSING") {
    body = <div className="ai-note"><Icon name="sparkle" size={15}/><p><strong>{status === "QUEUED" ? "Waiting for AI reading..." : "AI is reading this document..."}</strong> This usually takes a minute or two. You can leave this page.</p></div>;
  } else if (extraction && (status === "PROCESSED" || status === "REQUIRES_REUPLOAD")) {
    body = <>
      {status === "REQUIRES_REUPLOAD" && <div className="ai-note warn"><Icon name="alert" size={15}/><p><strong>AI could not read this file clearly.</strong> Upload a sharper scan or the original PDF.</p></div>}
      {extraction.suggested_type && <div className="ai-note"><Icon name="alert" size={15}/><p>This looks like a <strong>{extraction.suggested_type.name}</strong>, not a {doc.document_type_name}. <button className="text-button inline" disabled={busy} onClick={() => { void run(() => documentsApi.update(doc.id, { document_type: extraction.suggested_type!.code })); }}>Change type</button></p></div>}
      {extraction.fields.length > 0 && <div className="extracted"><strong>Read from the document</strong><dl>{extraction.fields.map((f) => <div key={f.key} title={f.quote ?? undefined}><dt>{f.label}</dt><dd>{f.value}{f.page ? <small> · p.{f.page}</small> : null}</dd></div>)}</dl></div>}
      {extraction.notes.length > 0 && <ul className="extracted-notes">{extraction.notes.map((note, i) => <li key={i}>{note}</li>)}</ul>}
      <p className="extracted-caption">Read by AI on {formatDate(extraction.created_at)}, as written in the document. The checks above compare these values with your other documents.</p>
      {consented && <button className="text-button" disabled={busy} onClick={() => { void run(() => aiApi.process(doc.id)); }}>Read again</button>}
    </>;
  } else if (status === "FAILED") {
    body = <div className="ai-note warn"><Icon name="alert" size={15}/><p><strong>AI reading failed.</strong> {processingErrorMessage(data?.job?.error_code)} {consented && <button className="text-button inline" disabled={busy} onClick={() => { void run(() => aiApi.process(doc.id)); }}>Try again</button>}</p></div>;
  } else if (!ai?.configured) {
    body = <div className="ai-note"><Icon name="sparkle" size={15}/><p><strong>AI reading is not available on this server yet.</strong> This file is stored privately and has not been read or checked.</p></div>;
  } else if (!consented) {
    body = <div className="ai-note"><Icon name="sparkle" size={15}/><p><strong>AI reading is off.</strong> {ai.can_manage ? <>Turn it on to have documents read automatically. <button className="text-button inline" onClick={() => setConsenting(true)}>Review and turn on</button></> : "Ask your account owner to turn it on in Profile settings."}</p></div>;
  } else {
    body = <div className="ai-note"><Icon name="sparkle" size={15}/><p><strong>Not read yet.</strong> <button className="text-button inline" disabled={busy} onClick={() => { void run(() => aiApi.process(doc.id)); }}>Read with AI</button></p></div>;
  }
  return <div className="ai-section">
    {body}
    {error && <p className="auth-error" role="alert">{error}</p>}
    {consenting && ai && <AiConsentModal status={ai} onClose={() => setConsenting(false)} onDone={() => { setConsenting(false); onAiChanged(); void run(() => aiApi.process(doc.id)); }}/>}
  </div>;
}

function ChecksSection({ doc, findings, onChanged }: { doc: TradeDocument; findings: Finding[]; onChanged: (v: Verification) => void }) {
  const [noteFor, setNoteFor] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => { setNoteFor(null); setNote(""); setError(""); }, [doc.id]);
  if (doc.processing_status !== "PROCESSED") return null;
  const problems = findings.filter(isProblem);
  const passed = findings.filter((f) => !isProblem(f));
  const accept = async (findingId: string) => {
    setBusy(true);
    setError("");
    try {
      onChanged(await verificationApi.acknowledge(findingId, note.trim()));
      setNoteFor(null);
      setNote("");
    } catch (ackError) {
      setError(errorMessage(ackError, "That could not be saved."));
    } finally {
      setBusy(false);
    }
  };
  if (!findings.length) return <div className="ai-note"><Icon name="shield" size={15}/><p><strong>Waiting for other documents.</strong> Tradexa checks this document once a related document (such as the packing list, bill of lading or LC) has been read.</p></div>;
  return <div className="checks">
    {problems.map((f) => {
      const [a, b] = f.evidence;
      return <div className={`check-card ${f.severity === "MISMATCH" ? "bad" : "warn"}`} key={f.id}>
        <strong>{f.title}</strong>
        <p>{f.message}</p>
        {a && b && <div className="compare"><div><span>{a.label}</span><strong>{a.value}</strong><small>{a.page ? `Page ${a.page}` : a.source === "shipment" ? "Entered by your team" : ""}</small></div><span className="not-equal">{f.severity === "MISMATCH" ? "≠" : "?"}</span><div><span>{b.label}</span><strong>{b.value}</strong><small>{b.page ? `Page ${b.page}` : b.source === "shipment" ? "Entered by your team" : ""}</small></div></div>}
        {f.severity === "MISMATCH"
          ? <small className="check-hint">Upload a corrected version of whichever document is wrong; the checks run again on their own. If you believe both are right, ask for a human review below.</small>
          : noteFor === f.id
            ? <form className="remove-confirm" onSubmit={(e) => { e.preventDefault(); void accept(f.id); }}><p>Why is this fine? The note is kept with the shipment.</p><input value={note} onChange={(e) => setNote(e.target.value)} placeholder="e.g. Same port, local spelling" maxLength={1000} required/><div><button type="button" className="secondary" onClick={() => setNoteFor(null)}>Cancel</button><button className="primary" disabled={busy || !note.trim()}>Accept</button></div></form>
            : <button className="text-button" onClick={() => { setNoteFor(f.id); setNote(""); }}>This is fine, accept with a note</button>}
      </div>;
    })}
    {passed.length > 0 && <ul className="checks-passed">{passed.map((f) => {
      const other = f.evidence.find((e) => e.document_id !== doc.id);
      return <li key={f.id}><Icon name="check" size={12}/><span>{f.accepted_in_review ? `${f.field_label}: difference with ${other?.label ?? "the other document"} accepted in review ${f.accepted_in_review}` : `${f.field_label}${other ? ` matches ${other.label}` : ""}${f.acknowledged ? " (accepted by your team)" : ""}`}</span></li>;
    })}</ul>}
    {error && <p className="auth-error" role="alert">{error}</p>}
  </div>;
}

type ReviewButton = { label: string; note: string; disabled: boolean; onClick: () => void };

function DocumentPanel({ doc, requirement, types, ai, findings, review, onVerification, onAiChanged, onChanged, onRemoved }: {
  doc: TradeDocument;
  review: ReviewButton;
  findings: Finding[];
  onVerification: (v: Verification) => void;
  ai: AiStatus | null;
  onAiChanged: () => void;
  requirement?: Requirement;
  types: DocumentType[];
  onChanged: () => void;
  onRemoved: () => void;
}) {
  const [versions, setVersions] = useState<DocumentVersion[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [confirmRemove, setConfirmRemove] = useState(false);
  const [progress, setProgress] = useState<number | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const [label, tone] = documentBadge(doc);
  const version = doc.current_version;

  useEffect(() => {
    setConfirmRemove(false);
    setError("");
    documentsApi.versions(doc.id).then(setVersions).catch(() => setVersions([]));
  }, [doc.id, doc.version_count]);

  const run = async (action: () => Promise<unknown>, fallback: string) => {
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (actionError) {
      setError(errorMessage(actionError, fallback));
    } finally {
      setBusy(false);
    }
  };

  const download = (versionId: string) => run(async () => {
    const link = await documentsApi.downloadLink(versionId);
    const anchor = document.createElement("a");
    anchor.href = apiLink(link.url);
    anchor.download = link.filename;
    anchor.rel = "noopener";
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
  }, "The download link could not be created.");

  const replace = (file: File) => run(async () => {
    if (file.size > MAX_UPLOAD_MB * 1024 * 1024) throw new Error(`Files can be up to ${MAX_UPLOAD_MB} MB.`);
    setProgress(0);
    try {
      await documentsApi.addVersion(doc.id, file, "", setProgress);
    } finally {
      setProgress(null);
    }
    onChanged();
  }, "The new version could not be uploaded.");

  return <aside className="verification-panel">
    <div className="verify-head"><span className={tone === "green" ? "success-symbol" : tone === "red" ? "warning-symbol" : "neutral-symbol"}><Icon name={tone === "green" ? "check" : tone === "red" ? "alert" : "file"}/></span><div><span>{doc.shipment_reference}</span><h2>{doc.document_type_name}</h2></div></div>
    <div className="doc-facts">
      <div><span>File</span><strong title={version?.original_filename}>{version?.original_filename ?? "—"}</strong></div>
      <div><span>Version</span><strong>v{version?.version_number ?? 1}{version ? ` · ${formatSize(version.size_bytes)}` : ""}</strong></div>
      <div><span>Uploaded</span><strong>{version ? `${formatDate(version.uploaded_at)}${version.uploaded_by ? ` by ${version.uploaded_by}` : ""}` : "—"}</strong></div>
      <div><span>Status</span><Badge tone={tone}>{label}</Badge></div>
      {requirement && <div><span>Checklist</span><strong>{REQUIREMENT_LABELS[requirement.requirement]}</strong></div>}
    </div>
    <ChecksSection doc={doc} findings={findings} onChanged={onVerification}/>
    <AiSection doc={doc} ai={ai} onAiChanged={onAiChanged} onChanged={onChanged}/>
    <label className="panel-field">Document type<select value={doc.document_type} disabled={busy} onChange={(e) => { const value = e.target.value; void run(async () => { await documentsApi.update(doc.id, { document_type: value }); onChanged(); }, "The type could not be changed."); }}>{types.filter((t) => t.uploadable).map((t) => <option key={t.code} value={t.code}>{t.code === "UNCLASSIFIED" ? "Not sure yet" : t.name}</option>)}</select></label>
    {progress !== null && <div className="upload-progress"><div className="progress"><i style={{ width: `${Math.round(progress * 100)}%` }}/></div><span>{Math.round(progress * 100)}%</span></div>}
    {error && <p className="auth-error" role="alert">{error}</p>}
    <input ref={fileInput} type="file" accept={ACCEPTED_TYPES} hidden onChange={(e) => { const file = e.target.files?.[0]; e.target.value = ""; if (file) void replace(file); }}/>
    {version && <button className="primary full" disabled={busy} onClick={() => { void download(version.id); }}><Icon name="download" size={15}/>Download</button>}
    <button className="secondary full panel-button" disabled={busy} onClick={() => fileInput.current?.click()}><Icon name="upload" size={15}/>Upload corrected version</button>
    <button className="secondary full human-review-button" disabled={review.disabled} onClick={review.onClick}><span><Icon name="users" size={15}/>{review.label}</span><strong>{review.note}</strong></button>
    {versions.length > 1 && <div className="version-list"><strong>Version history</strong>{versions.map((v) => <button key={v.id} disabled={busy} onClick={() => { void download(v.id); }}><span>v{v.version_number} · {v.original_filename}</span><small>{formatDate(v.uploaded_at)}{v.superseded_at ? "" : " · current"}</small></button>)}</div>}
    {confirmRemove
      ? <div className="remove-confirm"><p>Remove this document from the shipment? Its history stays in the audit log.</p><div><button className="secondary" onClick={() => setConfirmRemove(false)}>Keep</button><button className="danger" disabled={busy} onClick={() => { void run(async () => { await documentsApi.remove(doc.id); onRemoved(); }, "The document could not be removed."); }}>Remove</button></div></div>
      : <button className="text-button remove-link" onClick={() => setConfirmRemove(true)}>Remove document</button>}
    <p className="fineprint">AI verification assists review and does not replace customs or legal assessment.</p>
  </aside>;
}

function RequirementPanel({ shipmentId, requirement, onUpload, onChanged }: {
  shipmentId: string;
  requirement: Requirement;
  onUpload: () => void;
  onChanged: (readiness: Readiness) => void;
}) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  const [askNote, setAskNote] = useState(false);
  useEffect(() => { setAskNote(false); setNote(""); setError(""); }, [requirement.document_type]);

  const save = async (body: Parameters<typeof documentsApi.updateRequirement>[2]) => {
    setBusy(true);
    setError("");
    try {
      onChanged(await documentsApi.updateRequirement(shipmentId, requirement.document_type, body));
      setAskNote(false);
    } catch (saveError) {
      setError(errorMessage(saveError, "The checklist could not be updated."));
    } finally {
      setBusy(false);
    }
  };

  const conditional = requirement.requirement === "CONDITIONAL";
  return <aside className="verification-panel">
    <div className="verify-head"><span className="neutral-symbol"><Icon name="file"/></span><div><span>{REQUIREMENT_LABELS[requirement.requirement].toUpperCase()}</span><h2>{requirement.document_type_name}</h2></div></div>
    <p className="verify-summary">{requirement.needed ? "Not uploaded yet." : requirement.requirement === "OPTIONAL" ? "Optional. Upload it if you have it." : "Not needed for this shipment."}{requirement.condition ? ` Needed ${requirement.condition.charAt(0).toLowerCase()}${requirement.condition.slice(1)}` : ""}</p>
    {conditional && <div className="condition-box"><strong>Does this apply to this shipment?</strong><div><button className={requirement.condition_applies === true ? "active" : ""} disabled={busy} onClick={() => { void save({ condition_applies: true }); }}>Yes</button><button className={requirement.condition_applies === false ? "active" : ""} disabled={busy} onClick={() => { void save({ condition_applies: false }); }}>No</button></div>{requirement.condition_applies === null && <small>Counted as needed until you answer.</small>}</div>}
    {requirement.note && <div className="ai-note"><Icon name="alert" size={15}/><p>{requirement.note}</p></div>}
    {error && <p className="auth-error" role="alert">{error}</p>}
    {(requirement.needed || requirement.requirement === "OPTIONAL") && <button className="primary full" onClick={onUpload}><Icon name="upload" size={15}/>Upload {requirement.document_type_name}</button>}
    {!requirement.needed && requirement.requirement !== "CONDITIONAL" && <button className="secondary full panel-button" disabled={busy} onClick={() => { void save({ requirement: "REQUIRED" }); }}>Mark as needed</button>}
    {requirement.requirement === "REQUIRED" && (askNote
      ? <form className="remove-confirm" onSubmit={(e) => { e.preventDefault(); void save({ requirement: "NOT_APPLICABLE", note }); }}><p>Why isn't it needed? Your C&F agent will see this note.</p><input value={note} onChange={(e) => setNote(e.target.value)} placeholder="e.g. Sent by courier, no bill of lading" maxLength={1000} required/><div><button type="button" className="secondary" onClick={() => setAskNote(false)}>Cancel</button><button className="primary" disabled={busy || !note.trim()}>Save</button></div></form>
      : <button className="text-button remove-link" onClick={() => setAskNote(true)}>Not needed for this shipment</button>)}
    <p className="fineprint">{requirement.set_by === "USER" ? "Changed by your team. " : ""}{requirement.source ? "Tradexa default checklist: a starting point, not a legal determination. Confirm with your C&F agent." : ""}</p>
  </aside>;
}

export function Documents({ go, initialShipmentId }: { go: (page: Page) => void; initialShipmentId?: string }) {
  const [shipments, setShipments] = useState<ShipmentSummary[] | null>(null);
  const [shipmentId, setShipmentId] = useState("");
  const [categories, setCategories] = useState<DocumentCategory[]>([]);
  const [types, setTypes] = useState<DocumentType[]>([]);
  const [docs, setDocs] = useState<TradeDocument[]>([]);
  const [readiness, setReadiness] = useState<Readiness | null>(null);
  const [category, setCategory] = useState("IMPORT_DOCUMENTS");
  const [selected, setSelected] = useState("");
  const [search, setSearch] = useState("");
  const [error, setError] = useState("");
  const [uploading, setUploading] = useState<{ files: File[]; type: string } | null>(null);
  const [dragging, setDragging] = useState(false);
  const zoneInput = useRef<HTMLInputElement>(null);
  const [ai, setAi] = useState<AiStatus | null>(null);
  const [verification, setVerification] = useState<Verification | null>(null);
  const [reviews, setReviews] = useState<Review[]>([]);
  const [offer, setOffer] = useState<ReviewOffer | null>(null);
  const [ordering, setOrdering] = useState<{ id: string; name: string; related: { id: string; name: string }[] } | null | false>(false);
  useEffect(() => { reviewsApi.offer().then(setOffer).catch(() => setOffer(null)); }, []);
  const loadAi = useCallback(() => { aiApi.status().then(setAi).catch(() => setAi(null)); }, []);
  useEffect(() => { loadAi(); }, [loadAi]);

  useEffect(() => {
    Promise.all([shipmentsApi.list(), documentsApi.types()])
      .then(([page, catalogue]) => {
        setShipments(page.items);
        setShipmentId(page.items.find((item) => item.id === initialShipmentId)?.id || page.items.find((item) => item.is_priority)?.id || page.items[0]?.id || "");
        setCategories(catalogue.categories);
        setTypes(catalogue.types);
      })
      .catch((loadError) => { setError(errorMessage(loadError, "Documents could not be loaded.")); setShipments([]); });
  }, []);

  const load = useCallback(async () => {
    if (!shipmentId) return;
    try {
      const [page, ready, checks, shipmentReviews] = await Promise.all([documentsApi.list({ shipment_id: shipmentId }), documentsApi.readiness(shipmentId), verificationApi.get(shipmentId), reviewsApi.list(shipmentId).catch(() => [] as Review[])]);
      setDocs(page.items);
      setReviews(shipmentReviews);
      setReadiness(ready);
      setVerification(checks);
    } catch (loadError) {
      setError(errorMessage(loadError, "Documents could not be loaded."));
    }
  }, [shipmentId]);
  useEffect(() => { setSelected(""); void load(); }, [load]);
  // While AI is reading something, refresh every few seconds so results appear on their own.
  const working = docs.some((doc) => doc.processing_status === "QUEUED" || doc.processing_status === "PROCESSING");
  useEffect(() => {
    if (!working) return;
    const timer = window.setInterval(() => { void load(); }, 4000);
    return () => window.clearInterval(timer);
  }, [working, load]);

  const shipment = shipments?.find((item) => item.id === shipmentId);
  const requirementByType = useMemo(() => new Map(readiness?.requirements.map((r) => [r.document_type, r]) ?? []), [readiness]);
  const counts = useMemo(() => docs.reduce<Record<string, number>>((acc, doc) => ({ ...acc, [doc.category]: (acc[doc.category] ?? 0) + 1 }), {}), [docs]);
  const visibleCategories = categories.filter((c) => c.code !== "UNSORTED" || counts.UNSORTED);

  const rows: Row[] = useMemo(() => {
    const result: Row[] = [];
    const term = search.trim().toLowerCase();
    const matches = (...values: (string | null | undefined)[]) => !term || values.some((value) => value?.toLowerCase().includes(term));
    for (const requirement of readiness?.requirements.filter((r) => r.category === category) ?? []) {
      const typeDocs = docs.filter((doc) => doc.document_type === requirement.document_type);
      for (const doc of typeDocs) if (matches(doc.document_type_name, doc.current_version?.original_filename)) result.push({ kind: "document", key: doc.id, doc, requirement });
      if (!typeDocs.length && matches(requirement.document_type_name)) result.push({ kind: "missing", key: `req-${requirement.document_type}`, requirement });
    }
    for (const doc of docs.filter((d) => d.category === category && !requirementByType.has(d.document_type))) {
      if (matches(doc.document_type_name, doc.current_version?.original_filename)) result.push({ kind: "document", key: doc.id, doc });
    }
    return result;
  }, [readiness, docs, category, search, requirementByType]);

  const current = rows.find((row) => row.key === selected) ?? rows[0];
  const defaultType = current?.kind === "missing" ? current.requirement.document_type : current?.kind === "document" ? current.doc.document_type : "UNCLASSIFIED";
  const openUpload = (files: File[] = [], type = defaultType) => setUploading({ files, type: types.some((t) => t.code === type && t.uploadable) ? type : "UNCLASSIFIED" });
  const uploadButton = <button className="primary" disabled={!shipment || !!shipment.archived_at} onClick={() => openUpload()}><Icon name="upload" size={17}/>Upload documents</button>;

  if (shipments === null) return <PageTitle eyebrow="DOCUMENTS" title="Document Center" sub="Loading your documents..."/>;
  if (!shipment) return <>
    <PageTitle eyebrow="DOCUMENTS" title="Document Center" sub="Upload and organise the trade documents for each shipment."/>
    {error && <p className="auth-error page-error" role="alert">{error}</p>}
    <section className="panel empty-state"><Icon name="file" size={26}/><h2>Create a shipment first</h2><p>Documents belong to a shipment. Create one on the Shipments page, then upload its invoice, packing list and other documents here.</p><button className="primary" onClick={() => go("Shipments")}>Go to Shipments</button></section>
  </>;

  const categoryName = categories.find((c) => c.code === category)?.name ?? "Documents";
  const needed = readiness?.needed ?? 0;
  const pct = readiness?.readiness_percent ?? 0;
  const mismatches = verification?.findings.filter((f) => f.severity === "MISMATCH" && !f.acknowledged).length ?? 0;
  const openReview = reviews.find(isOpen);
  const latestReview = openReview ?? reviews.find((r) => r.status === "COMPLETED");
  const reviewButton = (doc: TradeDocument): ReviewButton => {
    // Documents this one disagrees with go into the same review, so the reviewer can see both sides.
    const relatedIds = new Set((verification?.findings ?? []).filter((f) => isProblem(f) && f.document_ids.includes(doc.id)).flatMap((f) => f.document_ids).filter((id) => id !== doc.id));
    const related = docs.filter((d) => relatedIds.has(d.id) && d.current_version).map((d) => ({ id: d.id, name: d.document_type_name }));
    const base = { label: "Request human review", onClick: () => setOrdering({ id: doc.id, name: doc.document_type_name, related }) };
    if (!offer) return { ...base, note: "", disabled: true };
    if (!offer.available) return { ...base, note: offer.reason ?? "Not available", disabled: true };
    if (openReview) return { ...base, label: `Review ${openReview.reference} is open`, note: "", disabled: true };
    if (shipment.archived_at) return { ...base, note: "Shipment archived", disabled: true };
    return { ...base, note: offer.per_document ? `${formatMoney(offer.per_document)} / document` : `${formatMoney(offer.full_set)} / shipment`, disabled: false };
  };
  const toCheck = verification?.findings.filter((f) => f.severity === "NEEDS_REVIEW" && !f.acknowledged).length ?? 0;
  const problemText = [mismatches ? ` · ${mismatches} mismatch${mismatches > 1 ? "es" : ""}` : "", toCheck ? ` · ${toCheck} to check` : ""].join("");

  return <>
    <PageTitle eyebrow={shipment.reference} title="Document Center" sub="Upload each shipment's trade documents once. Files are stored privately and versioned, read by AI with your consent, and checked against each other." action={<div className="page-actions">
      <select className="shipment-picker" aria-label="Choose shipment" value={shipmentId} onChange={(e) => setShipmentId(e.target.value)}>{shipments.map((item) => <option key={item.id} value={item.id}>{item.is_priority ? "★ " : ""}{item.reference} · {item.title}</option>)}</select>
      {uploadButton}
    </div>}/>
    {error && <p className="auth-error page-error" role="alert">{error}</p>}
    <div className="doc-progress" title={readiness?.formula}>
      <div><span>Document readiness</span><strong>{readiness ? `${readiness.ready} of ${needed} needed documents verified` : "Calculating..."}</strong></div>
      <div className="ai-speed"><Icon name="sparkle" size={14}/><span><strong>{readiness ? `${readiness.uploaded} of ${needed} uploaded` : ""}</strong>{readiness?.unconfirmed_conditions ? ` · ${readiness.unconfirmed_conditions} to confirm` : ""}{problemText}{ai ? (!ai.configured ? " · AI reading not available yet" : ai.consent?.current ? "" : " · AI reading off") : ""}</span></div>
      <div className="progress"><i style={{ width: `${pct}%` }}/></div><span>{pct}%</span>
    </div>
    {latestReview && <ReviewBanner review={latestReview} onCancelled={() => { void load(); }}/>}
    <div className="document-layout">
      <aside className="doc-categories"><h3>Categories</h3>
        {visibleCategories.map((c) => <button className={c.code === category ? "active" : ""} key={c.code} onClick={() => { setCategory(c.code); setSelected(""); }}><Icon name={CATEGORY_ICONS[c.code] ?? "file"}/>{c.name}<span>{counts[c.code] ?? 0}</span></button>)}
        <input ref={zoneInput} type="file" multiple accept={ACCEPTED_TYPES} hidden onChange={(e) => { const files = Array.from(e.target.files ?? []); e.target.value = ""; if (files.length) openUpload(files); }}/>
        <div
          className={`upload-zone${dragging ? " dragging" : ""}`}
          role="button"
          tabIndex={0}
          aria-label="Drop files to upload, or choose files"
          onClick={() => zoneInput.current?.click()}
          onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); zoneInput.current?.click(); } }}
          onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
          onDragLeave={() => setDragging(false)}
          onDrop={(e) => { e.preventDefault(); setDragging(false); const files = Array.from(e.dataTransfer.files); if (files.length) openUpload(files); }}
        ><Icon name="upload"/><strong>Drop files to upload</strong><span>PDF, JPG or PNG · {MAX_UPLOAD_MB}MB max</span></div>
      </aside>
      <section className="doc-list panel"><div className="doc-list-head"><div><h2>{categoryName}</h2><p>{CATEGORY_HINTS[category] ?? "Documents for this shipment."}</p></div><div className="small-search"><Icon name="search"/><input placeholder="Search documents" value={search} onChange={(e) => setSearch(e.target.value)}/></div></div>
        {rows.length === 0 && <div className="doc-empty"><p>{search ? "No documents match your search." : "Nothing here yet."}</p></div>}
        {rows.map((row) => {
          const isSelected = current?.key === row.key;
          if (row.kind === "missing") {
            const r = row.requirement;
            const notApplicable = r.requirement === "NOT_APPLICABLE" || (r.requirement === "CONDITIONAL" && r.condition_applies === false);
            const [label, tone] = notApplicable ? ["Not applicable", "grey"] : ["Not uploaded", r.needed ? "slate" : "grey"];
            return <button className={`doc-row ${isSelected ? "selected" : ""}`} onClick={() => setSelected(row.key)} key={row.key}><span className="file-tile"><Icon name="file"/></span><div><strong>{r.document_type_name}</strong><p>{r.requirement === "CONDITIONAL" && r.condition_applies === null ? "Confirm whether this applies" : "—"}</p></div><span className={`requirement ${r.requirement.replace("_", "-").toLowerCase()}`}>{REQUIREMENT_LABELS[r.requirement]}</span><Badge tone={tone}>{label}</Badge><Icon name="arrow" size={15}/></button>;
          }
          const [label, tone] = documentBadge(row.doc);
          const level = row.requirement?.requirement;
          return <button className={`doc-row ${isSelected ? "selected" : ""}`} onClick={() => setSelected(row.key)} key={row.key}><span className={`file-tile ${tone}`}><Icon name="file"/></span><div><strong>{row.doc.document_type_name}</strong><p>{row.doc.current_version?.original_filename}{row.doc.version_count > 1 ? ` · v${row.doc.current_version?.version_number}` : ""}</p></div><span className={`requirement ${(level ?? "OPTIONAL").replace("_", "-").toLowerCase()}`}>{level ? REQUIREMENT_LABELS[level] : "Additional"}</span><Badge tone={tone}>{label}</Badge><Icon name="arrow" size={15}/></button>;
        })}
      </section>
      {current?.kind === "document" && <DocumentPanel doc={current.doc} requirement={current.requirement} types={types} ai={ai} review={reviewButton(current.doc)} findings={verification?.findings.filter((f) => f.document_ids.includes(current.doc.id)) ?? []} onVerification={() => { void load(); }} onAiChanged={loadAi} onChanged={() => { void load(); }} onRemoved={() => { setSelected(""); void load(); }}/>}
      {current?.kind === "missing" && <RequirementPanel shipmentId={shipment.id} requirement={current.requirement} onUpload={() => openUpload([], current.requirement.document_type)} onChanged={setReadiness}/>}
      {!current && <aside className="verification-panel"><p className="verify-summary">Select a document to see its details.</p></aside>}
    </div>
    {ordering !== false && offer?.available && <ReviewModal offer={offer} shipmentId={shipment.id} documentCount={docs.filter((d) => d.current_version).length} document={ordering} onClose={() => setOrdering(false)} onCreated={() => { setOrdering(false); void load(); }}/>}
    {uploading && <UploadModal shipment={shipment} types={types} files={uploading.files} documentType={uploading.type} onClose={() => setUploading(null)} onDone={() => { void load(); }}/>}
  </>;
}
