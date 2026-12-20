// C&F agent workspace pages: Overview, Clearance Management (case list → existing CfWorkspace),
// Document Review and Client Management. Every number comes from /api/cnf; empty states say so.

import { useCallback, useEffect, useState } from "react";
import { Badge, Icon, PageTitle } from "../ui";
import { FilePreview, Glyph, Pill, verificationTone } from "../clearanceUi";
import { CfWorkspace } from "../CfWorkspace";
import { ShareDocuments } from "../exporter/ShareDocuments";
import { sharingApi } from "../exporter/exporterApi";
import { timeAgo } from "../importerData";
import { notificationsApi, VERIFICATION_LABELS, downloadBlob, errorText, formatDate, formatSize, startPolling, tradeApi, waitForJob, type Notification } from "../tradeApi";
import {
  CASE_STATUS_OPTIONS, CASE_TONES, REVIEW_LABELS, REVIEW_TONES, cnfApi,
  type CaseOut, type CasePage, type Client, type ClientDetail, type CnfOverview, type ReviewDocument, type ReviewStatus, type ReviewVersion, type ReviewWorkspace,
} from "./cnfApi";

type Focus = { id?: string; requestId?: string; action?: string };
type Go = (page: string, focus?: Focus) => void;

function CaseBadge({ item }: { item: CaseOut }) {
  return <Badge tone={CASE_TONES[item.case_status] ?? "blue"}>{item.case_status_label}</Badge>;
}

// ---- Overview -----------------------------------------------------------------------------------

export function CnfOverviewPage({ go, verificationPending }: { go: Go; verificationPending?: boolean }) {
  const [data, setData] = useState<CnfOverview>();
  const [notices, setNotices] = useState<Notification[]>();
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try {
      const [overview, recent] = await Promise.all([cnfApi.overview(), notificationsApi.list({ page: 1, size: 5 })]);
      setData(overview); setNotices(recent.items); setError("");
    } catch (loadError) {
      setError(errorText(loadError, "Your overview could not be loaded."));
      setNotices((current) => current ?? []);
    }
  }, []);
  useEffect(() => { void load(); return startPolling(() => void load(), 60_000); }, [load]);
  const s = data?.stats;
  // Each stat opens Clearance Management (or Clients) filtered to exactly the cases it counts.
  const cards: [string, number | undefined, string, string, () => void][] = [
    ["Active clearance cases", s?.active_cases, `${s?.awaiting_acceptance ?? 0} awaiting your acceptance`, "box", () => go("Clearance", { action: "status:ACTIVE" })],
    ["Documents to review", s?.pending_document_reviews, "New or updated versions without a review", "file", () => go("Clearance", { action: "status:PENDING_REVIEW" })],
    ["BoE drafts to review", s?.drafts_awaiting_review, "AI or importer drafts not yet finalized", "file", () => go("Clearance", { action: "status:DRAFT_REVIEW" })],
    ["At Customs", s?.awaiting_customs_clearance, "Submitted, awaiting release", "shield", () => go("Clearance", { action: "status:IN_CUSTOMS" })],
    ["Cleared / released", s?.cleared_released, "Cargo released or case completed", "check", () => go("Clearance", { action: "status:RELEASED" })],
    ["Clients", s?.clients, "Importers who assigned you", "users", () => go("Marketplace")],
  ];
  const tasks = data?.tasks ?? [];
  return <>
    <PageTitle title="Greetings!" sub="Here’s a summary of your C&F agent workspace today." action={<button className="primary" onClick={() => go("Clearance")}><Icon name="shield" size={17}/>Clearance cases</button>}/>
    {verificationPending && <section className="dashboard-verification-notice" role="status"><div><strong>Your business application is under verification</strong><p>Registration and payment are complete. Our team is reviewing your application and may take up to 24 hours.</p></div><span>24-hour review</span></section>}
    {error && <div className="verification-alert" role="alert">{error}</div>}
    <section className="stats-grid">
      {cards.map(([label, value, note, icon, open], i) => <article className="stat-card" key={label} role="button" tabIndex={0} style={{ cursor: "pointer" }} onClick={open} onKeyDown={(event) => { if (event.key === "Enter") open(); }}>
        <div className={`stat-icon c${i % 4}`}><Icon name={icon}/></div><div><span>{label}</span><strong>{data ? value ?? 0 : "…"}</strong><small>{data ? note : "Loading"}</small></div></article>)}
    </section>
    <div className="content-grid">
      <section className="panel">
        <div className="panel-title"><div><h2>Recent clearance activity</h2><p>Latest updates across your cases</p></div><button className="text-button" onClick={() => go("Clearance")}>View all <Icon name="arrow" size={14}/></button></div>
        <div className="activity-list">
          {!data ? <p className="verification-empty" role="status">Loading…</p> : data.recent_activity.length === 0 ? <p className="verification-empty">No clearance activity yet. Accepted assignments and their updates appear here.</p>
            : data.recent_activity.map((item, i) => <div className="activity" key={`${item.kind}-${item.at}-${i}`}><span className="activity-icon blue"><Icon name={item.kind.includes("document") ? "file" : item.kind.includes("stage") ? "shield" : "users"}/></span><div><strong>{item.title}</strong><p>{[item.reference, item.detail].filter(Boolean).join(" · ")}</p></div><time dateTime={item.at}>{timeAgo(item.at)}</time><button aria-label={`Open ${item.title}`} onClick={() => go(item.page, { id: item.focus_id ?? undefined })}><Icon name="arrow"/></button></div>)}
        </div>
      </section>
      <aside className="panel attention">
        <div className="panel-title"><div><h2>Needs your attention</h2><p>{!data ? "Loading…" : tasks.length ? `${tasks.length} item${tasks.length === 1 ? " requires" : "s require"} action` : "Nothing needs action right now"}</p></div></div>
        {tasks.map((item, i) => <div className={`attention-item ${i === tasks.length - 1 ? "last" : ""}`} key={`${item.title}-${i}`}><span className={`priority ${item.priority}`}>{item.priority === "high" ? "HIGH" : item.priority === "medium" ? "DUE SOON" : "UPDATE"}</span><strong>{item.title}</strong><p>{item.detail}</p><button onClick={() => go(item.page, { id: item.focus_id ?? undefined })}>Open</button></div>)}
      </aside>
    </div>
    <section className="panel">
      <div className="panel-title"><div><h2>Recent notifications</h2><p>Assignments, documents, drafts and clearance updates</p></div><button className="text-button" onClick={() => go("Notifications")}>View all <Icon name="arrow" size={14}/></button></div>
      <div className="activity-list">
        {!notices ? <p className="verification-empty" role="status">Loading…</p> : notices.length === 0 ? <p className="verification-empty">No notifications yet.</p>
          : notices.map((item) => <div className="activity" key={item.id}><span className="activity-icon blue"><Icon name="bell"/></span><div><strong>{item.title}</strong><p>{item.body}</p></div><time dateTime={item.created_at}>{timeAgo(item.created_at)}</time><button aria-label={`Open ${item.title}`} disabled={!item.link?.page} onClick={() => item.link?.page && go(item.link.page, { id: item.link.id, action: item.link.action })}><Icon name="arrow"/></button></div>)}
      </div>
    </section>
  </>;
}

// ---- Clearance Management -------------------------------------------------------------------------

export function CnfClearance({ focusId, focusAction, go }: { focusId?: string; focusAction?: string; go: Go }) {
  const [openId, setOpenId] = useState<string | undefined>(focusId);
  const [q, setQ] = useState("");
  const [status, setStatus] = useState(focusAction?.startsWith("status:") ? focusAction.slice(7) : "");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [page, setPage] = useState(1);
  const [data, setData] = useState<CasePage>();
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try {
      setData(await cnfApi.cases({ q: q.trim() || undefined, status: status || undefined, date_from: dateFrom || undefined, date_to: dateTo || undefined, page, size: 20 }));
      setError("");
    } catch (loadError) { setError(errorText(loadError, "Clearance cases could not be loaded.")); }
  }, [q, status, dateFrom, dateTo, page]);
  useEffect(() => { const timer = window.setTimeout(() => void load(), 250); return () => window.clearTimeout(timer); }, [load]);

  if (openId) return <>
    <div className="profile-settings-actions" style={{ justifyContent: "flex-start", marginBottom: 10 }}><button className="secondary" onClick={() => { setOpenId(undefined); void load(); }}>← All clearance cases</button></div>
    <CfWorkspace key={openId} initialAssignmentId={openId}/>
  </>;

  const pages = data ? Math.max(1, Math.ceil(data.total / data.size)) : 1;
  return <>
    <PageTitle eyebrow="C&F CLEARANCE MANAGEMENT" title="Clearance cases" sub="Every import request assigned to your agency, with its current clearance status. Open a case to work through documents, the Bill of Entry and customs updates."/>
    {error && <div className="verification-alert" role="alert">{error}</div>}
    <section className="panel orders-panel">
      <div className="table-tools">
        <div className="small-search"><Icon name="search"/><input value={q} onChange={(event) => { setQ(event.target.value); setPage(1); }} placeholder="Search order, goods, importer, HS code, B/L"/></div>
        <select aria-label="Status" value={status} onChange={(event) => { setStatus(event.target.value); setPage(1); }}>{CASE_STATUS_OPTIONS.map((option) => <option key={option.value} value={option.value}>{option.label}{data?.counts[option.value] !== undefined ? ` (${data.counts[option.value]})` : ""}</option>)}</select>
        <label className="cf-muted">From <input type="date" value={dateFrom} onChange={(event) => { setDateFrom(event.target.value); setPage(1); }}/></label>
        <label className="cf-muted">To <input type="date" value={dateTo} onChange={(event) => { setDateTo(event.target.value); setPage(1); }}/></label>
      </div>
      <div className="verification-table-wrap"><table className="verification-table">
        <thead><tr><th>Order</th><th>Importer</th><th>Goods / port</th><th>Documents</th><th>Shared with you</th><th>Bill of Entry</th><th>Status</th><th>Assigned</th><th/></tr></thead>
        <tbody>
          {!data ? <tr><td colSpan={9}><p className="verification-empty" role="status">Loading cases…</p></td></tr>
            : data.items.length === 0 ? <tr><td colSpan={9}><p className="verification-empty">{q || status || dateFrom || dateTo ? "No cases match these filters." : "No clearance cases yet. When an importer assigns your agency to an import request, it appears here."}</p></td></tr>
            : data.items.map((item) => <tr key={item.assignment_id}>
              <td><strong>{item.order.reference}</strong><p className="cf-muted">{item.exporter_company ? `Exporter: ${item.exporter_company}` : "No exporter confirmed"}</p></td>
              <td>{item.importer.company}</td>
              <td>{item.order.title}{item.order.hs_code ? ` · HS ${item.order.hs_code}` : ""}<p className="cf-muted">{item.order.port_of_entry}{item.shipment?.bill_of_lading_number ? ` · B/L ${item.shipment.bill_of_lading_number}` : ""}</p></td>
              <td>{item.document_count}{item.pending_reviews > 0 && <p className="cf-muted">{item.pending_reviews} to review</p>}{item.corrections_open > 0 && <p className="cf-muted">{item.corrections_open} correction{item.corrections_open === 1 ? "" : "s"} open</p>}</td>
              <td>{item.shared_with_me_count > 0 ? <button className="text-button" onClick={() => go("Documents", { id: item.assignment_id })}>{item.shared_with_me_count} document{item.shared_with_me_count === 1 ? "" : "s"}</button> : <span className="cf-muted">None</span>}</td>
              <td>{item.draft ? <>v{item.draft.version} · {item.draft.finalized ? "Finalized" : "Draft"}{item.draft.missing_count > 0 && <p className="cf-muted">{item.draft.missing_count} field{item.draft.missing_count === 1 ? "" : "s"} pending</p>}</> : <span className="cf-muted">Not started</span>}</td>
              <td><CaseBadge item={item}/></td>
              <td>{formatDate(item.authorized_at)}</td>
              <td><button className="text-button" onClick={() => setOpenId(item.assignment_id)}>Open</button></td>
            </tr>)}
        </tbody>
      </table></div>
      {data && data.total > data.size && <div className="table-tools" style={{ justifyContent: "flex-end" }}>
        <button disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</button><span className="cf-muted">Page {page} of {pages}</span><button disabled={page >= pages} onClick={() => setPage(page + 1)}>Next</button>
      </div>}
    </section>
  </>;
}

// ---- Document Review --------------------------------------------------------------------------------

export function CnfDocumentReview({ focusId, go }: { focusId?: string; go: Go }) {
  const [cases, setCases] = useState<CaseOut[]>();
  const [assignmentId, setAssignmentId] = useState<string>();
  const [workspace, setWorkspace] = useState<ReviewWorkspace>();
  const [selectedId, setSelectedId] = useState<string>();
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    cnfApi.cases({ status: "ACTIVE", size: 100 }).then(async (pageOne) => {
      let items = pageOne.items;
      // Notifications link by import request id; in-app links by assignment id. Resolve either.
      if (focusId && !items.some((item) => item.assignment_id === focusId || item.order.id === focusId)) {
        const all = await cnfApi.cases({ size: 100 });
        items = [...items, ...all.items.filter((item) => (item.assignment_id === focusId || item.order.id === focusId) && !items.some((known) => known.assignment_id === item.assignment_id))];
      }
      if (!active) return;
      setCases(items);
      const match = items.find((item) => item.assignment_id === focusId || item.order.id === focusId);
      setAssignmentId(match?.assignment_id ?? items.find((item) => item.assignment_status === "ACCEPTED")?.assignment_id ?? items[0]?.assignment_id);
    }).catch((loadError: unknown) => { if (active) { setError(errorText(loadError, "Your cases could not be loaded.")); setCases([]); } });
    return () => { active = false; };
  }, [focusId]);

  const load = useCallback(async () => {
    if (!assignmentId) return;
    try {
      const next = await cnfApi.documents(assignmentId);
      setWorkspace(next);
      setSelectedId((current) => current && next.documents.some((doc) => doc.document_id === current) ? current : next.documents.find((doc) => doc.needs_review)?.document_id ?? next.documents[0]?.document_id);
      setError("");
    } catch (loadError) { setError(errorText(loadError, "Documents could not be loaded.")); }
  }, [assignmentId]);
  useEffect(() => { setWorkspace(undefined); void load(); }, [load]);

  const selected = workspace?.documents.find((doc) => doc.document_id === selectedId);
  const current = workspace?.case;
  return <>
    <PageTitle eyebrow="C&F DOCUMENT REVIEW" title="Document review" sub="Review the importer's documents and the exporter documents shared with you. Mark each version reviewed, or ask for a correction or more information; the uploader is notified."
      action={current?.conversation_id ? <button className="secondary" onClick={() => go("Messages", { id: current.conversation_id ?? undefined })}><Icon name="chat" size={16}/>Message importer</button> : undefined}/>
    {error && <div className="verification-alert" role="alert">{error}</div>}
    {!cases ? <p className="verification-empty" role="status">Loading cases…</p>
      : cases.length === 0 ? <section className="panel cf-empty-main"><h2>No active cases</h2><p>Accept an assignment in Clearance Management to review its documents.</p></section>
      : <>
        <section className="panel"><label>Clearance case<select value={assignmentId} onChange={(event) => { setAssignmentId(event.target.value); setSelectedId(undefined); }}>
          {cases.map((item) => <option key={item.assignment_id} value={item.assignment_id}>{item.order.reference} · {item.importer.company} · {item.order.title} ({item.case_status_label})</option>)}
        </select></label>
          {current && <p className="cf-muted">{current.document_count} importer document{current.document_count === 1 ? "" : "s"} · {current.shared_with_me_count} shared by the exporter · {current.pending_reviews} awaiting review{workspace && !workspace.can_review ? " · Reviews are open only while the assignment is accepted." : ""}</p>}
        </section>
        <div className="cf-layout">
          <aside className="panel cf-assignments" aria-label="Documents">
            <div className="cf-panel-head"><h2>Documents</h2><p>{workspace ? `${workspace.documents.length} document${workspace.documents.length === 1 ? "" : "s"}` : "Loading…"}</p></div>
            {workspace && workspace.documents.length === 0 && <div className="cf-empty"><Glyph name="file" size={22}/><strong>No documents yet</strong><p>The importer hasn't uploaded documents and nothing has been shared with you for this order.</p></div>}
            {workspace?.documents.map((doc) => <button key={doc.document_id} className={`cf-assignment ${doc.document_id === selectedId ? "selected" : ""}`} onClick={() => setSelectedId(doc.document_id)}>
              <div><strong>{doc.document_type}</strong><span>{doc.origin === "IMPORTER" ? "Importer" : "Exporter (shared)"} · v{doc.current_version.version}</span><small>{doc.current_version.filename}</small></div>
              {doc.latest_review ? <Pill tone={REVIEW_TONES[doc.latest_review.status]}>{REVIEW_LABELS[doc.latest_review.status]}</Pill> : <Pill tone="amber">To review</Pill>}
            </button>)}
          </aside>
          <div className="cf-main">
            {selected && assignmentId ? <ReviewPanel key={`${selected.document_id}-${selected.current_version.id}`} assignmentId={assignmentId} doc={selected} others={workspace?.documents ?? []} canReview={Boolean(workspace?.can_review)} onSaved={load}/>
              : workspace && <section className="panel cf-empty-main"><h2>Select a document</h2><p>Choose a document to preview it, check the AI-extracted fields and record your review.</p></section>}
          </div>
        </div>
        {current && <ShareDocuments importRequestId={current.order.id}/>}
      </>}
  </>;
}

function ReviewPanel({ assignmentId, doc, others, canReview, onSaved }: { assignmentId: string; doc: ReviewDocument; others: ReviewDocument[]; canReview: boolean; onSaved: () => Promise<void> }) {
  const [status, setStatus] = useState<ReviewStatus>("REVIEWED");
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [preview, setPreview] = useState<{ file: Blob; name: string }>();
  const [checking, setChecking] = useState(false);
  const verification = doc.verification;
  const aiCheck = async () => {
    setChecking(true); setError(""); setNotice("");
    try {
      const job = await waitForJob((await cnfApi.aiCheck(doc.document_id)).id);
      if (job.status !== "SUCCEEDED") throw new Error(job.error_message || "AI Check didn't finish. Try again.");
      setNotice("AI Check finished. The result below is updated; the importer sees the same result.");
      await onSaved();
    } catch (checkError) { setError(errorText(checkError, "AI Check could not be started.")); }
    finally { setChecking(false); }
  };
  const fields = Object.entries(verification?.extracted_fields ?? {});

  const fetchFile = async (version: ReviewVersion): Promise<Blob | undefined> => {
    setError("");
    try {
      if (doc.origin === "IMPORTER") return await tradeApi.versionFile(doc.document_id, version.id);
      if (version.share_id) return await sharingApi.download(version.share_id);
      setError("This version is not shared with you.");
    } catch (loadError) { setError(errorText(loadError, "The file could not be opened.")); }
    return undefined;
  };
  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (status !== "REVIEWED" && comment.trim().length < 3) { setError("Explain what needs to change so the uploader can act on it."); return; }
    setBusy(true); setError(""); setNotice("");
    try {
      await cnfApi.review(assignmentId, { version_id: doc.current_version.id, status, comment: comment.trim() });
      setComment("");
      setNotice(status === "REVIEWED" ? "Marked as reviewed." : "Review saved. The uploader has been notified.");
      await onSaved();
    } catch (saveError) { setError(errorText(saveError, "The review could not be saved.")); }
    finally { setBusy(false); }
  };

  // Cross-document comparison: the same extracted field on the other documents of this order.
  const comparisons = fields.map(([key, field]) => ({
    key, label: field.label, value: field.value,
    others: others.filter((other) => other.document_id !== doc.document_id && other.verification?.extracted_fields[key])
      .map((other) => ({ document: other.document_type, value: other.verification!.extracted_fields[key].value })),
  })).filter((row) => row.others.length > 0);

  return <section className="panel cf-step">
    <div className="cf-step-head"><div><span className="kicker">{doc.origin === "IMPORTER" ? "IMPORTER DOCUMENT" : "SHARED BY THE EXPORTER"}</span><h2>{doc.document_type}</h2>
      <p>{doc.category_label} · uploaded by {doc.uploaded_by} · v{doc.current_version.version} · {doc.current_version.filename} · {formatSize(doc.current_version.size)} · {formatDate(doc.current_version.uploaded_at)}</p></div>
      <div className="verification-row-actions">
        <button className="secondary" onClick={() => void fetchFile(doc.current_version).then((file) => file && setPreview({ file, name: doc.current_version.filename }))}>Preview</button>
        <button className="secondary" onClick={() => void fetchFile(doc.current_version).then((file) => file && downloadBlob(file, doc.current_version.filename))}>Download</button>
        {doc.origin === "IMPORTER" && canReview && <button className="primary" disabled={checking || verification?.status === "PROCESSING"} onClick={() => void aiCheck()}>{checking ? "Checking…" : "AI Check"}</button>}
      </div></div>
    {error && <div className="verification-alert" role="alert">{error}</div>}
    {notice && <div className="verification-notice" role="status">{notice}</div>}

    <h3>AI verification</h3>
    {!verification ? <p className="cf-muted">No AI check has run on this version{doc.origin === "EXPORTER" ? " (AI results of shared exporter documents stay with the exporter)" : ""}.</p> : <>
      <p><Pill tone={verificationTone(verification.status)}>{VERIFICATION_LABELS[verification.status] ?? verification.status}</Pill>{verification.identified_document_type ? ` AI identified: ${verification.identified_document_type}` : ""}</p>
      {fields.length > 0 && <div className="verification-table-wrap"><table className="verification-table"><thead><tr><th>Extracted field</th><th>Value</th><th>Page</th></tr></thead>
        <tbody>{fields.map(([key, field]) => <tr key={key}><td>{field.label}</td><td>{field.value}</td><td>{field.page ?? "—"}</td></tr>)}</tbody></table></div>}
      {verification.issues.length > 0 && <><h3>Discrepancies</h3><ul className="cf-issues">{verification.issues.map((issue) => <li key={issue.id}><strong>{issue.field}</strong>{issue.resolved && " (resolved)"}: {issue.explanation}{issue.extracted_value || issue.expected_value ? <p className="cf-muted">Found “{issue.extracted_value ?? "—"}”, expected “{issue.expected_value ?? "—"}”{issue.source_document ? ` per ${issue.source_document}` : ""}</p> : null}</li>)}</ul></>}
      {verification.missing_documents.length > 0 && <p className="cf-muted">Missing documents flagged by AI: {verification.missing_documents.join(", ")}</p>}
    </>}
    {comparisons.length > 0 && <><h3>Cross-document comparison</h3><div className="verification-table-wrap"><table className="verification-table"><thead><tr><th>Field</th><th>{doc.document_type}</th><th>Other documents</th></tr></thead>
      <tbody>{comparisons.map((row) => <tr key={row.key}><td>{row.label}</td><td>{row.value}</td><td>{row.others.map((other) => <p key={other.document} className={other.value.trim().toLowerCase() === row.value.trim().toLowerCase() ? "cf-muted" : ""}>{other.document}: {other.value}{other.value.trim().toLowerCase() !== row.value.trim().toLowerCase() ? " ≠" : ""}</p>)}</td></tr>)}</tbody></table></div></>}

    <h3>Your review of v{doc.current_version.version}</h3>
    {canReview ? <form onSubmit={(event) => void submit(event)}>
      <div className="form-row">
        <label>Status<select value={status} onChange={(event) => setStatus(event.target.value as ReviewStatus)}>{(Object.keys(REVIEW_LABELS) as ReviewStatus[]).map((key) => <option key={key} value={key}>{REVIEW_LABELS[key]}</option>)}</select></label>
      </div>
      <label>Comment{status === "REVIEWED" ? " (optional)" : ""}<textarea value={comment} maxLength={2000} rows={3} onChange={(event) => setComment(event.target.value)} placeholder={status === "REVIEWED" ? "Optional note" : "What must be corrected or provided?"}/></label>
      <div className="modal-actions"><button className="primary" disabled={busy}>{busy ? "Saving…" : "Save review"}</button></div>
    </form> : <p className="cf-muted">Reviews can be recorded only while the assignment is accepted.</p>}

    <h3>Version and review history</h3>
    <div className="verification-table-wrap"><table className="verification-table"><thead><tr><th>Version</th><th>File</th><th>Uploaded</th><th>Reviews</th><th/></tr></thead>
      <tbody>{[...doc.versions].sort((a, b) => b.version - a.version).map((version) => <tr key={version.id}>
        <td>v{version.version}{version.id === doc.current_version.id ? " (current)" : ""}</td><td>{version.filename}<p className="cf-muted">{formatSize(version.size)}</p></td><td>{formatDate(version.uploaded_at)}</td>
        <td>{version.reviews.length === 0 ? <span className="cf-muted">Not reviewed</span> : version.reviews.map((review) => <p key={review.id}><Pill tone={REVIEW_TONES[review.status]}>{review.status_label}</Pill> {review.reviewer ?? "C&F agent"} · {formatDate(review.created_at)}{review.comment ? ` — ${review.comment}` : ""}</p>)}</td>
        <td><button className="text-button" onClick={() => void fetchFile(version).then((file) => file && downloadBlob(file, version.filename))}>Download</button></td>
      </tr>)}</tbody></table></div>
    {preview && <FilePreview file={preview.file} name={preview.name} onClose={() => setPreview(undefined)}/>}
  </section>;
}

// ---- Client Management -------------------------------------------------------------------------------

export function CnfClients({ focusId, go }: { focusId?: string; go: Go }) {
  const [q, setQ] = useState("");
  const [clients, setClients] = useState<Client[]>();
  const [selectedId, setSelectedId] = useState<string | undefined>(focusId);
  const [detail, setDetail] = useState<ClientDetail>();
  const [error, setError] = useState("");
  useEffect(() => {
    const timer = window.setTimeout(() => {
      cnfApi.clients(q.trim() || undefined).then((list) => { setClients(list); setError(""); })
        .catch((loadError: unknown) => { setError(errorText(loadError, "Clients could not be loaded.")); setClients([]); });
    }, 250);
    return () => window.clearTimeout(timer);
  }, [q]);
  useEffect(() => {
    if (!selectedId) { setDetail(undefined); return; }
    let active = true;
    setDetail(undefined);
    cnfApi.client(selectedId).then((next) => { if (active) setDetail(next); })
      .catch((loadError: unknown) => { if (active) setError(errorText(loadError, "The client could not be loaded.")); });
    return () => { active = false; };
  }, [selectedId]);

  return <>
    <PageTitle eyebrow="C&F CLIENT MANAGEMENT" title="Your clients" sub="Importers who have assigned your agency, with their contact details and clearance cases."/>
    {error && <div className="verification-alert" role="alert">{error}</div>}
    <div className="cf-layout">
      <aside className="panel cf-assignments" aria-label="Clients">
        <div className="cf-panel-head"><h2>Clients</h2><div className="small-search"><Icon name="search"/><input value={q} onChange={(event) => setQ(event.target.value)} placeholder="Search business name"/></div></div>
        {!clients ? <p className="verification-empty" role="status">Loading clients…</p>
          : clients.length === 0 ? <div className="cf-empty"><Glyph name="users" size={22}/><strong>{q ? "No client matches" : "No clients yet"}</strong><p>{q ? "Try another business name." : "Importers appear here once they assign your agency to an import request."}</p></div>
          : clients.map((client) => <button key={client.id} className={`cf-assignment ${client.id === selectedId ? "selected" : ""}`} onClick={() => setSelectedId(client.id)}>
            <div><strong>{client.company}</strong><span>{[client.city, client.country].filter(Boolean).join(", ") || "Location not provided"}</span><small>{client.active_cases} active · {client.completed_cases} completed{client.pending_requests ? ` · ${client.pending_requests} awaiting acceptance` : ""}</small></div>
            <Pill tone={client.verified ? "green" : "slate"}>{client.verification_label}</Pill>
          </button>)}
      </aside>
      <div className="cf-main">
        {!selectedId ? <section className="panel cf-empty-main"><h2>Select a client</h2><p>Choose an importer to see their contact details and clearance cases.</p></section>
          : !detail ? <p className="verification-empty" role="status">Loading…</p>
          : <section className="panel cf-step">
            <div className="cf-step-head"><div><span className="kicker">CLIENT</span><h2>{detail.company}</h2><p>{[detail.city, detail.country].filter(Boolean).join(", ") || "Location not provided"} · client since {formatDate(detail.first_assigned_at)}</p></div><Pill tone={detail.verified ? "green" : "slate"}>{detail.verification_label}</Pill></div>
            <div className="profile-settings-fields">
              <label>Contact person<input value={detail.contact.name} readOnly/></label>
              <label>Email<input value={detail.contact.email} readOnly/></label>
              <label>Phone<input value={detail.contact.phone ?? "Not provided"} readOnly/></label>
              <label>Assignments<input value={`${detail.total_assignments} total · ${detail.active_cases} active · ${detail.completed_cases} completed`} readOnly/></label>
            </div>
            <h3>Clearance cases</h3>
            <div className="verification-table-wrap"><table className="verification-table"><thead><tr><th>Order</th><th>Goods</th><th>Status</th><th>Assigned</th><th>Actions</th></tr></thead>
              <tbody>{detail.cases.map((item) => <tr key={item.assignment_id}>
                <td><strong>{item.order.reference}</strong></td><td>{item.order.title}<p className="cf-muted">{item.order.port_of_entry}</p></td><td><CaseBadge item={item}/></td><td>{formatDate(item.authorized_at)}</td>
                <td><div className="verification-row-actions">
                  <button className="text-button" onClick={() => go("Clearance", { id: item.assignment_id })}>Open case</button>
                  <button className="text-button" onClick={() => go("Documents", { id: item.assignment_id })}>Documents</button>
                  <button className="text-button" onClick={() => go("Shipments", { id: item.order.id })}>Shipment</button>
                  {item.conversation_id && <button className="text-button" onClick={() => go("Messages", { id: item.conversation_id ?? undefined })}>Message</button>}
                </div></td>
              </tr>)}</tbody></table></div>
          </section>}
      </div>
    </div>
  </>;
}
