import { useCallback, useEffect, useMemo, useState } from "react";
import { REQUIRED_DOCUMENT_TYPES, type VerificationDocument } from "./DocumentVerification";
import {
  CLEARANCE_DOCUMENT_TYPES, CLEARANCE_STAGES, acceptAssignment, billOfEntryServiceConfigured, downloadBlob, formatDate,
  formatSize, generateBillOfEntryDraft, latestFile, latestUpdateForStage, listCases, loadCaseDocuments, manualDraft,
  openBlob, subscribeToChanges, updateCase, validateUpload,
  type ClearanceCase, type DraftField, type DraftVersion,
} from "./clearanceStore";
import { FilePreview, Glyph, Pill, verificationTone } from "./clearanceUi";

type Step = 1 | 2 | 3 | 4;
const STEP_TITLES: Record<Step, string> = {
  1: "Importer documents",
  2: "AI Bill of Entry draft",
  3: "Professional review",
  4: "Customs clearance",
};

function pendingFields(fields: DraftField[]): DraftField[] {
  return fields.filter((field) => !field.value.trim());
}

function currentDraft(clearanceCase: ClearanceCase): DraftVersion | undefined {
  return clearanceCase.drafts[clearanceCase.drafts.length - 1];
}

function isFinalized(clearanceCase: ClearanceCase): boolean {
  return currentDraft(clearanceCase)?.kind === "Finalized";
}

/** C&F agent workspace: assignments and the four-step clearance workflow per import request. */
export function CfWorkspace({ agentName, initialStep = 1 }: { agentName: string; initialStep?: Step }) {
  const [cases, setCases] = useState<ClearanceCase[]>([]);
  const [selectedId, setSelectedId] = useState<string>();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [busyId, setBusyId] = useState<string>();

  const reload = useCallback(async () => {
    try {
      const next = await listCases();
      setCases(next);
      setError("");
      setSelectedId((current) => current && next.some((item) => item.id === current) ? current : next[0]?.id);
    } catch (loadError) {
      setError(loadError instanceof Error ? loadError.message : "Assignments could not be loaded.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void reload();
    return subscribeToChanges(() => void reload());
  }, [reload]);

  const selected = cases.find((item) => item.id === selectedId);
  const awaiting = cases.filter((item) => item.status === "Awaiting acceptance").length;

  const accept = async (id: string) => {
    setBusyId(id);
    setError("");
    try {
      await acceptAssignment(id, agentName);
      await reload();
      setSelectedId(id);
    } catch (acceptError) {
      setError(acceptError instanceof Error ? acceptError.message : "The assignment could not be accepted.");
    } finally {
      setBusyId(undefined);
    }
  };

  return <>
    <div className="page-title"><div><div className="eyebrow">C&amp;F CLEARANCE WORKFLOW</div><h1>Clearance management</h1><p>Work through each assigned import request: importer documents, AI draft, your professional review, then customs clearance.</p></div>
      {awaiting > 0 && <Pill tone="amber">{awaiting} assignment{awaiting === 1 ? "" : "s"} awaiting acceptance</Pill>}</div>
    <div className="verification-disclaimer" role="note">AI drafts assist preparation only. Official Customs submission is made by your agency through the Customs system; Tradexa records your submission and clearance updates but does not submit or approve anything.</div>
    {error && <div className="verification-alert" role="alert">{error}</div>}
    <div className="cf-layout">
      <aside className="panel cf-assignments" aria-label="Assigned import requests">
        <div className="cf-panel-head"><h2>Assigned import requests</h2><p>{cases.length} request{cases.length === 1 ? "" : "s"}</p></div>
        {loading ? <p className="verification-empty" role="status">Loading assignments…</p>
          : cases.length === 0 ? <div className="cf-empty"><Glyph name="users" size={22}/><strong>No assignments yet</strong><p>When an importer authorizes your agency for an import request, it appears here for you to accept.</p></div>
          : cases.map((item) => <button key={item.id} className={`cf-assignment ${item.id === selectedId ? "selected" : ""}`} onClick={() => setSelectedId(item.id)}>
            <div><strong>{item.importRequestId}</strong><span>{item.importerName}</span><small>{item.agentName}</small></div>
            <Pill tone={item.status === "Accepted" ? (isFinalized(item) ? "green" : "blue") : "amber"}>{item.status === "Accepted" ? (isFinalized(item) ? "BoE finalized" : "In progress") : "Awaiting acceptance"}</Pill>
          </button>)}
      </aside>
      <div className="cf-main">
        {!selected ? (!loading && <section className="panel cf-empty-main"><h2>Select an import request</h2><p>Choose an assignment to view its documents and clearance steps.</p></section>)
          : selected.status === "Awaiting acceptance"
            ? <section className="panel cf-accept">
              <span className="kicker">ASSIGNMENT REQUEST</span>
              <h2>{selected.importerName} authorized {selected.agentName}</h2>
              <dl className="cf-facts"><div><dt>Import request</dt><dd>{selected.importRequestId}</dd></div><div><dt>Authorized</dt><dd>{formatDate(selected.authorizedAt)} by {selected.authorizedBy}</dd></div></dl>
              <p>Accepting links your agency to this import request. You then get access to every document the importer has uploaded for it, including files they add or replace later.</p>
              <button className="primary" disabled={busyId === selected.id} onClick={() => void accept(selected.id)}>{busyId === selected.id ? "Accepting…" : "Accept assignment"}</button>
            </section>
            : <CaseWorkflow key={selected.id} clearanceCase={selected} agentName={agentName} initialStep={initialStep}/>}
      </div>
    </div>
  </>;
}

function CaseWorkflow({ clearanceCase, agentName, initialStep }: { clearanceCase: ClearanceCase; agentName: string; initialStep: Step }) {
  const [step, setStep] = useState<Step>(initialStep);
  const [documents, setDocuments] = useState<VerificationDocument[]>([]);
  const [documentsLoading, setDocumentsLoading] = useState(true);
  const [documentsError, setDocumentsError] = useState("");
  // What the agent had seen when opening this request; documents newer than this are flagged.
  const [baseline] = useState<Record<string, string>>(clearanceCase.seenVersions);

  const loadDocuments = useCallback(async () => {
    try {
      const next = await loadCaseDocuments(clearanceCase);
      setDocuments(next);
      setDocumentsError("");
      const seen = Object.fromEntries(next.map((document) => [document.id, latestFile(document).id]));
      const changed = next.some((document) => clearanceCase.seenVersions[document.id] !== seen[document.id]);
      if (changed) await updateCase(clearanceCase.id, (current) => ({ ...current, seenVersions: { ...current.seenVersions, ...seen } }));
    } catch (loadError) {
      setDocumentsError(loadError instanceof Error ? loadError.message : "The importer's documents could not be loaded.");
    } finally {
      setDocumentsLoading(false);
    }
  }, [clearanceCase]);

  useEffect(() => {
    void loadDocuments();
    return subscribeToChanges(() => void loadDocuments());
  }, [loadDocuments]);

  const draft = currentDraft(clearanceCase);
  const missingTypes = REQUIRED_DOCUMENT_TYPES.filter((type) => !documents.some((document) => document.type === type));
  const stagesDone = CLEARANCE_STAGES.filter((item) => latestUpdateForStage(clearanceCase, item.stage)).length;
  const stepState: Record<Step, { done: boolean; note: string }> = {
    1: { done: !documentsLoading && missingTypes.length === 0 && documents.length > 0, note: documentsLoading ? "Loading…" : missingTypes.length ? `${missingTypes.length} required type${missingTypes.length === 1 ? "" : "s"} missing` : `${documents.length} document${documents.length === 1 ? "" : "s"}` },
    2: { done: Boolean(draft), note: draft ? `${pendingFields([...clearanceCase.drafts].reverse().find((item) => item.kind === "AI draft" || item.kind === "Manual draft")?.fields ?? draft.fields).length} fields pending in draft` : "No draft yet" },
    3: { done: isFinalized(clearanceCase), note: isFinalized(clearanceCase) ? "Finalized" : draft ? `${pendingFields(draft.fields).length} fields pending` : "Waiting for draft" },
    4: { done: stagesDone === CLEARANCE_STAGES.length, note: `${stagesDone} of ${CLEARANCE_STAGES.length} stages updated` },
  };

  return <>
    <section className="panel cf-case-head">
      <div><span className="kicker">IMPORT REQUEST</span><h2>{clearanceCase.importRequestId}</h2><p>{clearanceCase.importerName} · {clearanceCase.agentName}</p></div>
      <dl className="cf-facts"><div><dt>Authorized by importer</dt><dd>{formatDate(clearanceCase.authorizedAt)}</dd></div><div><dt>Accepted</dt><dd>{clearanceCase.acceptedAt ? `${formatDate(clearanceCase.acceptedAt)} by ${clearanceCase.acceptedBy}` : "—"}</dd></div></dl>
    </section>
    <nav className="cf-steps" aria-label="Clearance steps">
      {([1, 2, 3, 4] as Step[]).map((item) => <button key={item} className={`${step === item ? "active" : ""} ${stepState[item].done ? "done" : ""}`} onClick={() => setStep(item)} aria-current={step === item ? "step" : undefined}>
        <span>{stepState[item].done ? <Glyph name="check" size={13}/> : item}</span>
        <div><strong>{STEP_TITLES[item]}</strong><small>{stepState[item].note}</small></div>
      </button>)}
    </nav>
    {step === 1 && <DocumentsStep documents={documents} loading={documentsLoading} error={documentsError} missingTypes={missingTypes} baseline={baseline} onNext={() => setStep(2)}/>}
    {step === 2 && <DraftStep clearanceCase={clearanceCase} documents={documents} documentsLoading={documentsLoading} agentName={agentName} onReview={() => setStep(3)}/>}
    {step === 3 && <ReviewStep clearanceCase={clearanceCase} agentName={agentName} onGenerate={() => setStep(2)} onNext={() => setStep(4)}/>}
    {step === 4 && <ClearanceStep clearanceCase={clearanceCase} agentName={agentName}/>}
  </>;
}

// ---- Step 1 -------------------------------------------------------------------------------

function DocumentsStep({ documents, loading, error, missingTypes, baseline, onNext }: {
  documents: VerificationDocument[]; loading: boolean; error: string; missingTypes: string[]; baseline: Record<string, string>; onNext: () => void;
}) {
  const [preview, setPreview] = useState<{ file: Blob; name: string }>();
  return <section className="panel cf-step">
    <div className="cf-step-head"><div><span className="kicker">STEP 1</span><h2>Importer documents</h2><p>Shared directly from the importer's Document Center for this request. New and replaced files appear automatically; nothing needs to be uploaded twice.</p></div>
      <button className="secondary" onClick={onNext}>Continue to AI draft</button></div>
    {error && <div className="verification-alert" role="alert">{error}</div>}
    {!loading && missingTypes.length > 0 && <div className="cf-pending" role="status"><Glyph name="alert"/><div><strong>Pending from the importer</strong><p>{missingTypes.join(", ")}</p></div></div>}
    {loading ? <p className="verification-empty" role="status">Loading the importer's documents…</p>
      : documents.length === 0 ? <div className="cf-empty"><Glyph name="file" size={22}/><strong>No documents uploaded yet</strong><p>The importer hasn't uploaded documents for this request. They'll appear here as soon as they do.</p></div>
      : <div className="verification-table-wrap"><table className="verification-table">
        <thead><tr><th>Document</th><th>Uploaded</th><th>AI verification</th><th>Actions</th></tr></thead>
        <tbody>{documents.map((document) => {
          const file = latestFile(document);
          const seen = baseline[document.id];
          const unresolved = document.issues.filter((issue) => !issue.resolved).length;
          return <tr key={document.id}>
            <td><div className="verification-file-cell"><span className="file-tile blue"><Glyph name="file"/></span><div>
              <strong>{document.type} {!seen ? <Pill tone="purple">New</Pill> : seen !== file.id ? <Pill tone="purple">Updated</Pill> : null}</strong>
              <p>{file.name} · {formatSize(file.size)} · {document.versions.length} version{document.versions.length === 1 ? "" : "s"}</p>
              {document.identifiedDocumentType && <small>AI identified: {document.identifiedDocumentType}</small>}
            </div></div></td>
            <td>{formatDate(file.uploadedAt)}</td>
            <td><Pill tone={verificationTone(document.status)}>{document.status}</Pill>{document.issues.length > 0 && <p className="cf-muted">{unresolved} unresolved of {document.issues.length} issue{document.issues.length === 1 ? "" : "s"}</p>}{!document.submittedAt && !document.verificationId && <p className="cf-muted">Not yet submitted for verification</p>}</td>
            <td><div className="verification-row-actions">
              <button className="text-button" onClick={() => setPreview({ file: file.file, name: file.name })}>Preview</button>
              <button className="text-button" onClick={() => openBlob(file.file)}>View</button>
              <button className="text-button" onClick={() => downloadBlob(file.file, file.name)}>Download</button>
            </div></td>
          </tr>;
        })}</tbody>
      </table></div>}
    {preview && <FilePreview file={preview.file} name={preview.name} onClose={() => setPreview(undefined)}/>}
  </section>;
}

// ---- Step 2 -------------------------------------------------------------------------------

function confidenceLabel(value?: number): string {
  return value === undefined ? "Not provided" : `${Math.round(value * 100)}%`;
}

function DraftStep({ clearanceCase, documents, documentsLoading, agentName, onReview }: {
  clearanceCase: ClearanceCase; documents: VerificationDocument[]; documentsLoading: boolean; agentName: string; onReview: () => void;
}) {
  const [generating, setGenerating] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const generated = [...clearanceCase.drafts].reverse().find((item) => item.kind === "AI draft" || item.kind === "Manual draft");
  const finalized = isFinalized(clearanceCase);
  const outdated = generated && documents.some((document) => !generated.basedOn.some((item) => item.documentId === document.id && item.versionId === latestFile(document).id));

  const save = async (create: () => Promise<DraftVersion> | DraftVersion) => {
    setGenerating(true);
    setError("");
    setNotice("");
    try {
      const draft = await create();
      await updateCase(clearanceCase.id, (current) => ({ ...current, drafts: [...current.drafts, { ...draft, version: current.drafts.length + 1 }] }));
      setNotice(draft.kind === "AI draft" ? `Draft created from ${draft.basedOn.length} document${draft.basedOn.length === 1 ? "" : "s"}. Review it in step 3.` : "Manual draft started. Every field is pending until you fill it in step 3.");
    } catch (generateError) {
      setError(generateError instanceof Error ? generateError.message : "The draft could not be created.");
    } finally {
      setGenerating(false);
    }
  };

  const pending = generated ? pendingFields(generated.fields) : [];
  return <section className="panel cf-step">
    <div className="cf-step-head"><div><span className="kicker">STEP 2</span><h2>AI Bill of Entry preparation</h2><p>Extracts declaration fields from the importer's current documents. Values not found in the documents are left pending, never guessed.</p></div></div>
    <div className="cf-generate">
      <button className="primary cf-generate-button" disabled={generating || documentsLoading || documents.length === 0} onClick={() => void save(() => generateBillOfEntryDraft(clearanceCase, documents, agentName))}>
        <Glyph name="sparkle" size={18}/>{generating ? `Reading ${documents.length} document${documents.length === 1 ? "" : "s"}…` : generated ? "Regenerate Draft Bill of Entry with AI" : "Generate Draft Bill of Entry with AI"}
      </button>
      <p>{documentsLoading ? "Loading documents…" : documents.length === 0 ? "Waiting for the importer to upload documents." : `Uses the latest version of ${documents.length} importer document${documents.length === 1 ? "" : "s"}. Drafts can be generated before every document is available.`}{finalized && " The finalized version stays in the history; a new draft has to be reviewed and finalized again."}</p>
    </div>
    {!billOfEntryServiceConfigured && <div className="cf-pending" role="status"><Glyph name="alert"/><div><strong>AI service not connected</strong><p>Set VITE_BILL_OF_ENTRY_ENDPOINT to enable AI extraction. You can still prepare the declaration yourself.</p><button className="secondary" disabled={generating} onClick={() => void save(() => manualDraft(clearanceCase, documents, agentName))}>Start a manual draft</button></div></div>}
    {error && <div className="verification-alert" role="alert">{error}</div>}
    {notice && <p className="profile-saved" role="status">{notice}</p>}
    {outdated && <div className="cf-pending" role="status"><Glyph name="alert"/><div><strong>Documents changed since this draft</strong><p>The importer added or replaced documents after version {generated.version} was created. Regenerate to include them.</p></div></div>}
    {!generated ? <div className="cf-empty"><Glyph name="sparkle" size={22}/><strong>No draft yet</strong><p>Generate a draft to see extracted values, their sources and confidence.</p></div> : <>
      <div className="cf-draft-meta"><span>Version {generated.version} · {generated.kind}</span><span>{formatDate(generated.createdAt)} · {generated.createdBy}</span><span>{generated.fields.length - pending.length} of {generated.fields.length} fields found · {pending.length} pending</span></div>
      {generated.inconsistencies.length > 0 && <div className="cf-issues red"><strong>Inconsistencies between documents</strong>{generated.inconsistencies.map((item, index) => <div key={index}><p><b>{item.field ?? "General"}:</b> {item.explanation}</p>{item.values?.map((value, valueIndex) => <small key={valueIndex}>{value.document}{value.page ? ` p.${value.page}` : ""}: {value.value}</small>)}</div>)}</div>}
      {generated.missingInformation.length > 0 && <div className="cf-issues amber"><strong>Missing information</strong>{generated.missingInformation.map((item, index) => <p key={index}><b>{item.field ?? "General"}:</b> {item.explanation}</p>)}</div>}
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

function ReviewStep({ clearanceCase, agentName, onGenerate, onNext }: { clearanceCase: ClearanceCase; agentName: string; onGenerate: () => void; onNext: () => void }) {
  const draft = currentDraft(clearanceCase);
  const [fields, setFields] = useState<DraftField[]>(draft?.fields ?? []);
  const [generalComment, setGeneralComment] = useState(draft?.generalComment ?? "");
  const [confirmed, setConfirmed] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [openVersion, setOpenVersion] = useState<string>();
  const draftId = draft?.id;

  useEffect(() => {
    // A new version (for example a regenerated AI draft) replaces the working copy.
    setFields(draft?.fields ?? []);
    setGeneralComment(draft?.generalComment ?? "");
    setConfirmed(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draftId]);

  const dirty = useMemo(() => Boolean(draft) && (changedFields(draft?.fields, fields).length > 0 || (draft?.generalComment ?? "") !== generalComment), [draft, fields, generalComment]);
  if (!draft) return <section className="panel cf-step"><div className="cf-empty"><Glyph name="edit" size={22}/><strong>Nothing to review yet</strong><p>Generate or start a draft Bill of Entry first.</p><button className="primary" onClick={onGenerate}>Go to step 2</button></div></section>;

  const pending = pendingFields(fields);
  const finalized = draft.kind === "Finalized" && !dirty;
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
      await updateCase(clearanceCase.id, (current) => ({
        ...current,
        drafts: [...current.drafts, {
          ...draft,
          id: crypto.randomUUID(),
          version: current.drafts.length + 1,
          kind: finalize ? "Finalized" : "Agent revision",
          createdAt: new Date().toISOString(),
          createdBy: agentName,
          fields: fields.map((field) => ({ ...field, value: field.value.trim(), comment: field.comment?.trim() || undefined })),
          generalComment: generalComment.trim() || undefined,
          finalizedBy: finalize ? agentName : undefined,
        }],
      }));
      setNotice(finalize ? "Bill of Entry finalized. Submit it through the Customs system, then record it in step 4." : "Review saved as a new version.");
      setConfirmed(false);
    } catch (saveError) {
      setError(saveError instanceof Error ? saveError.message : "The review could not be saved.");
    } finally {
      setSaving(false);
    }
  };

  const groups = [...new Set(fields.map((field) => field.group))];
  return <section className="panel cf-step">
    <div className="cf-step-head"><div><span className="kicker">STEP 3</span><h2>C&amp;F professional review</h2><p>Correct values, fill in missing information and add comments. The original AI value is kept next to every correction.</p></div>
      {finalized ? <Pill tone="green">Finalized v{draft.version}</Pill> : dirty ? <Pill tone="amber">Unsaved changes</Pill> : <Pill>Version {draft.version} · {draft.kind}</Pill>}</div>
    {error && <div className="verification-alert" role="alert">{error}</div>}
    {notice && <p className="profile-saved" role="status">{notice}</p>}
    {groups.map((group) => <fieldset className="cf-review-group" key={group}><legend>{group}</legend>
      {fields.filter((field) => field.group === group).map((field) => {
        const corrected = field.value.trim() !== (field.aiValue ?? "");
        return <div className={`cf-review-field ${field.value.trim() ? "" : "pending"}`} key={field.key}>
          <label>{field.label}{!field.value.trim() && <Pill tone="amber">Pending</Pill>}{field.value.trim() && corrected && <Pill tone="purple">{field.aiValue ? "Corrected" : "Added by agent"}</Pill>}
            <input value={field.value} onChange={(event) => setField(field.key, { value: event.target.value })} placeholder="Pending — enter the value or N/A"/>
          </label>
          <p className="cf-ai-value">AI value: {field.aiValue ? <>{field.aiValue}{field.sourceDocument && <> · {field.sourceDocument}{field.page ? ` p.${field.page}` : ""}</>}{field.confidence !== undefined && <> · {confidenceLabel(field.confidence)}</>}</> : <em>not found in documents</em>}</p>
          <input className="cf-comment" value={field.comment ?? ""} onChange={(event) => setField(field.key, { comment: event.target.value })} placeholder="Comment (optional)" aria-label={`Comment for ${field.label}`}/>
        </div>;
      })}
    </fieldset>)}
    <label className="cf-general-comment">Review comments<textarea value={generalComment} onChange={(event) => setGeneralComment(event.target.value)} placeholder="Notes on this declaration for your records and the importer" rows={3}/></label>
    <div className="cf-finalize">
      <label className="cf-confirm"><input type="checkbox" checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} disabled={finalized}/>I have checked every field against the source documents and confirm this Bill of Entry is ready for official submission by our agency.</label>
      <div className="cf-finalize-actions">
        <button className="secondary" disabled={saving || !dirty} onClick={() => void saveVersion(false)}>Save review</button>
        <button className="primary" disabled={saving || finalized} onClick={() => void saveVersion(true)}><Glyph name="shield"/>{saving ? "Saving…" : "Finalize Bill of Entry"}</button>
        {finalized && <button className="secondary" onClick={onNext}>Continue to customs clearance</button>}
      </div>
      {pending.length > 0 && <p className="cf-muted">{pending.length} field{pending.length === 1 ? "" : "s"} pending: {pending.map((field) => field.label).join(", ")}.</p>}
    </div>
    <div className="cf-history"><h3>Version history</h3>
      {[...clearanceCase.drafts].reverse().map((version) => {
        const previous = clearanceCase.drafts.find((item) => item.version === version.version - 1);
        const changes = version.kind === "AI draft" || version.kind === "Manual draft" ? [] : changedFields(previous?.fields, version.fields);
        return <article key={version.id}>
          <button className="cf-history-row" onClick={() => setOpenVersion(openVersion === version.id ? undefined : version.id)} aria-expanded={openVersion === version.id}>
            <strong>v{version.version} · {version.kind}</strong><span>{formatDate(version.createdAt)} · {version.createdBy}</span>
            <span>{version.kind === "AI draft" || version.kind === "Manual draft" ? `${pendingFields(version.fields).length} pending` : `${changes.length} change${changes.length === 1 ? "" : "s"}`}</span>
          </button>
          {openVersion === version.id && <div className="cf-history-detail">
            {changes.length === 0 ? <p className="cf-muted">{version.kind === "AI draft" || version.kind === "Manual draft" ? `Created from ${version.basedOn.length} document${version.basedOn.length === 1 ? "" : "s"}.` : "No field changes in this version."}</p>
              : changes.map((field) => {
                const before = previous?.fields.find((item) => item.key === field.key);
                return <p key={field.key}><b>{field.label}:</b> {before?.value || <em>pending</em>} → {field.value || <em>pending</em>}{field.comment && <> · “{field.comment}”</>}</p>;
              })}
            {version.generalComment && <p><b>Comments:</b> {version.generalComment}</p>}
          </div>}
        </article>;
      })}
    </div>
  </section>;
}

// ---- Step 4 -------------------------------------------------------------------------------

function ClearanceStep({ clearanceCase, agentName }: { clearanceCase: ClearanceCase; agentName: string }) {
  const [documentType, setDocumentType] = useState(CLEARANCE_DOCUMENT_TYPES[0].type);
  const [uploading, setUploading] = useState(false);
  const [stage, setStage] = useState<string>(CLEARANCE_STAGES[0].stage);
  const [note, setNote] = useState("");
  const [attached, setAttached] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [preview, setPreview] = useState<{ file: Blob; name: string }>();
  const finalized = isFinalized(clearanceCase);

  const upload = async (files: FileList | null) => {
    if (!files?.length) return;
    setError("");
    setNotice("");
    const list = Array.from(files);
    const invalid = list.map((file) => [file.name, validateUpload(file)] as const).filter(([, message]) => message);
    if (invalid.length) {
      setError(invalid.map(([name, message]) => `${name}: ${message}`).join(" "));
      return;
    }
    setUploading(true);
    try {
      const uploadedAt = new Date().toISOString();
      const added = await Promise.all(list.map(async (file) => ({
        id: crypto.randomUUID(), type: documentType, name: file.name, size: file.size, mimeType: file.type, uploadedAt, uploadedBy: agentName,
        file: new Blob([await file.arrayBuffer()], { type: file.type || "application/octet-stream" }),
      })));
      await updateCase(clearanceCase.id, (current) => ({ ...current, clearanceDocuments: [...current.clearanceDocuments, ...added] }));
      setNotice(`${added.length} file${added.length === 1 ? "" : "s"} uploaded as ${documentType}. The importer can now see ${added.length === 1 ? "it" : "them"}.`);
    } catch (uploadError) {
      setError(uploadError instanceof Error ? uploadError.message : "The file could not be uploaded.");
    } finally {
      setUploading(false);
    }
  };

  const expected = CLEARANCE_STAGES.find((item) => item.stage === stage);
  const expectedMissing = expected && !clearanceCase.clearanceDocuments.some((document) => document.type === expected.document);

  const addUpdate = async () => {
    setError("");
    setNotice("");
    setSaving(true);
    try {
      await updateCase(clearanceCase.id, (current) => ({
        ...current,
        statusUpdates: [...current.statusUpdates, { id: crypto.randomUUID(), stage, note: note.trim(), at: new Date().toISOString(), by: agentName, documentIds: attached }],
      }));
      setNote("");
      setAttached([]);
      setNotice(`Status updated: ${stage}. The importer sees this on their Clearance page.`);
    } catch (saveError) {
      setError(saveError instanceof Error ? saveError.message : "The status could not be updated.");
    } finally {
      setSaving(false);
    }
  };

  return <section className="panel cf-step">
    <div className="cf-step-head"><div><span className="kicker">STEP 4</span><h2>Customs clearance</h2><p>Record official Customs documents and clearance progress. The importer sees every update and document here on their Clearance page.</p></div></div>
    {!finalized && <div className="cf-pending" role="status"><Glyph name="alert"/><div><strong>Bill of Entry not finalized</strong><p>You can record clearance updates now, but the reviewed Bill of Entry in step 3 is still pending.</p></div></div>}
    {error && <div className="verification-alert" role="alert">{error}</div>}
    {notice && <p className="profile-saved" role="status">{notice}</p>}
    <div className="cf-clearance-grid">
      <div className="cf-subpanel">
        <h3>Clearance documents</h3>
        <div className="cf-upload-row">
          <label>Document type<select value={documentType} onChange={(event) => setDocumentType(event.target.value)}>{CLEARANCE_DOCUMENT_TYPES.map((item) => <option key={item.type} value={item.type}>{item.type}{item.optional ? " (if applicable)" : ""}</option>)}</select></label>
          <label className={`primary verification-file-picker ${uploading ? "disabled" : ""}`}><Glyph name="upload"/>{uploading ? "Uploading…" : "Upload"}<input type="file" accept=".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png" multiple disabled={uploading} onChange={(event) => { void upload(event.currentTarget.files); event.currentTarget.value = ""; }}/></label>
        </div>
        <ul className="cf-doc-checklist">
          {CLEARANCE_DOCUMENT_TYPES.map((item) => {
            const files = clearanceCase.clearanceDocuments.filter((document) => document.type === item.type);
            if (item.type === "Other supporting document" && files.length === 0) return null;
            return <li key={item.type}>
              <div><strong>{item.type}</strong>{files.length === 0 ? <Pill tone={item.optional ? "slate" : "amber"}>{item.optional ? "If applicable" : "Pending"}</Pill> : <Pill tone="green">{files.length} uploaded</Pill>}</div>
              {files.map((file) => <div className="cf-doc-file" key={file.id}><span>{file.name} · {formatSize(file.size)} · {formatDate(file.uploadedAt)}</span>
                <span><button className="text-button" onClick={() => setPreview({ file: file.file, name: file.name })}>Preview</button><button className="text-button" onClick={() => downloadBlob(file.file, file.name)}>Download</button></span></div>)}
            </li>;
          })}
        </ul>
      </div>
      <div className="cf-subpanel">
        <h3>Update clearance status</h3>
        <label>Stage<select value={stage} onChange={(event) => setStage(event.target.value)}>{CLEARANCE_STAGES.map((item) => <option key={item.stage}>{item.stage}{"optional" in item && item.optional ? " (if applicable)" : ""}</option>)}</select></label>
        {expectedMissing && <p className="cf-muted">Expected supporting document: {expected.document} (not uploaded yet).</p>}
        <label>Note for the importer<textarea rows={3} value={note} onChange={(event) => setNote(event.target.value)} placeholder="e.g. Assessment received; duty amount and payment deadline"/></label>
        {clearanceCase.clearanceDocuments.length > 0 && <fieldset className="cf-attach"><legend>Supporting documents</legend>{clearanceCase.clearanceDocuments.map((document) => <label key={document.id}><input type="checkbox" checked={attached.includes(document.id)} onChange={(event) => setAttached((current) => event.target.checked ? [...current, document.id] : current.filter((id) => id !== document.id))}/>{document.type}: {document.name}</label>)}</fieldset>}
        <button className="primary" disabled={saving} onClick={() => void addUpdate()}>{saving ? "Saving…" : "Record status update"}</button>
      </div>
    </div>
    <ClearanceTimeline clearanceCase={clearanceCase} onPreview={setPreview}/>
    {preview && <FilePreview file={preview.file} name={preview.name} onClose={() => setPreview(undefined)}/>}
  </section>;
}

/** Stage-by-stage clearance progress; shown to the agent and, read-only, to the importer. */
export function ClearanceTimeline({ clearanceCase, onPreview }: { clearanceCase: ClearanceCase; onPreview: (file: { file: Blob; name: string }) => void }) {
  return <div className="cf-timeline"><h3>Clearance progress</h3>
    <ol>{CLEARANCE_STAGES.map((item) => {
      const update = latestUpdateForStage(clearanceCase, item.stage);
      const documents = clearanceCase.clearanceDocuments.filter((document) => update?.documentIds.includes(document.id));
      return <li key={item.stage} className={update ? "done" : ""}>
        <span>{update ? <Glyph name="check" size={12}/> : null}</span>
        <div><strong>{item.stage}{"optional" in item && item.optional ? " (if applicable)" : ""}</strong>
          {update ? <><small>{formatDate(update.at)} · {update.by}</small>{update.note && <p>{update.note}</p>}
            {documents.map((document) => <button key={document.id} className="text-button" onClick={() => onPreview({ file: document.file, name: document.name })}>{document.type}: {document.name}</button>)}</>
            : <small>Pending</small>}
        </div>
      </li>;
    })}</ol>
  </div>;
}
