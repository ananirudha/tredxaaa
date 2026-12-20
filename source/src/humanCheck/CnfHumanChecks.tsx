// C&F agent: human check assignments the administrator gave this agent. Open the original,
// check it, upload the corrected file with checking notes, and submit it to the administrator
// (never directly to the requester). Decisions on each returned version are shown here.

import { useCallback, useEffect, useRef, useState } from "react";
import { FilePreview, Pill } from "../clearanceUi";
import { PageTitle } from "../ui";
import { downloadBlob, errorText, formatDate, formatSize, startPolling } from "../tradeApi";
import { DECISION_TONES, HUMAN_CHECK_TONES, humanCheckApi, type AgentAssignment } from "../humanCheckApi";

const ACCEPT = ".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png";
const CHECKLIST = [
  "Missing information (required fields, signatures, stamps, dates)",
  "Incorrect entries (values, quantities, HS code, names, references)",
  "Formatting issues (layout, legibility, page order)",
  "Discrepancies with the order and the other trade documents",
];

function formatDay(value: string | null): string {
  return value ? new Date(`${value}T00:00:00`).toLocaleDateString(undefined, { dateStyle: "medium" }) : "—";
}

export function CnfHumanChecks({ focusId }: { focusId?: string }) {
  const [items, setItems] = useState<AgentAssignment[]>();
  const [selectedId, setSelectedId] = useState<string | undefined>(focusId);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try {
      const next = await humanCheckApi.assignments();
      setItems(next);
      setSelectedId((current) => current && next.some((item) => item.id === current) ? current : next.find((item) => item.can_submit)?.id ?? next[0]?.id);
      setError("");
    } catch (loadError) { setError(errorText(loadError, "Your human check assignments could not be loaded.")); setItems((current) => current ?? []); }
  }, []);
  useEffect(() => { void load(); return startPolling(() => void load()); }, [load]);
  const selected = items?.find((item) => item.id === selectedId);
  const openCount = items?.filter((item) => item.can_submit).length ?? 0;

  return <>
    <PageTitle eyebrow="HUMAN CHECK ASSIGNMENTS" title="Human check assignments" sub="Documents the Tradexa administrator assigned to you for manual checking and correction. Return each corrected file to the administrator with your checking notes."/>
    {error && <div className="verification-alert" role="alert">{error}</div>}
    {!items ? <p className="verification-empty" role="status">Loading assignments…</p>
      : items.length === 0 ? <section className="panel cf-empty-main"><h2>No assignments yet</h2><p>When the administrator assigns a human check to you, it appears here and you are notified.</p></section>
      : <>
        <section className="panel">
          <div className="verification-results-head"><div><h2>Assignments</h2><p>{openCount} waiting for your work · {items.length} in total</p></div></div>
          <div className="verification-table-wrap"><table className="verification-table">
            <thead><tr><th>Assignment</th><th>Original file</th><th>Requester</th><th>Order</th><th>Assigned</th><th>Deadline</th><th>Status</th><th>Action</th></tr></thead>
            <tbody>{items.map((item) => <tr key={item.id} className={item.id === selectedId ? "hc-selected" : ""}>
              <td><strong>{item.reference}</strong><p className="cf-muted">{item.request_reference}</p></td>
              <td><strong>{item.document_label}</strong><p className="cf-muted">{item.filename}</p></td>
              <td>{item.requester_name}<p className="cf-muted">{item.requester_company} · {item.requester_role}</p></td>
              <td>{item.import_request_reference ?? "—"}</td>
              <td>{formatDate(item.assigned_at)}</td>
              <td>{formatDay(item.deadline)}{item.overdue && <p><Pill tone="red">Overdue</Pill></p>}</td>
              <td><Pill tone={HUMAN_CHECK_TONES[item.status]}>{item.status_label}</Pill></td>
              <td><button className="text-button" onClick={() => setSelectedId(item.id)}>{item.can_submit ? "Open" : "View"}</button></td>
            </tr>)}</tbody>
          </table></div>
        </section>
        {selected && <AssignmentPanel key={selected.id} item={selected} onChanged={(next) => setItems((current) => current?.map((item) => item.id === next.id ? next : item))}/>}
      </>}
  </>;
}

function AssignmentPanel({ item, onChanged }: { item: AgentAssignment; onChanged: (item: AgentAssignment) => void }) {
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState(0);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [file, setFile] = useState<File>();
  const [notes, setNotes] = useState("");
  const [preview, setPreview] = useState<{ file: Blob; name: string }>();
  const picker = useRef<HTMLInputElement>(null);
  const active = item.assignment_status === "ACTIVE";
  const lastReturn = item.returns.at(-1);

  const original = async (action: "preview" | "download") => {
    setError("");
    try {
      const blob = await humanCheckApi.assignmentOriginal(item.id);
      if (action === "preview") setPreview({ file: blob, name: item.filename }); else downloadBlob(blob, item.filename);
    } catch (fileError) { setError(errorText(fileError, "The original file could not be opened.")); }
  };
  const returned = async (returnId: string, name: string) => {
    setError("");
    try { setPreview({ file: await humanCheckApi.assignmentReturnFile(item.id, returnId), name }); }
    catch (fileError) { setError(errorText(fileError, "The file could not be opened.")); }
  };
  const start = async () => {
    setBusy(true); setError(""); setNotice("");
    try { onChanged(await humanCheckApi.start(item.id)); setNotice("Status changed to Under Review."); }
    catch (startError) { setError(errorText(startError, "The check could not be started.")); }
    finally { setBusy(false); }
  };
  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!file) { setError("Choose the corrected file."); return; }
    if (notes.trim().length < 3) { setError("Add checking notes explaining the corrections or issues you found."); return; }
    setBusy(true); setError(""); setNotice(""); setProgress(0);
    try {
      const next = await humanCheckApi.submitCorrection(item.id, file, notes.trim(), (fraction) => setProgress(Math.round(fraction * 100)));
      onChanged(next);
      setFile(undefined); setNotes("");
      setNotice("Corrected file submitted to the Administrator. You'll be notified when it's accepted or returned.");
    } catch (submitError) { setError(errorText(submitError, "The corrected file could not be submitted.")); }
    finally { setBusy(false); }
  };

  return <section className="panel cf-step" aria-labelledby="hc-assignment-title">
    <div className="cf-step-head"><div><span className="kicker">{item.reference} · {item.request_reference}</span><h2 id="hc-assignment-title">{item.document_label}</h2>
      <p>{item.filename} · {formatSize(item.original_size)} · requested by {item.requester_name} ({item.requester_company}, {item.requester_role}){item.import_request_reference ? ` · order ${item.import_request_reference}` : ""}</p></div>
      <div className="verification-row-actions">
        {active && <><button className="secondary" onClick={() => void original("preview")}>Preview original</button><button className="secondary" onClick={() => void original("download")}>Download original</button></>}
        {item.can_start && <button className="primary" disabled={busy} onClick={() => void start()}>Start review</button>}
      </div></div>
    <dl className="cf-facts">
      <div><dt>Status</dt><dd><Pill tone={HUMAN_CHECK_TONES[item.status]}>{item.status_label}</Pill></dd></div>
      <div><dt>Assigned</dt><dd>{formatDate(item.assigned_at)}</dd></div>
      <div><dt>Deadline</dt><dd>{formatDay(item.deadline)}{item.overdue ? " (overdue)" : ""}</dd></div>
    </dl>
    {item.instructions && <div className="cf-pending-note"><strong>Administrator's instructions:</strong> {item.instructions}</div>}
    {error && <div className="verification-alert" role="alert">{error}</div>}
    {notice && <div className="verification-notice" role="status">{notice}</div>}
    {!active && <p className="cf-muted">This check is complete. The original file is no longer available to you; your returned files and the administrator's decision stay below.</p>}

    {item.can_submit && <>
      <h3>Check the document</h3>
      <ul className="hc-checklist">{CHECKLIST.map((line) => <li key={line}>{line}</li>)}</ul>
      <p className="cf-muted">Correct the document with your own editing tools, then upload the corrected file here. It goes to the Tradexa administrator for review, not to the requester.</p>
      {item.status === "REVISION_REQUIRED" && lastReturn?.decision_note && <div className="verification-alert" role="note"><strong>Further correction requested:</strong> {lastReturn.decision_note}</div>}
      <form onSubmit={(event) => void submit(event)} className="hc-return-form">
        <label className="secondary verification-file-picker">{file ? `Selected: ${file.name}` : "Choose corrected file"}<input ref={picker} type="file" accept={ACCEPT} onChange={(event) => { setFile(event.currentTarget.files?.[0]); setError(""); }} disabled={busy}/></label>
        <small className="cf-muted">PDF, JPG or PNG{file ? ` · ${formatSize(file.size)}` : ""}</small>
        <label>Checking notes<textarea rows={5} maxLength={4000} value={notes} onChange={(event) => setNotes(event.target.value)} placeholder="What you checked, the discrepancies you found and what you corrected" disabled={busy} required/></label>
        {busy && progress > 0 && <progress max={100} value={progress} aria-label="Upload progress"/>}
        <div className="modal-actions"><button className="primary" disabled={busy || !file || notes.trim().length < 3}>{busy ? "Submitting…" : "Submit to Administrator"}</button></div>
      </form>
    </>}
    {item.status === "SUBMITTED_TO_ADMIN" && <p className="cf-pending-note">Your corrected file is with the administrator. You'll see here whether it's accepted or returned for further correction.</p>}

    <h3>Returned files</h3>
    {item.returns.length === 0 ? <p className="cf-muted">Nothing returned yet.</p> : <div className="verification-table-wrap"><table className="verification-table">
      <thead><tr><th>Version</th><th>File</th><th>Your notes</th><th>Administrator's decision</th><th/></tr></thead>
      <tbody>{[...item.returns].reverse().map((row) => <tr key={row.id}>
        <td>v{row.version}<p className="cf-muted">{formatDate(row.submitted_at)}</p></td>
        <td>{row.filename}<p className="cf-muted">{formatSize(row.size)}</p></td>
        <td className="hc-notes">{row.notes}</td>
        <td><Pill tone={DECISION_TONES[row.decision]}>{row.decision_label}</Pill>{row.decision_note && <p>{row.decision_note}</p>}{row.decided_at && <p className="cf-muted">{formatDate(row.decided_at)}</p>}</td>
        <td><button className="text-button" onClick={() => void returned(row.id, row.filename)}>Preview</button></td>
      </tr>)}</tbody>
    </table></div>}
    {preview && <FilePreview file={preview.file} name={preview.name} onClose={() => setPreview(undefined)}/>}
  </section>;
}
