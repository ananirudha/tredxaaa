import { useCallback, useEffect, useState } from "react";
import { Icon } from "../components/Icon";
import { Badge } from "../components/ui";
import { apiLink, errorMessage } from "../lib/api";
import { REVIEW_STATUS, reviewerApi, type ReviewDecision, type ReviewerTask, type ReviewerTaskSummary, type ReviewOutcome } from "../lib/reviews";
import { formatDate } from "../lib/shipments";

/** The C&F reviewer's workspace: paid review requests sent to their company, and nothing else. */
export function ReviewQueue() {
  const [queue, setQueue] = useState<ReviewerTaskSummary[] | null>(null);
  const [openId, setOpenId] = useState<string | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => {
    reviewerApi.queue().then(setQueue).catch((e) => { setError(errorMessage(e, "Your review requests could not be loaded.")); setQueue([]); });
  }, []);
  useEffect(() => { load(); }, [load]);

  if (openId) return <ReviewTaskView id={openId} onBack={() => { setOpenId(null); load(); }}/>;
  const waiting = queue?.filter((q) => q.status !== "COMPLETED") ?? [];
  const done = queue?.filter((q) => q.status === "COMPLETED") ?? [];
  return <section className="panel review-queue">
    <div className="panel-title"><div><h2>Document review requests</h2><p>Paid requests from importers. You can open each one's documents only while it is open.</p></div></div>
    {error && <p className="auth-error" role="alert">{error}</p>}
    {queue === null && <p className="panel-empty">Loading…</p>}
    {queue && !waiting.length && <p className="panel-empty">No review requests are waiting.</p>}
    {waiting.map((q) => <QueueRow key={q.id} item={q} onOpen={() => setOpenId(q.id)}/>)}
    {done.length > 0 && <><h3 className="queue-subhead">Completed in the last 30 days</h3>{done.map((q) => <QueueRow key={q.id} item={q} onOpen={() => setOpenId(q.id)}/>)}</>}
  </section>;
}

function QueueRow({ item, onOpen }: { item: ReviewerTaskSummary; onOpen: () => void }) {
  const [label, tone] = REVIEW_STATUS[item.status];
  return <button className="activity queue-row" onClick={onOpen}>
    <span className="activity-icon purple"><Icon name="file"/></span>
    <div><strong>{item.reference} · {item.importer_company_name ?? "Importer"}</strong><p>{item.shipment_reference} · {item.shipment_title} · {item.document_count} document{item.document_count === 1 ? "" : "s"}{item.open_findings ? ` · ${item.open_findings} open check${item.open_findings === 1 ? "" : "s"}` : ""}{item.access_expires_at ? ` · open until ${formatDate(item.access_expires_at)}` : ""}</p></div>
    <Badge tone={tone}>{item.assigned_to_me && item.status === "IN_REVIEW" ? "Yours, in review" : label}</Badge>
    <Icon name="arrow" size={14}/>
  </button>;
}

type Verdict = { decision: ReviewDecision | ""; comment: string };

function ReviewTaskView({ id, onBack }: { id: string; onBack: () => void }) {
  const [task, setTask] = useState<ReviewerTask | null>(null);
  const [docVerdicts, setDocVerdicts] = useState<Record<string, Verdict>>({});
  const [findingVerdicts, setFindingVerdicts] = useState<Record<string, Verdict>>({});
  const [outcome, setOutcome] = useState<ReviewOutcome | "">("");
  const [summary, setSummary] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    reviewerApi.task(id).then(setTask).catch((e) => setError(errorMessage(e, "This review could not be opened.")));
  }, [id]);

  const run = async (action: () => Promise<void>, fallback: string) => {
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

  if (!task) return <section className="panel"><button className="text-button" onClick={onBack}>← Back to requests</button>{error ? <p className="auth-error" role="alert">{error}</p> : <p className="panel-empty">Loading…</p>}</section>;

  const open = task.status === "SUBMITTED" || task.status === "IN_REVIEW";
  const mine = !task.assigned_to_someone_else;
  const problems = task.findings.filter((f) => f.severity !== "PASS");
  const anyProblem = [...Object.values(docVerdicts), ...Object.values(findingVerdicts)].some((v) => v.decision === "PROBLEM");
  const missingComment = Object.values(findingVerdicts).some((v) => v.decision === "ACCEPTABLE" && !v.comment.trim());

  const download = (versionId: string) => run(async () => {
    const link = await reviewerApi.download(task.id, versionId);
    window.open(apiLink(link.url), "_blank", "noopener");
  }, "The document could not be opened.");

  const submit = () => run(async () => {
    const items = [
      ...Object.entries(docVerdicts).filter(([, v]) => v.decision).map(([documentId, v]) => ({ kind: "DOCUMENT" as const, document_id: documentId, decision: v.decision as ReviewDecision, comment: v.comment.trim() || undefined })),
      ...Object.entries(findingVerdicts).filter(([, v]) => v.decision).map(([findingId, v]) => ({ kind: "FINDING" as const, finding_id: findingId, decision: v.decision as ReviewDecision, comment: v.comment.trim() || undefined })),
    ];
    setTask(await reviewerApi.complete(task.id, { outcome: outcome as ReviewOutcome, summary: summary.trim(), items }));
  }, "The review could not be completed.");

  const [label, tone] = REVIEW_STATUS[task.status];
  return <section className="panel review-task">
    <button className="text-button" onClick={onBack}>← Back to requests</button>
    <div className="card-heading"><div><span className="kicker">{task.reference} · {task.importer_company_name ?? "Importer"}</span><h2>{task.shipment_reference} · {task.shipment_title}</h2>
      <p>{[task.hs_code && `HS ${task.hs_code}`, task.port_of_loading && `From ${task.port_of_loading}`, task.port_of_discharge && `To ${task.port_of_discharge}`, task.incoterms].filter(Boolean).join(" · ") || "No shipment details entered"}</p></div><Badge tone={tone}>{label}</Badge></div>
    {task.importer_note && <div className="ai-note"><Icon name="chat" size={15}/><p><strong>Importer's note:</strong> {task.importer_note}</p></div>}
    {open && task.access_expires_at && <p className="modal-note">You can open these documents until {formatDate(task.access_expires_at)}. Access ends when you complete the review.</p>}
    {task.assigned_to_someone_else && <p className="auth-error">Another reviewer at your company is working on this review.</p>}
    {open && mine && task.status === "SUBMITTED" && <button className="primary" disabled={busy} onClick={() => { void run(async () => setTask(await reviewerApi.start(task.id)), "The review could not be started."); }}>Start review</button>}

    {task.status === "COMPLETED" && <div className={`review-banner ${task.outcome === "ISSUES_FOUND" ? "issues" : "clear"}`}><span className="review-icon"><Icon name={task.outcome === "ISSUES_FOUND" ? "alert" : "check"} size={16}/></span><div><strong>{task.outcome === "ISSUES_FOUND" ? "Issues found" : "No issues found"}{task.completed_at ? ` · ${formatDate(task.completed_at)}` : ""}</strong><p>{task.summary}</p>
      {task.items.length > 0 && <ul className="review-items">{task.items.map((item, i) => <li key={i} className={item.decision === "PROBLEM" ? "bad" : "ok"}><Icon name={item.decision === "PROBLEM" ? "alert" : "check"} size={12}/><span><b>{item.label}</b>: {item.decision.toLowerCase()}{item.comment ? `. ${item.comment}` : ""}</span></li>)}</ul>}
      <p>The documents are no longer shared with you.</p></div></div>}

    {task.documents.length > 0 && <><h3 className="queue-subhead">Documents</h3>
      {task.documents.map((d) => <div className="review-doc" key={d.document_version_id}>
        <div className="review-doc-head"><div><strong>{d.document_type_name}</strong><p>{d.filename} · v{d.version_number}{d.is_current ? "" : " · the importer has uploaded a newer version since"}</p></div><button className="secondary" disabled={busy} onClick={() => { void download(d.document_version_id); }}><Icon name="download" size={14}/>Open</button></div>
        {d.fields.length > 0 ? <dl className="review-fields">{d.fields.map((f) => <div key={f.key}><dt>{f.label}</dt><dd>{f.value}{f.page ? <small> · p.{f.page}</small> : null}</dd></div>)}</dl> : <p className="modal-note">No details were read from this document by AI.</p>}
        {open && mine && <VerdictPicker options={[["OK", "Looks right"], ["PROBLEM", "Problem"]]} value={docVerdicts[d.document_id]} onChange={(v) => setDocVerdicts({ ...docVerdicts, [d.document_id]: v })}/>}
      </div>)}</>}

    {open && mine && problems.length > 0 && <><h3 className="queue-subhead">Check results to decide</h3>
      {problems.map((f) => {
        const [a, b] = f.evidence;
        return <div className={`check-card ${f.severity === "MISMATCH" ? "bad" : "warn"}`} key={f.id}>
          <strong>{f.title}</strong><p>{f.message}</p>
          {a && b && <div className="compare"><div><span>{a.label}</span><strong>{a.value}</strong><small>{a.page ? `Page ${a.page}` : ""}</small></div><span className="not-equal">{f.severity === "MISMATCH" ? "≠" : "?"}</span><div><span>{b.label}</span><strong>{b.value}</strong><small>{b.page ? `Page ${b.page}` : ""}</small></div></div>}
          <VerdictPicker options={[["ACCEPTABLE", "Acceptable difference"], ["PROBLEM", "Real problem"]]} value={findingVerdicts[f.id]} commentRequired={findingVerdicts[f.id]?.decision === "ACCEPTABLE"} onChange={(v) => setFindingVerdicts({ ...findingVerdicts, [f.id]: v })}/>
        </div>;
      })}</>}

    {open && mine && task.documents.length > 0 && <form className="review-finish" onSubmit={(e) => { e.preventDefault(); void submit(); }}>
      <h3 className="queue-subhead">Your conclusion</h3>
      <div className="condition-box"><div><button type="button" className={outcome === "NO_ISSUES" ? "active" : ""} disabled={anyProblem} onClick={() => setOutcome("NO_ISSUES")}>No issues</button><button type="button" className={outcome === "ISSUES_FOUND" ? "active" : ""} onClick={() => setOutcome("ISSUES_FOUND")}>Issues found</button></div>{anyProblem && <small>You marked a problem, so the outcome is "Issues found".</small>}</div>
      <label>Summary for the importer<textarea value={summary} onChange={(e) => setSummary(e.target.value)} rows={4} maxLength={5000} required placeholder="What you checked and what the importer should do next"/></label>
      <p className="modal-note">Accepting a difference clears that check for the importer. This does not complete customs clearance.</p>
      <button className="primary" disabled={busy || !summary.trim() || !outcome || (anyProblem && outcome === "NO_ISSUES") || missingComment}>Complete review</button>
    </form>}
    {error && <p className="auth-error" role="alert">{error}</p>}
  </section>;
}

function VerdictPicker({ options, value, onChange, commentRequired }: { options: [ReviewDecision, string][]; value?: Verdict; onChange: (v: Verdict) => void; commentRequired?: boolean }) {
  const current = value ?? { decision: "", comment: "" };
  return <div className="verdict">
    <div className="condition-box"><div>{options.map(([decision, label]) => <button type="button" key={decision} className={current.decision === decision ? "active" : ""} onClick={() => onChange({ ...current, decision: current.decision === decision ? "" : decision })}>{label}</button>)}</div></div>
    {current.decision && <input value={current.comment} onChange={(e) => onChange({ ...current, comment: e.target.value })} maxLength={2000} placeholder={commentRequired ? "Why is this acceptable? (required)" : "Comment for the importer (optional)"} required={commentRequired}/>}
  </div>;
}
