import { useCallback, useEffect, useMemo, useState } from "react";
import { FilePreview, Glyph, Pill, verificationTone } from "./clearanceUi";
import {
  ASSIGNMENT_LABELS, CLEARANCE_DOCUMENT_TYPES, CLEARANCE_STAGES, VERIFICATION_LABELS, downloadBlob, errorText,
  formatDate, formatSize, openBlob, startPolling, tradeApi, waitForJob,
  type Assignment, type AssignmentDetail, type DocumentList, type Draft, type DraftField, type Requirements,
  type TimelineEvent, type TradeDocument,
} from "./tradeApi";

type Step = 1 | 2 | 3 | 4;
type Preview = { file: Blob; name: string };
const STEP_TITLES: Record<Step, string> = {
  1: "Importer documents",
  2: "AI Bill of Entry draft",
  3: "Professional review",
  4: "Customs clearance",
};
const ACCEPT = ".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png";

function pendingFields(fields: DraftField[]): DraftField[] {
  return fields.filter((field) => !field.value.trim());
}
function currentDraft(detail: AssignmentDetail): Draft | undefined {
  return detail.drafts[detail.drafts.length - 1];
}
function isFinalized(detail: AssignmentDetail): boolean {
  return currentDraft(detail)?.kind === "FINALIZED";
}
const DRAFT_KIND: Record<Draft["kind"], string> = {
  AI_DRAFT: "AI draft", MANUAL_DRAFT: "Manual draft", AGENT_REVISION: "Agent revision", FINALIZED: "Finalized",
};
function assignmentTone(item: Assignment): string {
  if (item.status === "AWAITING_ACCEPTANCE") return "amber";
  if (item.status === "COMPLETED") return "green";
  if (item.status === "DECLINED" || item.status === "CANCELLED") return "slate";
  return item.bill_of_entry === "finalized" ? "green" : "blue";
}
function assignmentLabel(item: Assignment): string {
  if (item.status !== "ACCEPTED") return ASSIGNMENT_LABELS[item.status];
  return item.bill_of_entry === "finalized" ? "BoE finalized" : "In progress";
}

/** C&F agent workspace: assignments and the four-step clearance workflow per import request. */
export function CfWorkspace({ initialStep = 1, initialAssignmentId }: { initialStep?: Step; initialAssignmentId?: string }) {
  const [assignments, setAssignments] = useState<Assignment[]>([]);
  const [selectedId, setSelectedId] = useState<string | undefined>(initialAssignmentId);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [showClosed, setShowClosed] = useState(false);

  const reload = useCallback(async () => {
    try {
      const next = await tradeApi.assignments();
      setAssignments(next);
      setError("");
      setSelectedId((current) => current && next.some((item) => item.id === current) ? current : next.find((item) => item.status === "AWAITING_ACCEPTANCE" || item.status === "ACCEPTED")?.id ?? next[0]?.id);
    } catch (loadError) {
      setError(errorText(loadError, "Assignments could not be loaded."));
    } finally {
      setLoading(false);
    }
  }, []);
  useEffect(() => { void reload(); return startPolling(() => void reload()); }, [reload]);

  const visible = assignments.filter((item) => showClosed || item.status === "AWAITING_ACCEPTANCE" || item.status === "ACCEPTED" || item.id === selectedId);
  const closedCount = assignments.filter((item) => item.status !== "AWAITING_ACCEPTANCE" && item.status !== "ACCEPTED").length;
  const selected = assignments.find((item) => item.id === selectedId);
  const awaiting = assignments.filter((item) => item.status === "AWAITING_ACCEPTANCE").length;

  const act = async (action: () => Promise<unknown>) => {
    setBusy(true);
    setError("");
    try {
      await action();
      await reload();
    } catch (actionError) {
      setError(errorText(actionError));
    } finally {
      setBusy(false);
    }
  };

  return <>
    <div className="page-title"><div><div className="eyebrow">C&amp;F CLEARANCE WORKFLOW</div><h1>Clearance management</h1><p>Work through each assigned import request: importer documents, AI draft, your professional review, then customs clearance.</p></div>
      {awaiting > 0 && <Pill tone="amber">{awaiting} assignment{awaiting === 1 ? "" : "s"} awaiting acceptance</Pill>}</div>
    <div className="verification-disclaimer" role="note">AI drafts assist preparation only. Official Customs submission is made by your agency through the Customs system; Tradexa records your submission and clearance updates but does not submit or approve anything.</div>
    {error && <div className="verification-alert" role="alert">{error}</div>}
    <div className="cf-layout">
      <aside className="panel cf-assignments" aria-label="Assigned import requests">
        <div className="cf-panel-head"><h2>Assigned import requests</h2><p>{visible.length} request{visible.length === 1 ? "" : "s"}{closedCount > 0 && <> · <button className="text-button" onClick={() => setShowClosed(!showClosed)}>{showClosed ? "Hide closed" : `Show ${closedCount} closed`}</button></>}</p></div>
        {loading ? <p className="verification-empty" role="status">Loading assignments…</p>
          : visible.length === 0 ? <div className="cf-empty"><Glyph name="users" size={22}/><strong>No assignments yet</strong><p>When an importer authorizes your agency for an import request, it appears here for you to accept.</p></div>
          : visible.map((item) => <button key={item.id} className={`cf-assignment ${item.id === selectedId ? "selected" : ""}`} onClick={() => setSelectedId(item.id)}>
            <div><strong>{item.import_request_reference}</strong><span>{item.importer_company}</span><small>{item.import_request_title}{item.new_document_versions > 0 ? ` · ${item.new_document_versions} new` : ""}</small></div>
            <Pill tone={assignmentTone(item)}>{assignmentLabel(item)}</Pill>
          </button>)}
      </aside>
      <div className="cf-main">
        {!selected ? (!loading && <section className="panel cf-empty-main"><h2>Select an import request</h2><p>Choose an assignment to view its documents and clearance steps.</p></section>)
          : selected.status === "AWAITING_ACCEPTANCE"
            ? <AcceptPanel key={selected.id} assignment={selected} busy={busy}
              onAccept={() => void act(() => tradeApi.accept(selected.id))}
              onDecline={(reason) => void act(() => tradeApi.decline(selected.id, reason))}/>
            : selected.status === "DECLINED" || (selected.status === "CANCELLED" && !selected.accepted_at)
              ? <section className="panel cf-accept"><span className="kicker">ASSIGNMENT</span><h2>{selected.import_request_reference} · {ASSIGNMENT_LABELS[selected.status]}</h2><p>{selected.decline_reason || selected.cancel_reason || "This assignment is closed."}</p></section>
              : <CaseWorkflow key={selected.id} assignmentId={selected.id} initialStep={initialStep} onChange={() => void reload()}/>}
      </div>
    </div>
  </>;
}

function AcceptPanel({ assignment, busy, onAccept, onDecline }: { assignment: Assignment; busy: boolean; onAccept: () => void; onDecline: (reason: string) => void }) {
  const [list, setList] = useState<DocumentList>();
  const [declining, setDeclining] = useState(false);
  const [reason, setReason] = useState("");
  useEffect(() => { tradeApi.assignmentDocuments(assignment.id).then(setList).catch(() => setList(undefined)); }, [assignment.id]);
  return <section className="panel cf-accept">
    <span className="kicker">ASSIGNMENT REQUEST</span>
    <h2>{assignment.importer_company} authorized your agency</h2>
    <dl className="cf-facts">
      <div><dt>Import request</dt><dd>{assignment.import_request_reference} · {assignment.import_request_title}</dd></div>
      <div><dt>Port of entry</dt><dd>{assignment.port_of_entry}</dd></div>
      <div><dt>Authorized</dt><dd>{formatDate(assignment.authorized_at)}</dd></div>
    </dl>
    {list && <div className="cf-subpanel"><h3>Documents on this request</h3>
      {list.documents.length === 0 ? <p className="cf-muted">No documents uploaded yet.</p> : <ul className="cf-doc-checklist">{list.documents.map((document) => <li key={document.id}><div><strong>{document.document_type}</strong><Pill tone={verificationTone(document.verification?.status)}>{VERIFICATION_LABELS[document.verification?.status ?? "PENDING_REVIEW"]}</Pill></div></li>)}</ul>}
      {list.missing_types.length > 0 && <p className="cf-muted">Still missing: {list.missing_types.join(", ")}</p>}
      <p className="cf-muted">Files become available once you accept.</p>
    </div>}
    <p>Accepting links your agency to this import request. You then get access to every document the importer has uploaded for it, including files they add or replace later.</p>
    {declining
      ? <div className="cf-subpanel"><label>Reason for declining (shared with the importer)<textarea rows={3} value={reason} onChange={(event) => setReason(event.target.value)} placeholder="e.g. We don't operate at this port"/></label>
        <div className="modal-actions"><button className="secondary" onClick={() => setDeclining(false)}>Back</button><button className="primary" disabled={busy || reason.trim().length < 3} onClick={() => onDecline(reason.trim())}>{busy ? "Declining…" : "Decline assignment"}</button></div></div>
      : <div className="modal-actions"><button className="secondary" disabled={busy} onClick={() => setDeclining(true)}>Decline</button><button className="primary" disabled={busy} onClick={onAccept}>{busy ? "Accepting…" : "Accept assignment"}</button></div>}
  </section>;
}

function CaseWorkflow({ assignmentId, initialStep, onChange }: { assignmentId: string; initialStep: Step; onChange: () => void }) {
  const [step, setStep] = useState<Step>(initialStep);
  const [detail, setDetail] = useState<AssignmentDetail>();
  const [list, setList] = useState<DocumentList>();
  const [requirements, setRequirements] = useState<Requirements>();
  const [documentsError, setDocumentsError] = useState("");
  const [error, setError] = useState("");

  const loadDetail = useCallback(async () => {
    try { setDetail(await tradeApi.assignment(assignmentId)); setError(""); } catch (loadError) { setError(errorText(loadError, "The assignment could not be loaded.")); }
  }, [assignmentId]);
  const loadDocuments = useCallback(async () => {
    try { setList(await tradeApi.assignmentDocuments(assignmentId)); setDocumentsError(""); } catch (loadError) { setDocumentsError(errorText(loadError, "The importer's documents could not be loaded.")); }
  }, [assignmentId]);
  useEffect(() => { void tradeApi.requirements().then(setRequirements).catch(() => undefined); }, []);
  useEffect(() => {
    void loadDetail();
    void loadDocuments();
    return startPolling(() => { void loadDetail(); void loadDocuments(); });
  }, [loadDetail, loadDocuments]);

  const refresh = useCallback(async () => { await Promise.all([loadDetail(), loadDocuments()]); onChange(); }, [loadDetail, loadDocuments, onChange]);

  if (error && !detail) return <div className="verification-alert" role="alert">{error}</div>;
  if (!detail) return <p className="verification-empty" role="status">Loading assignment…</p>;

  const documents = list?.documents ?? [];
  const documentsLoading = !list && !documentsError;
  const missingTypes = list?.missing_types ?? [];
  const draft = currentDraft(detail);
  const stagesDone = CLEARANCE_STAGES.filter((item) => detail.status_updates.some((update) => update.stage === item.stage)).length;
  const working = [...detail.drafts].reverse().find((item) => item.kind === "AI_DRAFT" || item.kind === "MANUAL_DRAFT");
  const closed = detail.status !== "ACCEPTED";
  const stepState: Record<Step, { done: boolean; note: string }> = {
    1: { done: !documentsLoading && missingTypes.length === 0 && documents.length > 0, note: documentsLoading ? "Loading…" : missingTypes.length ? `${missingTypes.length} required type${missingTypes.length === 1 ? "" : "s"} missing` : `${documents.length} document${documents.length === 1 ? "" : "s"}` },
    2: { done: Boolean(draft), note: draft ? `${pendingFields(working?.fields ?? draft.fields).length} fields pending in draft` : "No draft yet" },
    3: { done: isFinalized(detail), note: isFinalized(detail) ? "Finalized" : draft ? `${pendingFields(draft.fields).length} fields pending` : "Waiting for draft" },
    4: { done: detail.status === "COMPLETED", note: `${stagesDone} of ${CLEARANCE_STAGES.length} stages updated` },
  };

  return <>
    <section className="panel cf-case-head">
      <div><span className="kicker">IMPORT REQUEST</span><h2>{detail.import_request_reference}</h2><p>{detail.importer_company} · {detail.import_request_title} · {detail.port_of_entry}</p></div>
      <dl className="cf-facts"><div><dt>Authorized by importer</dt><dd>{formatDate(detail.authorized_at)}</dd></div><div><dt>Accepted</dt><dd>{formatDate(detail.accepted_at)}</dd></div><div><dt>Status</dt><dd><Pill tone={assignmentTone(detail)}>{assignmentLabel(detail)}</Pill></dd></div></dl>
    </section>
    {detail.status === "CANCELLED" && <div className="verification-alert" role="alert">This assignment was cancelled{detail.cancel_reason ? `: ${detail.cancel_reason}` : "."} The record is read-only.</div>}
    {error && <div className="verification-alert" role="alert">{error}</div>}
    <nav className="cf-steps" aria-label="Clearance steps">
      {([1, 2, 3, 4] as Step[]).map((item) => <button key={item} className={`${step === item ? "active" : ""} ${stepState[item].done ? "done" : ""}`} onClick={() => setStep(item)} aria-current={step === item ? "step" : undefined}>
        <span>{stepState[item].done ? <Glyph name="check" size={13}/> : item}</span>
        <div><strong>{STEP_TITLES[item]}</strong><small>{stepState[item].note}</small></div>
      </button>)}
    </nav>
    {step === 1 && <DocumentsStep assignmentId={assignmentId} documents={documents} loading={documentsLoading} error={documentsError} missingTypes={missingTypes} filesAvailable={list?.files_available ?? false} onSeen={() => void refresh()} onNext={() => setStep(2)}/>}
    {step === 2 && <DraftStep detail={detail} documents={documents} documentsLoading={documentsLoading} aiAvailable={Boolean(requirements?.bill_of_entry_available)} closed={closed} onSaved={refresh} onReview={() => setStep(3)}/>}
    {step === 3 && <ReviewStep detail={detail} closed={closed} onSaved={refresh} onGenerate={() => setStep(2)} onNext={() => setStep(4)}/>}
    {step === 4 && <ClearanceStep detail={detail} closed={closed} onSaved={refresh}/>}
  </>;
}

// ---- Step 1 -------------------------------------------------------------------------------

function DocumentsStep({ assignmentId, documents, loading, error, missingTypes, filesAvailable, onSeen, onNext }: {
  assignmentId: string; documents: TradeDocument[]; loading: boolean; error: string; missingTypes: string[]; filesAvailable: boolean; onSeen: () => void; onNext: () => void;
}) {
  const [preview, setPreview] = useState<Preview>();
  const [fileError, setFileError] = useState("");
  const fetchFile = async (document: TradeDocument, use: (file: Blob, name: string) => void) => {
    const version = document.versions.find((item) => item.id === document.current_version_id) ?? document.versions.at(-1);
    if (!version) return;
    setFileError("");
    try {
      use(await tradeApi.versionFile(document.id, version.id), version.filename);
      if (document.new_since_seen) { await tradeApi.markSeen(assignmentId, document.id); onSeen(); }
    } catch (loadError) {
      setFileError(errorText(loadError, "The file could not be opened."));
    }
  };
  return <section className="panel cf-step">
    <div className="cf-step-head"><div><span className="kicker">STEP 1</span><h2>Importer documents</h2><p>Shared directly from the importer's Document Center for this request. New and replaced files are flagged until you open them.</p></div>
      <button className="secondary" onClick={onNext}>Continue to AI draft</button></div>
    {(error || fileError) && <div className="verification-alert" role="alert">{error || fileError}</div>}
    {!loading && missingTypes.length > 0 && <div className="cf-pending" role="status"><Glyph name="alert"/><div><strong>Pending from the importer</strong><p>{missingTypes.join(", ")}</p></div></div>}
    {loading ? <p className="verification-empty" role="status">Loading the importer's documents…</p>
      : documents.length === 0 ? <div className="cf-empty"><Glyph name="file" size={22}/><strong>No documents uploaded yet</strong><p>The importer hasn't uploaded documents for this request. They'll appear here as soon as they do.</p></div>
      : <div className="verification-table-wrap"><table className="verification-table">
        <thead><tr><th>Document</th><th>Uploaded</th><th>AI verification</th><th>Actions</th></tr></thead>
        <tbody>{documents.map((document) => {
          const file = document.versions.find((item) => item.id === document.current_version_id) ?? document.versions.at(-1);
          const verification = document.verification;
          const unresolved = verification?.issues.filter((issue) => !issue.resolved).length ?? 0;
          return <tr key={document.id}>
            <td><div className="verification-file-cell"><span className="file-tile blue"><Glyph name="file"/></span><div>
              <strong>{document.document_type} {document.new_since_seen && <Pill tone="purple">{document.versions.length > 1 ? "Updated" : "New"}</Pill>}</strong>
              {file && <p>{file.filename} · {formatSize(file.size)} · {document.versions.length} version{document.versions.length === 1 ? "" : "s"}</p>}
              {verification?.identified_document_type && <small>AI identified: {verification.identified_document_type}</small>}
            </div></div></td>
            <td>{formatDate(file?.uploaded_at)}</td>
            <td><Pill tone={verificationTone(verification?.status)}>{VERIFICATION_LABELS[verification?.status ?? "PENDING_REVIEW"]}</Pill>{verification && verification.issues.length > 0 && <p className="cf-muted">{unresolved} unresolved of {verification.issues.length} issue{verification.issues.length === 1 ? "" : "s"}</p>}{!document.submitted_at && <p className="cf-muted">Not yet submitted by the importer</p>}</td>
            <td>{filesAvailable ? <div className="verification-row-actions">
              <button className="text-button" onClick={() => void fetchFile(document, (blob, name) => setPreview({ file: blob, name }))}>Preview</button>
              <button className="text-button" onClick={() => void fetchFile(document, (blob) => openBlob(blob))}>View</button>
              <button className="text-button" onClick={() => void fetchFile(document, downloadBlob)}>Download</button>
            </div> : <span className="cf-muted">Not available</span>}</td>
          </tr>;
        })}</tbody>
      </table></div>}
    {preview && <FilePreview file={preview.file} name={preview.name} onClose={() => setPreview(undefined)}/>}
  </section>;
}

// ---- Step 2 -------------------------------------------------------------------------------

function confidenceLabel(value?: number | null): string {
  return value === undefined || value === null ? "Not provided" : `${Math.round(value * 100)}%`;
}

function DraftStep({ detail, documents, documentsLoading, aiAvailable, closed, onSaved, onReview }: {
  detail: AssignmentDetail; documents: TradeDocument[]; documentsLoading: boolean; aiAvailable: boolean; closed: boolean; onSaved: () => Promise<void>; onReview: () => void;
}) {
  const [generating, setGenerating] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const generated = [...detail.drafts].reverse().find((item) => item.kind === "AI_DRAFT" || item.kind === "MANUAL_DRAFT");
  const finalized = isFinalized(detail);
  const outdated = generated && documents.some((document) => !generated.based_on.some((item) => item.documentId === document.id && item.versionId === document.current_version_id));

  const run = async (action: () => Promise<string>) => {
    setGenerating(true);
    setError("");
    setNotice("");
    try {
      setNotice(await action());
      await onSaved();
    } catch (generateError) {
      setError(errorText(generateError, "The draft could not be created."));
    } finally {
      setGenerating(false);
    }
  };
  const generate = () => run(async () => {
    const job = await waitForJob((await tradeApi.aiDraft(detail.id)).id);
    if (job.status !== "SUCCEEDED") throw new Error(job.error_message || "The AI service couldn't prepare a draft. Try again or start a manual draft.");
    return `Draft created from ${documents.length} document${documents.length === 1 ? "" : "s"}. Review it in step 3.`;
  });
  const manual = () => run(async () => {
    await tradeApi.saveDraft(detail.id, { kind: "MANUAL_DRAFT", fields: [] });
    return "Manual draft started. Every field is pending until you fill it in step 3.";
  });

  const pending = generated ? pendingFields(generated.fields) : [];
  return <section className="panel cf-step">
    <div className="cf-step-head"><div><span className="kicker">STEP 2</span><h2>AI Bill of Entry preparation</h2><p>Extracts declaration fields from the importer's current documents. Values not found in the documents are left pending, never guessed.</p></div></div>
    {!closed && !finalized && <div className="cf-generate">
      <button className="primary cf-generate-button" disabled={generating || documentsLoading || documents.length === 0 || !aiAvailable} onClick={() => void generate()}>
        <Glyph name="sparkle" size={18}/>{generating ? `Reading ${documents.length} document${documents.length === 1 ? "" : "s"}…` : detail.drafts.length ? "Regenerate Draft Bill of Entry with AI" : "Generate Draft Bill of Entry with AI"}
      </button>
      <p>{documentsLoading ? "Loading documents…" : documents.length === 0 ? "Waiting for the importer to upload documents." : `Uses the latest version of ${documents.length} importer document${documents.length === 1 ? "" : "s"}. Drafts can be generated before every document is available.`}</p>
    </div>}
    {finalized && <p className="cf-muted">The Bill of Entry is finalized; the draft history is kept below and in step 3.</p>}
    {!aiAvailable && !closed && !finalized && <div className="cf-pending" role="status"><Glyph name="alert"/><div><strong>AI service not connected</strong><p>The Bill of Entry AI service isn't configured on the server. You can still prepare the declaration yourself.</p>{detail.drafts.length === 0 && <button className="secondary" disabled={generating} onClick={() => void manual()}>Start a manual draft</button>}</div></div>}
    {error && <div className="verification-alert" role="alert">{error}</div>}
    {notice && <p className="profile-saved" role="status">{notice}</p>}
    {outdated && !finalized && <div className="cf-pending" role="status"><Glyph name="alert"/><div><strong>Documents changed since this draft</strong><p>The importer added or replaced documents after version {generated.version} was created. Regenerate to include them.</p></div></div>}
    {!generated ? <div className="cf-empty"><Glyph name="sparkle" size={22}/><strong>No draft yet</strong><p>Generate a draft to see extracted values, their sources and confidence.</p></div> : <>
      <div className="cf-draft-meta"><span>Version {generated.version} · {DRAFT_KIND[generated.kind]}</span><span>{formatDate(generated.created_at)}{generated.created_by ? ` · ${generated.created_by}` : ""}</span><span>{generated.fields.length - pending.length} of {generated.fields.length} fields found · {pending.length} pending</span></div>
      {generated.inconsistencies.length > 0 && <div className="cf-issues red"><strong>Inconsistencies between documents</strong>{generated.inconsistencies.map((item, index) => <div key={index}><p><b>{item.field ?? "General"}:</b> {item.explanation}</p>{item.values?.map((value, valueIndex) => <small key={valueIndex}>{value.document}{value.page ? ` p.${value.page}` : ""}: {value.value}</small>)}</div>)}</div>}
      {generated.missing_information.length > 0 && <div className="cf-issues amber"><strong>Missing information</strong>{generated.missing_information.map((item, index) => <p key={index}><b>{item.field ?? "General"}:</b> {item.explanation}</p>)}</div>}
      <div className="verification-table-wrap"><table className="verification-table">
        <thead><tr><th>Field</th><th>Extracted value</th><th>Source</th><th>Confidence</th></tr></thead>
        <tbody>{generated.fields.map((field) => <tr key={field.key} className={field.aiValue ? "" : "cf-row-pending"}>
          <td><strong>{field.label}</strong><p className="cf-muted">{field.group}</p></td>
          <td>{field.aiValue ?? <Pill tone="amber">Pending</Pill>}</td>
          <td>{field.sourceDocument ? `${field.sourceDocument}${field.page ? ` · page ${field.page}` : ""}` : "—"}</td>
          <td>{field.aiValue ? confidenceLabel(field.confidence) : "—"}</td>
        </tr>)}</tbody>
      </table></div>
      <div className="cf-step-foot"><button className="primary" onClick={onReview}><Glyph name="edit"/>Review and correct in step 3</button></div>
    </>}
  </section>;
}

// ---- Step 3 -------------------------------------------------------------------------------

function changedFields(previous: DraftField[] | undefined, next: DraftField[]) {
  return next.filter((field) => {
    const before = previous?.find((item) => item.key === field.key);
    return (before?.value ?? "") !== field.value || (before?.comment ?? "") !== (field.comment ?? "");
  });
}

function ReviewStep({ detail, closed, onSaved, onGenerate, onNext }: { detail: AssignmentDetail; closed: boolean; onSaved: () => Promise<void>; onGenerate: () => void; onNext: () => void }) {
  const draft = currentDraft(detail);
  const [fields, setFields] = useState<DraftField[]>(draft?.fields ?? []);
  const [generalComment, setGeneralComment] = useState(draft?.general_comment ?? "");
  const [confirmed, setConfirmed] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [openVersion, setOpenVersion] = useState<string>();
  const draftId = draft?.id;

  useEffect(() => {
    // A new version (for example a regenerated AI draft) replaces the working copy.
    setFields(draft?.fields ?? []);
    setGeneralComment(draft?.general_comment ?? "");
    setConfirmed(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draftId]);

  const dirty = useMemo(() => Boolean(draft) && (changedFields(draft?.fields, fields).length > 0 || (draft?.general_comment ?? "") !== generalComment), [draft, fields, generalComment]);
  if (!draft) return <section className="panel cf-step"><div className="cf-empty"><Glyph name="edit" size={22}/><strong>Nothing to review yet</strong><p>Generate or start a draft Bill of Entry first.</p><button className="primary" onClick={onGenerate}>Go to step 2</button></div></section>;

  const pending = pendingFields(fields);
  const finalized = draft.kind === "FINALIZED";
  const readOnly = finalized || closed;
  const setField = (key: string, change: Partial<DraftField>) => setFields((current) => current.map((field) => field.key === key ? { ...field, ...change } : field));

  const saveVersion = async (finalize: boolean) => {
    setError("");
    setNotice("");
    if (finalize && pending.length > 0) {
      setError(`Complete the ${pending.length} pending field${pending.length === 1 ? "" : "s"} before finalizing. Enter "N/A" where a field does not apply.`);
      return;
    }
    if (finalize && !confirmed) {
      setError("Confirm your professional review before finalizing.");
      return;
    }
    setSaving(true);
    try {
      let version = draft.version;
      if (dirty) {
        const changed = changedFields(draft.fields, fields).map((field) => ({ key: field.key, value: field.value.trim(), comment: field.comment?.trim() || null }));
        const saved = await tradeApi.saveDraft(detail.id, { kind: "AGENT_REVISION", fields: changed, general_comment: generalComment.trim() || null });
        version = saved[saved.length - 1]?.version ?? version;
      }
      if (finalize) await tradeApi.finalize(detail.id, version);
      setNotice(finalize ? "Bill of Entry finalized. Submit it through the Customs system, then record it in step 4." : "Review saved as a new version.");
      setConfirmed(false);
      await onSaved();
    } catch (saveError) {
      setError(errorText(saveError, "The review could not be saved."));
    } finally {
      setSaving(false);
    }
  };

  const groups = [...new Set(fields.map((field) => field.group))];
  return <section className="panel cf-step">
    <div className="cf-step-head"><div><span className="kicker">STEP 3</span><h2>C&amp;F professional review</h2><p>Correct values, fill in missing information and add comments. The original AI value is kept next to every correction.</p></div>
      {finalized ? <Pill tone="green">Finalized v{draft.version}</Pill> : dirty ? <Pill tone="amber">Unsaved changes</Pill> : <Pill>Version {draft.version} · {DRAFT_KIND[draft.kind]}</Pill>}</div>
    {error && <div className="verification-alert" role="alert">{error}</div>}
    {notice && <p className="profile-saved" role="status">{notice}</p>}
    {groups.map((group) => <fieldset className="cf-review-group" key={group} disabled={readOnly}><legend>{group}</legend>
      {fields.filter((field) => field.group === group).map((field) => {
        const corrected = field.value.trim() !== (field.aiValue ?? "");
        return <div className={`cf-review-field ${field.value.trim() ? "" : "pending"}`} key={field.key}>
          <label>{field.label}{!field.value.trim() && <Pill tone="amber">Pending</Pill>}{field.value.trim() && corrected && <Pill tone="purple">{field.aiValue ? "Corrected" : "Added by agent"}</Pill>}
            <input value={field.value} onChange={(event) => setField(field.key, { value: event.target.value })} placeholder="Pending — enter the value or N/A" maxLength={500}/>
          </label>
          <p className="cf-ai-value">AI value: {field.aiValue ? <>{field.aiValue}{field.sourceDocument && <> · {field.sourceDocument}{field.page ? ` p.${field.page}` : ""}</>}{field.confidence !== undefined && field.confidence !== null && <> · {confidenceLabel(field.confidence)}</>}</> : <em>not found in documents</em>}</p>
          <input className="cf-comment" value={field.comment ?? ""} onChange={(event) => setField(field.key, { comment: event.target.value })} placeholder="Comment (optional)" aria-label={`Comment for ${field.label}`} maxLength={500}/>
        </div>;
      })}
    </fieldset>)}
    <label className="cf-general-comment">Review comments<textarea value={generalComment} onChange={(event) => setGeneralComment(event.target.value)} placeholder="Notes on this declaration for your records and the importer" rows={3} disabled={readOnly} maxLength={2000}/></label>
    <div className="cf-finalize">
      {!readOnly && <label className="cf-confirm"><input type="checkbox" checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)}/>I have checked every field against the source documents and confirm this Bill of Entry is ready for official submission by our agency.</label>}
      <div className="cf-finalize-actions">
        {!readOnly && <button className="secondary" disabled={saving || !dirty} onClick={() => void saveVersion(false)}>Save review</button>}
        {!readOnly && <button className="primary" disabled={saving} onClick={() => void saveVersion(true)}><Glyph name="shield"/>{saving ? "Saving…" : "Finalize Bill of Entry"}</button>}
        {finalized && <button className="secondary" onClick={onNext}>Continue to customs clearance</button>}
      </div>
      {!readOnly && pending.length > 0 && <p className="cf-muted">{pending.length} field{pending.length === 1 ? "" : "s"} pending: {pending.map((field) => field.label).join(", ")}.</p>}
    </div>
    <div className="cf-history"><h3>Version history</h3>
      {[...detail.drafts].reverse().map((version) => {
        const previous = detail.drafts.find((item) => item.version === version.version - 1);
        const initial = version.kind === "AI_DRAFT" || version.kind === "MANUAL_DRAFT";
        const changes = initial ? [] : changedFields(previous?.fields, version.fields);
        return <article key={version.id}>
          <button className="cf-history-row" onClick={() => setOpenVersion(openVersion === version.id ? undefined : version.id)} aria-expanded={openVersion === version.id}>
            <strong>v{version.version} · {DRAFT_KIND[version.kind]}</strong><span>{formatDate(version.created_at)}{version.created_by ? ` · ${version.created_by}` : ""}</span>
            <span>{initial ? `${pendingFields(version.fields).length} pending` : `${changes.length} change${changes.length === 1 ? "" : "s"}`}</span>
          </button>
          {openVersion === version.id && <div className="cf-history-detail">
            {changes.length === 0 ? <p className="cf-muted">{initial ? `Created from ${version.based_on.length} document${version.based_on.length === 1 ? "" : "s"}.` : "No field changes in this version."}</p>
              : changes.map((field) => {
                const before = previous?.fields.find((item) => item.key === field.key);
                return <p key={field.key}><b>{field.label}:</b> {before?.value || <em>pending</em>} → {field.value || <em>pending</em>}{field.comment && <> · “{field.comment}”</>}</p>;
              })}
            {version.general_comment && <p><b>Comments:</b> {version.general_comment}</p>}
          </div>}
        </article>;
      })}
    </div>
  </section>;
}

// ---- Step 4 -------------------------------------------------------------------------------

function ClearanceStep({ detail, closed, onSaved }: { detail: AssignmentDetail; closed: boolean; onSaved: () => Promise<void> }) {
  const [documentType, setDocumentType] = useState(CLEARANCE_DOCUMENT_TYPES[0]);
  const [uploading, setUploading] = useState(false);
  const [stage, setStage] = useState<string>(CLEARANCE_STAGES.find((item) => !detail.status_updates.some((update) => update.stage === item.stage))?.stage ?? CLEARANCE_STAGES[0].stage);
  const [note, setNote] = useState("");
  const [attached, setAttached] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [preview, setPreview] = useState<Preview>();
  const finalized = isFinalized(detail);

  const upload = async (files: FileList | null) => {
    if (!files?.length) return;
    setError("");
    setNotice("");
    setUploading(true);
    let added = 0;
    try {
      for (const file of Array.from(files)) {
        await tradeApi.uploadClearance(detail.id, documentType, file);
        added += 1;
      }
      setNotice(`${added} file${added === 1 ? "" : "s"} uploaded as ${documentType}. The importer can now see ${added === 1 ? "it" : "them"}.`);
    } catch (uploadError) {
      setError(errorText(uploadError, "The file could not be uploaded."));
    } finally {
      setUploading(false);
      await onSaved();
    }
  };

  const expected = CLEARANCE_STAGES.find((item) => item.stage === stage);
  const expectedFiles = detail.clearance_documents.filter((document) => document.document_type === expected?.document);
  const finalStage = stage === CLEARANCE_STAGES[CLEARANCE_STAGES.length - 1].stage;

  const addUpdate = async () => {
    setError("");
    setNotice("");
    if (finalStage && !window.confirm("Recording the port gate pass completes this assignment and the import request. Continue?")) return;
    setSaving(true);
    try {
      await tradeApi.recordStage(detail.id, { stage, note: note.trim(), document_ids: attached });
      setNote("");
      setAttached([]);
      setNotice(finalStage ? "Clearance completed. The importer has been asked to leave a review." : `Status updated: ${stage}. The importer sees this on their Clearance page.`);
      await onSaved();
    } catch (saveError) {
      setError(errorText(saveError, "The status could not be updated."));
    } finally {
      setSaving(false);
    }
  };

  return <section className="panel cf-step">
    <div className="cf-step-head"><div><span className="kicker">STEP 4</span><h2>Customs clearance</h2><p>Record official Customs documents and clearance progress. The importer sees every update and document on their Clearance page.</p></div></div>
    {!finalized && !closed && <div className="cf-pending" role="status"><Glyph name="alert"/><div><strong>Bill of Entry not finalized</strong><p>You can record clearance updates now, but the reviewed Bill of Entry in step 3 is still pending.</p></div></div>}
    {detail.status === "COMPLETED" && <p className="profile-saved" role="status">Clearance completed {formatDate(detail.completed_at)}.</p>}
    {error && <div className="verification-alert" role="alert">{error}</div>}
    {notice && <p className="profile-saved" role="status">{notice}</p>}
    <div className="cf-clearance-grid">
      <div className="cf-subpanel">
        <h3>Clearance documents</h3>
        {!closed && <div className="cf-upload-row">
          <label>Document type<select value={documentType} onChange={(event) => setDocumentType(event.target.value)}>{CLEARANCE_DOCUMENT_TYPES.map((type) => <option key={type} value={type}>{type}{CLEARANCE_STAGES.some((item) => item.document === type && item.optional) ? " (if applicable)" : ""}</option>)}</select></label>
          <label className={`primary verification-file-picker ${uploading ? "disabled" : ""}`}><Glyph name="upload"/>{uploading ? "Uploading…" : "Upload"}<input type="file" accept={ACCEPT} multiple disabled={uploading} onChange={(event) => { void upload(event.currentTarget.files); event.currentTarget.value = ""; }}/></label>
        </div>}
        <ClearanceDocumentList detail={detail} onPreview={setPreview} onError={setError}/>
      </div>
      {!closed && <div className="cf-subpanel">
        <h3>Update clearance status</h3>
        <label>Stage<select value={stage} onChange={(event) => { setStage(event.target.value); setAttached([]); }}>{CLEARANCE_STAGES.map((item) => <option key={item.stage}>{item.stage}{item.optional ? " (if applicable)" : ""}</option>)}</select></label>
        {expected && <p className="cf-muted">{expected.optional ? "Supporting document (optional)" : "Required document"}: {expected.document}{expectedFiles.length === 0 ? " — upload it first." : "."}</p>}
        <label>Note for the importer<textarea rows={3} value={note} onChange={(event) => setNote(event.target.value)} placeholder="e.g. Assessment received; duty amount and payment deadline" maxLength={2000}/></label>
        {detail.clearance_documents.length > 0 && <fieldset className="cf-attach"><legend>Supporting documents</legend>{detail.clearance_documents.map((document) => <label key={document.id}><input type="checkbox" checked={attached.includes(document.id)} onChange={(event) => setAttached((current) => event.target.checked ? [...current, document.id] : current.filter((id) => id !== document.id))}/>{document.document_type}: {document.filename}</label>)}</fieldset>}
        <button className="primary" disabled={saving || (!expected?.optional && !detail.clearance_documents.some((document) => attached.includes(document.id) && document.document_type === expected?.document))} onClick={() => void addUpdate()}>{saving ? "Saving…" : "Record status update"}</button>
      </div>}
    </div>
    <ClearanceTimeline detail={detail} onPreview={setPreview}/>
    {preview && <FilePreview file={preview.file} name={preview.name} onClose={() => setPreview(undefined)}/>}
  </section>;
}

function ClearanceDocumentList({ detail, onPreview, onError }: { detail: AssignmentDetail; onPreview: (preview: Preview) => void; onError: (message: string) => void }) {
  const open = async (id: string, name: string, download: boolean) => {
    try {
      const blob = await tradeApi.clearanceFile(detail.id, id);
      if (download) downloadBlob(blob, name); else onPreview({ file: blob, name });
    } catch (loadError) {
      onError(errorText(loadError, "The file could not be opened."));
    }
  };
  return <ul className="cf-doc-checklist">
    {CLEARANCE_DOCUMENT_TYPES.map((type) => {
      const files = detail.clearance_documents.filter((document) => document.document_type === type);
      const optional = type === "Other supporting document" || CLEARANCE_STAGES.some((item) => item.document === type && item.optional);
      if (type === "Other supporting document" && files.length === 0) return null;
      return <li key={type}>
        <div><strong>{type}</strong>{files.length === 0 ? <Pill tone={optional ? "slate" : "amber"}>{optional ? "If applicable" : "Pending"}</Pill> : <Pill tone="green">{files.length} uploaded</Pill>}</div>
        {files.map((file) => <div className="cf-doc-file" key={file.id}><span>{file.filename} · {formatSize(file.size)} · {formatDate(file.uploaded_at)}</span>
          <span><button className="text-button" onClick={() => void open(file.id, file.filename, false)}>Preview</button><button className="text-button" onClick={() => void open(file.id, file.filename, true)}>Download</button></span></div>)}
      </li>;
    })}
  </ul>;
}

/** Stage-by-stage clearance progress; shown to the agent and, read-only, to the importer. */
export function ClearanceTimeline({ detail, onPreview }: { detail: AssignmentDetail; onPreview: (preview: Preview) => void }) {
  const [error, setError] = useState("");
  const open = async (id: string, name: string) => {
    setError("");
    try { onPreview({ file: await tradeApi.clearanceFile(detail.id, id), name }); } catch (loadError) { setError(errorText(loadError, "The file could not be opened.")); }
  };
  return <div className="cf-timeline"><h3>Clearance progress</h3>
    {error && <p className="verification-alert" role="alert">{error}</p>}
    <ol>{CLEARANCE_STAGES.map((item) => {
      const update = [...detail.status_updates].reverse().find((entry) => entry.stage === item.stage);
      const documents = detail.clearance_documents.filter((document) => update?.document_ids.includes(document.id));
      return <li key={item.stage} className={update ? "done" : ""}>
        <span>{update ? <Glyph name="check" size={12}/> : null}</span>
        <div><strong>{item.stage}{item.optional ? " (if applicable)" : ""}</strong>
          {update ? <><small>{formatDate(update.created_at)}{update.created_by ? ` · ${update.created_by}` : ""}</small>{update.note && <p>{update.note}</p>}
            {documents.map((document) => <button key={document.id} className="text-button" onClick={() => void open(document.id, document.filename)}>{document.document_type}: {document.filename}</button>)}</>
            : <small>Pending</small>}
        </div>
      </li>;
    })}</ol>
  </div>;
}

/** Audit-style event list for an assignment (who did what, when). */
export function AssignmentEvents({ assignmentId }: { assignmentId: string }) {
  const [events, setEvents] = useState<TimelineEvent[]>();
  useEffect(() => { tradeApi.timeline(assignmentId).then(setEvents).catch(() => setEvents([])); }, [assignmentId]);
  if (!events) return <p className="cf-muted">Loading activity…</p>;
  if (events.length === 0) return <p className="cf-muted">No activity yet.</p>;
  return <ul className="trade-events">{events.map((event, index) => <li key={`${event.at}-${index}`}><small>{formatDate(event.at)}</small><strong>{event.title}</strong>{event.detail && <p>{event.detail}</p>}{event.actor && <span className="cf-muted">{event.actor}</span>}</li>)}</ul>;
}
