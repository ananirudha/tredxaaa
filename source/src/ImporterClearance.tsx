import { useCallback, useEffect, useState } from "react";
import { AssignmentEvents, ClearanceTimeline } from "./CfWorkspace";
import { NewImportRequestForm } from "./DocumentVerification";
import { FilePreview, Glyph, LegacyDataNotice, Pill } from "./clearanceUi";
import {
  ASSIGNMENT_LABELS, dismissLegacyNotice, errorText, formatDate, hasLegacyBrowserData, startPolling, tradeApi,
  type Agent, type Assignment, type AssignmentDetail, type ComplaintCategory, type ImportRequest, type Requirements,
} from "./tradeApi";

/**
 * The importer authorizes a C&F agent for one of their import requests. A request that already
 * has an agent shows that assignment instead of replacing it.
 */
export function AssignAgentModal({ agent, initialRequestId, onClose, onOpenAssignment }: {
  agent: Pick<Agent, "id" | "company">; initialRequestId?: string; onClose: () => void; onOpenAssignment: (assignmentId: string) => void;
}) {
  const [requests, setRequests] = useState<ImportRequest[]>();
  const [requirements, setRequirements] = useState<Requirements>();
  const [importRequestId, setImportRequestId] = useState(initialRequestId ?? "");
  const [authorized, setAuthorized] = useState(false);
  const [creating, setCreating] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState<Assignment>();

  useEffect(() => {
    tradeApi.listRequests().then((list) => {
      const open = list.filter((item) => item.status === "OPEN" || item.status === "IN_CLEARANCE");
      setRequests(open);
      setImportRequestId((current) => current && open.some((item) => item.id === current) ? current : open.find((item) => !item.assignment)?.id ?? open[0]?.id ?? "");
    }).catch((loadError: unknown) => { setRequests([]); setError(errorText(loadError)); });
    tradeApi.requirements().then(setRequirements).catch(() => undefined);
  }, []);

  const request = requests?.find((item) => item.id === importRequestId);
  const existing = request?.assignment;

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setError("");
    if (!request) { setError("Choose an import request."); return; }
    if (!authorized) { setError(`Confirm that you authorize ${agent.company} for this import request.`); return; }
    setSaving(true);
    try {
      setDone(await tradeApi.authorize(request.id, agent.id));
    } catch (assignError) {
      setError(errorText(assignError, "The agent could not be assigned."));
    } finally {
      setSaving(false);
    }
  };

  return <div className="modal-backdrop" onClick={onClose}>
    <form className="modal cf-assign-modal" role="dialog" aria-modal="true" aria-labelledby="cf-assign-title" onClick={(event) => event.stopPropagation()} onSubmit={submit}>
      <div className="modal-top"><div><span className="kicker">ASSIGN C&amp;F AGENT</span><h2 id="cf-assign-title">{agent.company}</h2></div><button type="button" aria-label="Close" onClick={onClose}>×</button></div>
      {done ? <>
        <div className="cf-success"><Glyph name="check" size={18}/><div><strong>{done.existing ? "Already assigned" : "Authorization sent"}</strong><p>{done.existing ? `${done.agent_company} is already assigned to ${done.import_request_reference}.` : `${agent.company} can now accept ${done.import_request_reference}. Once accepted, they can see all documents you upload for it, including later ones.`}</p></div></div>
        <div className="modal-actions"><button type="button" className="secondary" onClick={onClose}>Close</button><button type="button" className="primary" onClick={() => onOpenAssignment(done.id)}>View assignment</button></div>
      </> : creating && requirements ? <NewImportRequestForm ports={requirements.ports} onCancel={() => setCreating(false)} onCreated={(created) => { setRequests((current) => [created, ...(current ?? [])]); setImportRequestId(created.id); setCreating(false); }}/>
      : <>
        {!requests ? <p className="cf-muted" role="status">Loading your import requests…</p>
          : requests.length === 0 ? <div className="cf-pending" role="status"><Glyph name="alert"/><div><strong>No open import requests</strong><p>Create an import request first; the agent is authorized for that request only.</p></div></div>
          : <label>Import request
            <select value={importRequestId} onChange={(event) => { setImportRequestId(event.target.value); setAuthorized(false); }}>
              {requests.map((item) => <option key={item.id} value={item.id}>{item.reference} · {item.title}{item.assignment ? ` (agent: ${item.assignment.agent_company})` : ""}</option>)}
            </select>
          </label>}
        <button type="button" className="text-button" onClick={() => setCreating(true)} disabled={!requirements}>+ New import request</button>
        {existing ? <div className="cf-pending" role="status"><Glyph name="alert"/><div><strong>{existing.agent_company} is already assigned to {request?.reference}</strong><p>{existing.status === "ACCEPTED" ? `The agent accepted on ${formatDate(existing.accepted_at)}` : "Waiting for the agent to accept"}. The assignment is kept as it is.</p></div></div>
          : request && <label className="cf-confirm"><input type="checkbox" checked={authorized} onChange={(event) => setAuthorized(event.target.checked)}/>I authorize {agent.company} to access the documents for {request.reference} and to act as my C&amp;F agent for its customs clearance.</label>}
        {error && <p className="auth-error" role="alert">{error}</p>}
        <div className="modal-actions">
          <button type="button" className="secondary" onClick={onClose}>Cancel</button>
          {existing ? <button type="button" className="primary" onClick={() => onOpenAssignment(existing.id)}>View existing assignment</button>
            : <button type="submit" className="primary" disabled={saving || !request}>{saving ? "Assigning…" : "Assign and authorize"}</button>}
        </div>
      </>}
    </form>
  </div>;
}

const COMPLAINT_CATEGORIES: { value: ComplaintCategory; label: string }[] = [
  { value: "SERVICE_ISSUE", label: "Service issue" },
  { value: "DOCUMENT_ISSUE", label: "Document issue" },
  { value: "PAYMENT_ISSUE", label: "Payment issue" },
  { value: "FRAUD_SUSPICION", label: "Suspected fraud" },
  { value: "OTHER", label: "Other" },
];

function ReviewForm({ assignment, onSaved }: { assignment: AssignmentDetail; onSaved: () => void }) {
  const [rating, setRating] = useState(5);
  const [comment, setComment] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  if (assignment.review) return <div className="cf-subpanel"><h3>Your review</h3><p>{"★".repeat(assignment.review.rating)}{"☆".repeat(5 - assignment.review.rating)} · {formatDate(assignment.review.created_at)}</p>{assignment.review.comment && <p>{assignment.review.comment}</p>}{assignment.review.hidden && <p className="cf-muted">This review is hidden by Tradexa moderation.</p>}</div>;
  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setSaving(true);
    setError("");
    try { await tradeApi.review(assignment.id, rating, comment.trim()); onSaved(); } catch (saveError) { setError(errorText(saveError)); } finally { setSaving(false); }
  };
  return <form className="cf-subpanel" onSubmit={submit}><h3>Rate {assignment.agent_company}</h3>
    <div className="trade-rating" role="radiogroup" aria-label="Rating">{[1, 2, 3, 4, 5].map((value) => <button type="button" key={value} role="radio" aria-checked={rating === value} className={value <= rating ? "on" : ""} onClick={() => setRating(value)}>★</button>)}</div>
    <label>Comment (optional)<textarea rows={3} value={comment} onChange={(event) => setComment(event.target.value)} maxLength={2000}/></label>
    {error && <p className="auth-error" role="alert">{error}</p>}
    <button className="primary" disabled={saving}>{saving ? "Saving…" : "Submit review"}</button>
  </form>;
}

function ComplaintForm({ assignment, onClose }: { assignment: AssignmentDetail; onClose: () => void }) {
  const [category, setCategory] = useState<ComplaintCategory>("SERVICE_ISSUE");
  const [description, setDescription] = useState("");
  const [dispute, setDispute] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [sent, setSent] = useState(false);
  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setSaving(true);
    setError("");
    try {
      await tradeApi.fileComplaint({ category, description: description.trim(), assignment_id: assignment.id, import_request_id: assignment.import_request_id, is_dispute: dispute });
      setSent(true);
    } catch (saveError) {
      setError(errorText(saveError));
    } finally {
      setSaving(false);
    }
  };
  if (sent) return <div className="cf-subpanel"><p className="profile-saved" role="status">Complaint sent to the Tradexa team. You'll get a notification when it's reviewed.</p><button className="secondary" onClick={onClose}>Close</button></div>;
  return <form className="cf-subpanel" onSubmit={submit}><h3>Report a problem</h3>
    <label>Category<select value={category} onChange={(event) => setCategory(event.target.value as ComplaintCategory)}>{COMPLAINT_CATEGORIES.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}</select></label>
    <label>What happened?<textarea rows={4} value={description} onChange={(event) => setDescription(event.target.value)} minLength={10} maxLength={4000} required/></label>
    <label className="cf-confirm"><input type="checkbox" checked={dispute} onChange={(event) => setDispute(event.target.checked)}/>This is a dispute with the agent</label>
    {error && <p className="auth-error" role="alert">{error}</p>}
    <div className="modal-actions"><button type="button" className="secondary" onClick={onClose}>Cancel</button><button className="primary" disabled={saving || description.trim().length < 10}>{saving ? "Sending…" : "Send to Tradexa"}</button></div>
  </form>;
}

function AssignmentCard({ summary, onChange }: { summary: Assignment; onChange: () => void }) {
  const [detail, setDetail] = useState<AssignmentDetail>();
  const [preview, setPreview] = useState<{ file: Blob; name: string }>();
  const [complaint, setComplaint] = useState(false);
  const [activity, setActivity] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const load = useCallback(async () => {
    try { setDetail(await tradeApi.assignment(summary.id)); } catch (loadError) { setError(errorText(loadError)); }
  }, [summary.id]);
  useEffect(() => { void load(); }, [load, summary.updated_at]);

  const cancel = async () => {
    const reason = window.prompt(`Cancel the assignment of ${summary.agent_company}? Tell them why.`, "");
    if (reason === null) return;
    if (reason.trim().length < 3) { setError("Give a short reason for cancelling."); return; }
    setBusy(true);
    try { await tradeApi.cancelAssignment(summary.id, reason.trim()); onChange(); } catch (cancelError) { setError(errorText(cancelError)); } finally { setBusy(false); }
  };

  const item = detail ?? summary;
  const finalized = item.bill_of_entry === "finalized";
  const tone = item.status === "COMPLETED" || item.status === "ACCEPTED" ? "green" : item.status === "AWAITING_ACCEPTANCE" ? "amber" : "slate";
  return <section className="panel cf-importer-case" id={`assignment-${summary.id}`}>
    <div className="cf-step-head"><div><span className="kicker">IMPORT REQUEST {item.import_request_reference}</span><h2>{item.agent_company}</h2><p>{item.import_request_title} · authorized {formatDate(item.authorized_at)}{item.accepted_at ? ` · accepted ${formatDate(item.accepted_at)}` : ""}</p></div>
      <Pill tone={tone}>{ASSIGNMENT_LABELS[item.status]}</Pill></div>
    {item.status === "DECLINED" && <div className="verification-alert">The agent declined{item.decline_reason ? `: ${item.decline_reason}` : "."} You can authorize another agent for this request.</div>}
    {item.status === "CANCELLED" && <div className="verification-alert">Cancelled{item.cancel_reason ? `: ${item.cancel_reason}` : "."}</div>}
    {error && <div className="verification-alert" role="alert">{error}</div>}
    <div className="cf-importer-summary">
      <div><span>Your documents</span><strong>{item.status === "ACCEPTED" || item.status === "COMPLETED" ? "Shared with agent" : item.status === "AWAITING_ACCEPTANCE" ? "Shared once accepted" : "Not shared"}</strong></div>
      <div><span>Bill of Entry</span><strong>{finalized ? "Finalized by agent" : item.bill_of_entry === "draft" ? "In preparation" : "Not started"}</strong></div>
      <div><span>Customs clearance</span><strong>{item.latest_stage ?? "Not started"}</strong></div>
    </div>
    {detail && (detail.status === "ACCEPTED" || detail.status === "COMPLETED") && <ClearanceTimeline detail={detail} onPreview={setPreview}/>}
    {detail?.status === "COMPLETED" && <ReviewForm assignment={detail} onSaved={() => { void load(); onChange(); }}/>}
    {detail && complaint && <ComplaintForm assignment={detail} onClose={() => setComplaint(false)}/>}
    {activity && <AssignmentEvents assignmentId={summary.id}/>}
    <div className="verification-row-actions">
      <button className="text-button" onClick={() => setActivity(!activity)}>{activity ? "Hide activity" : "Activity"}</button>
      {!complaint && item.status !== "DECLINED" && <button className="text-button" onClick={() => setComplaint(true)}>Report a problem</button>}
      {(item.status === "AWAITING_ACCEPTANCE" || item.status === "ACCEPTED") && <button className="text-button" disabled={busy} onClick={() => void cancel()}>Cancel assignment</button>}
    </div>
    <p className="cf-muted">Customs submission and release are handled by your C&amp;F agent through the official Customs system. Tradexa shows the updates and documents they record.</p>
    {preview && <FilePreview file={preview.file} name={preview.name} onClose={() => setPreview(undefined)}/>}
  </section>;
}

/** The importer's view of each C&F assignment and its clearance progress. */
export function ImporterClearanceProgress({ onFindAgent, focusAssignmentId }: { onFindAgent: () => void; focusAssignmentId?: string }) {
  const [assignments, setAssignments] = useState<Assignment[]>();
  const [error, setError] = useState("");
  const [legacy, setLegacy] = useState(false);

  const reload = useCallback(async () => {
    try { setAssignments(await tradeApi.assignments()); setError(""); } catch (loadError) { setError(errorText(loadError, "Clearance progress could not be loaded.")); }
  }, []);
  useEffect(() => { void reload(); return startPolling(() => void reload()); }, [reload]);
  useEffect(() => { void hasLegacyBrowserData().then(setLegacy); }, []);
  useEffect(() => {
    if (focusAssignmentId && assignments) document.getElementById(`assignment-${focusAssignmentId}`)?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, [focusAssignmentId, assignments]);

  const notice = legacy && <LegacyDataNotice onDismiss={() => { dismissLegacyNotice(); setLegacy(false); }}/>;
  if (error) return <div className="verification-alert" role="alert">{error}</div>;
  if (!assignments) return <p className="verification-empty" role="status">Loading clearance progress…</p>;
  if (assignments.length === 0) {
    return <>{notice}<section className="verification-next-step cf-importer-empty"><div><span className="eyebrow">ASSIGNED C&amp;F AGENT</span>
      <h2>No C&amp;F agent is linked to an import request yet</h2><p>Assign and authorize an agent from Find C&amp;F Agents. Progress from your agent will appear here.</p>
    </div><button className="primary" onClick={onFindAgent}>Find C&amp;F Agent</button></section></>;
  }
  return <>{notice}{assignments.map((item) => <AssignmentCard key={item.id} summary={item} onChange={() => void reload()}/>)}</>;
}
