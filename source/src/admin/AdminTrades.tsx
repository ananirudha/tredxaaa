import { useState } from "react";
import { FilePreview } from "../clearanceUi";
import { adminApi, type TradeQuery } from "./adminApi";
import { AdminHead, AdminOnly, Drawer, Pager, ReasonDialog, StatusPill, Tabs, errorOf, formatDateTime, humanize, useAdminLoad } from "./shared";

type Section = "trades" | "complaints" | "reviews";
const SECTIONS: { value: Section; label: string }[] = [{ value: "trades", label: "Import requests" }, { value: "complaints", label: "Complaints & disputes" }, { value: "reviews", label: "Agent reviews" }];
const FLAG_TEXT: Record<string, string> = {
  acceptance_overdue: "Agent hasn't accepted", stage_idle: "No recent clearance update", exporter_unconfirmed: "Exporter hasn't confirmed",
  ai_failures: "Repeated AI failures", open_complaint: "Open complaint",
};

/** Trade monitoring: import requests and their assignments, complaints and reviews. */
export function AdminTrades({ initialTradeId, initialSection = "trades" }: { initialTradeId?: string; initialSection?: Section }) {
  const [section, setSection] = useState<Section>(initialSection);
  return <>
    <AdminHead eyebrow="TRADE MONITORING" title="Trade monitoring" sub="Every import request, its C&F assignment and clearance progress. Opening a trade document requires a reason and is logged."/>
    <Tabs value={section} options={SECTIONS} onChange={setSection}/>
    {section === "trades" && <TradeList initialTradeId={initialTradeId}/>}
    {section === "complaints" && <ComplaintList/>}
    {section === "reviews" && <ReviewList/>}
  </>;
}

function TradeList({ initialTradeId }: { initialTradeId?: string }) {
  const [filters, setFilters] = useState<TradeQuery>({ page: 1, size: 20 });
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState<string | undefined>(initialTradeId);
  const { data, error, forbidden, loading, reload } = useAdminLoad(() => adminApi.trades(filters), [JSON.stringify(filters)]);
  if (forbidden) return <AdminOnly/>;
  const set = (change: Partial<TradeQuery>) => setFilters((current) => ({ ...current, page: 1, ...change }));
  return <>
    <div className="admin-filters">
      <form onSubmit={(event) => { event.preventDefault(); set({ q: search.trim() || undefined }); }}><input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Reference, goods, HS code or company"/><button className="secondary">Search</button></form>
      <select value={filters.status ?? ""} onChange={(event) => set({ status: event.target.value || undefined })} aria-label="Request status"><option value="">Any status</option>{["OPEN", "IN_CLEARANCE", "COMPLETED", "CANCELLED"].map((status) => <option key={status} value={status}>{humanize(status)}</option>)}</select>
      <select value={filters.assignment_status ?? ""} onChange={(event) => set({ assignment_status: event.target.value || undefined })} aria-label="Assignment status"><option value="">Any assignment</option><option value="NONE">No agent</option>{["AWAITING_ACCEPTANCE", "ACCEPTED", "DECLINED", "COMPLETED", "CANCELLED"].map((status) => <option key={status} value={status}>{humanize(status)}</option>)}</select>
      <label>From<input type="date" value={filters.from ?? ""} onChange={(event) => set({ from: event.target.value || undefined })}/></label>
      <label>To<input type="date" value={filters.to ?? ""} onChange={(event) => set({ to: event.target.value || undefined })}/></label>
      <label className="cf-confirm"><input type="checkbox" checked={!!filters.flagged} onChange={(event) => set({ flagged: event.target.checked || undefined })}/>Needs attention</label>
      <label className="cf-confirm"><input type="checkbox" checked={!!filters.has_open_complaint} onChange={(event) => set({ has_open_complaint: event.target.checked || undefined })}/>Open complaint</label>
    </div>
    {error && <div className="verification-alert" role="alert">{error}</div>}
    <section className="panel">
      {loading && !data ? <p className="verification-empty" role="status">Loading trades…</p> : data && data.items.length === 0 ? <p className="verification-empty">No import requests match.</p> : data && <>
        <div className="verification-table-wrap"><table className="verification-table admin-table">
          <thead><tr><th>Request</th><th>Importer</th><th>Exporter</th><th>C&amp;F agent</th><th>Documents</th><th>Bill of Entry</th><th>Stage</th><th>Flags</th></tr></thead>
          <tbody>{data.items.map((row) => <tr key={row.id} className="admin-clickable" onClick={() => setSelected(row.id)}>
            <td><strong>{row.reference}</strong><p className="cf-muted">{row.title} · {row.port}</p><StatusPill status={row.status}/></td>
            <td>{row.importer_company}</td>
            <td>{row.exporter ?? "—"}{row.exporter_status !== "NONE" && <p className="cf-muted">{humanize(row.exporter_status)}</p>}</td>
            <td>{row.agent_company ?? "—"}{row.assignment_status && <p><StatusPill status={row.assignment_status}/></p>}</td>
            <td>{row.documents_verified} verified · {row.documents_with_issues} issues · {row.documents_missing} missing</td>
            <td>{humanize(row.bill_of_entry)}</td>
            <td>{row.latest_stage ?? "—"}</td>
            <td>{row.flags.length === 0 ? "—" : row.flags.map((flag) => <span key={flag} className="admin-flag">{FLAG_TEXT[flag] ?? flag}</span>)}</td>
          </tr>)}</tbody>
        </table></div>
        <Pager page={data.page} size={data.size} total={data.total} onPage={(page) => setFilters((current) => ({ ...current, page }))}/>
      </>}
    </section>
    {selected && <TradeDrawer id={selected} onClose={() => setSelected(undefined)} onChanged={() => void reload()}/>}
  </>;
}

function TradeDrawer({ id, onClose, onChanged }: { id: string; onClose: () => void; onChanged: () => void }) {
  const { data, error, reload } = useAdminLoad(() => adminApi.trade(id), [id]);
  const [note, setNote] = useState("");
  const [actionError, setActionError] = useState("");
  const [cancelling, setCancelling] = useState<string>();
  const [opening, setOpening] = useState<{ documentId: string; versionId: string; name: string }>();
  const [preview, setPreview] = useState<{ file: Blob; name: string }>();
  const addNote = async (event: React.FormEvent) => {
    event.preventDefault();
    setActionError("");
    try { await adminApi.tradeNote(id, note.trim()); setNote(""); await reload(); } catch (noteError) { setActionError(errorOf(noteError)); }
  };
  return <Drawer title={data ? `${data.summary.reference} · ${data.summary.title}` : "Import request"} kicker="IMPORT REQUEST" onClose={onClose}>
    {(error || actionError) && <div className="verification-alert" role="alert">{error || actionError}</div>}
    {!data ? <p className="cf-muted">Loading…</p> : <>
      <dl className="admin-kv">
        <div><dt>Status</dt><dd><StatusPill status={data.summary.status}/></dd></div>
        <div><dt>Importer</dt><dd>{data.summary.importer_company}</dd></div>
        <div><dt>Exporter</dt><dd>{data.summary.exporter ?? "—"} ({humanize(data.summary.exporter_status)})</dd></div>
        <div><dt>Port / HS code</dt><dd>{data.summary.port} · {data.summary.hs_code ?? "—"}</dd></div>
        <div><dt>Created</dt><dd>{formatDateTime(data.summary.created_at)}</dd></div>
      </dl>
      {Object.keys(data.flag_labels).length > 0 && <div className="cf-pending"><div><strong>Needs attention</strong><p>{Object.values(data.flag_labels).join(" · ")}</p></div></div>}
      <section><h3>Documents</h3>{data.documents.length === 0 ? <p className="cf-muted">None uploaded.</p> : <ul className="admin-list">{data.documents.map((document) => {
        const version = document.versions.find((item) => item.id === document.current_version_id) ?? document.versions.at(-1);
        return <li key={document.id}><strong>{document.document_type}</strong> · {version?.filename ?? "—"} · v{version?.version ?? 0} <StatusPill status={document.verification?.status ?? "PENDING_REVIEW"}/>
          {version && <button className="text-button" onClick={() => setOpening({ documentId: document.id, versionId: version.id, name: version.filename })}>Open (logged)</button>}</li>;
      })}</ul>}</section>
      {data.assignments.map((assignment) => <section key={assignment.id}><h3>Assignment · {assignment.agent_company} <StatusPill status={assignment.status}/></h3>
        <p className="cf-muted">Bill of Entry: {assignment.drafts.length ? humanize(assignment.drafts[assignment.drafts.length - 1].kind) : "not started"}</p>
        {assignment.status_updates.length > 0 && <ul className="admin-list">{assignment.status_updates.map((update) => <li key={update.id}><strong>{update.stage}</strong> · {formatDateTime(update.created_at)}{update.note && <p>{update.note}</p>}</li>)}</ul>}
        {(assignment.status === "AWAITING_ACCEPTANCE" || assignment.status === "ACCEPTED") && <button className="secondary danger" onClick={() => setCancelling(assignment.id)}>Cancel assignment</button>}
        {data.timelines[assignment.id] && <details><summary>Timeline</summary><ul className="admin-activity">{data.timelines[assignment.id].map((event, index) => <li key={index}><strong>{event.title}</strong><span>{event.actor ?? ""}{event.detail ? ` · ${event.detail}` : ""}</span><time>{formatDateTime(event.at)}</time></li>)}</ul></details>}
      </section>)}
      {data.complaints.length > 0 && <section><h3>Complaints</h3><ul className="admin-list">{data.complaints.map((complaint) => <li key={complaint.id}>{humanize(complaint.category)}{complaint.is_dispute && " (dispute)"} <StatusPill status={complaint.status}/><p>{complaint.description}</p></li>)}</ul></section>}
      <section><h3>Administrator notes</h3>
        {data.notes.length === 0 ? <p className="cf-muted">No notes yet. Notes are visible to administrators only.</p> : <ul className="admin-list">{data.notes.map((item) => <li key={item.id}><p>{item.note}</p><small className="cf-muted">{item.by ?? "Administrator"} · {formatDateTime(item.at)}</small></li>)}</ul>}
        <form onSubmit={addNote} className="admin-note-form"><textarea rows={2} value={note} onChange={(event) => setNote(event.target.value)} placeholder="Add an internal note" minLength={3} maxLength={2000}/><button className="secondary" disabled={note.trim().length < 3}>Add note</button></form>
      </section>
    </>}
    {cancelling && <ReasonDialog title="Cancel assignment" label="Reason (sent to the importer and the agent)" confirm="Cancel assignment" danger onCancel={() => setCancelling(undefined)} onSubmit={async (reason) => { await adminApi.cancelAssignment(cancelling, reason); setCancelling(undefined); await reload(); onChanged(); }}/>}
    {opening && <ReasonDialog title={`Open ${opening.name}`} label="Why do you need to open this trade document? (logged)" confirm="Open document" onCancel={() => setOpening(undefined)} onSubmit={async (reason) => { setPreview({ file: await adminApi.tradeDocument(opening.documentId, opening.versionId, reason), name: opening.name }); setOpening(undefined); }}/>}
    {preview && <FilePreview file={preview.file} name={preview.name} onClose={() => setPreview(undefined)}/>}
  </Drawer>;
}

const COMPLAINT_STATUSES = ["OPEN", "IN_REVIEW", "RESOLVED", "DISMISSED"];

function ComplaintList() {
  const [status, setStatus] = useState("");
  const [disputes, setDisputes] = useState(false);
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<string>();
  const { data, error, forbidden, loading, reload } = useAdminLoad(() => adminApi.complaints({ status: status || undefined, is_dispute: disputes || undefined, page, size: 20 }), [status, disputes, page]);
  if (forbidden) return <AdminOnly/>;
  return <>
    <div className="admin-filters">
      <select value={status} onChange={(event) => { setStatus(event.target.value); setPage(1); }} aria-label="Status"><option value="">Any status</option>{COMPLAINT_STATUSES.map((item) => <option key={item} value={item}>{humanize(item)}</option>)}</select>
      <label className="cf-confirm"><input type="checkbox" checked={disputes} onChange={(event) => { setDisputes(event.target.checked); setPage(1); }}/>Disputes only</label>
    </div>
    {error && <div className="verification-alert" role="alert">{error}</div>}
    <section className="panel">
      {loading && !data ? <p className="verification-empty" role="status">Loading complaints…</p> : data && data.items.length === 0 ? <p className="verification-empty">No complaints.</p> : data && <>
        <div className="verification-table-wrap"><table className="verification-table admin-table">
          <thead><tr><th>Complaint</th><th>From</th><th>About</th><th>Status</th><th>Assigned</th><th>Filed</th></tr></thead>
          <tbody>{data.items.map((row) => <tr key={row.id} className="admin-clickable" onClick={() => setSelected(row.id)}>
            <td><strong>{humanize(row.category)}{row.is_dispute && " · dispute"}</strong><p className="cf-muted">{row.description.slice(0, 120)}{row.description.length > 120 ? "…" : ""}</p></td>
            <td>{row.reporter}</td><td>{row.against ?? "—"}</td><td><StatusPill status={row.status}/></td><td>{row.assigned_to ?? "—"}</td><td>{formatDateTime(row.created_at)}</td>
          </tr>)}</tbody>
        </table></div>
        <Pager page={data.page} size={data.size} total={data.total} onPage={setPage}/>
      </>}
    </section>
    {selected && <ComplaintDrawer id={selected} onClose={() => setSelected(undefined)} onChanged={() => void reload()}/>}
  </>;
}

function ComplaintDrawer({ id, onClose, onChanged }: { id: string; onClose: () => void; onChanged: () => void }) {
  const { data, error, reload } = useAdminLoad(() => adminApi.complaint(id), [id]);
  const [note, setNote] = useState("");
  const [nextStatus, setNextStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState("");
  const run = async (action: () => Promise<unknown>) => {
    setBusy(true);
    setActionError("");
    try { await action(); setNote(""); setNextStatus(""); await reload(); onChanged(); } catch (actionFailure) { setActionError(errorOf(actionFailure)); } finally { setBusy(false); }
  };
  return <Drawer title={data ? `${humanize(data.category)}${data.is_dispute ? " · dispute" : ""}` : "Complaint"} kicker="COMPLAINT" onClose={onClose}>
    {(error || actionError) && <div className="verification-alert" role="alert">{error || actionError}</div>}
    {!data ? <p className="cf-muted">Loading…</p> : <>
      <dl className="admin-kv">
        <div><dt>Status</dt><dd><StatusPill status={data.status}/></dd></div>
        <div><dt>From</dt><dd>{data.reporter.name}</dd></div>
        <div><dt>About</dt><dd>{data.against?.name ?? "—"}</dd></div>
        <div><dt>Filed</dt><dd>{formatDateTime(data.created_at)}</dd></div>
      </dl>
      <p>{data.description}</p>
      {data.resolution_note && <p><strong>Resolution:</strong> {data.resolution_note}</p>}
      <div className="admin-actions">{!data.assigned_admin_id && <button className="secondary" disabled={busy} onClick={() => void run(() => adminApi.assignComplaint(id))}>Assign to me</button>}</div>
      <section><h3>History</h3><ul className="admin-activity">{data.events.map((event, index) => <li key={index}><strong>{event.to_status ? `${humanize(event.from_status ?? "new")} → ${humanize(event.to_status)}` : humanize(event.kind)}</strong><span>{event.by ?? "System"}{event.note ? ` · ${event.note}` : ""}</span><time>{formatDateTime(event.at)}</time></li>)}</ul></section>
      <section className="admin-note-form">
        <textarea rows={3} value={note} onChange={(event) => setNote(event.target.value)} placeholder="Note (required to resolve or dismiss; shared with the reporter)" maxLength={2000}/>
        <div className="admin-actions">
          <button className="secondary" disabled={busy || note.trim().length < 3} onClick={() => void run(() => adminApi.complaintNote(id, note.trim()))}>Add internal note</button>
          <select value={nextStatus} onChange={(event) => setNextStatus(event.target.value)} aria-label="New status"><option value="">Change status…</option>{COMPLAINT_STATUSES.filter((item) => item !== data.status).map((item) => <option key={item} value={item}>{humanize(item)}</option>)}</select>
          <button className="primary" disabled={busy || !nextStatus} onClick={() => void run(() => adminApi.complaintStatus(id, nextStatus, note.trim()))}>Update status</button>
        </div>
      </section>
    </>}
  </Drawer>;
}

function ReviewList() {
  const [hidden, setHidden] = useState<"" | "true" | "false">("");
  const [reported, setReported] = useState(false);
  const [page, setPage] = useState(1);
  const [hiding, setHiding] = useState<string>();
  const [actionError, setActionError] = useState("");
  const { data, error, forbidden, loading, reload } = useAdminLoad(() => adminApi.reviews({ hidden: hidden === "" ? undefined : hidden === "true", reported: reported || undefined, page, size: 20 }), [hidden, reported, page]);
  if (forbidden) return <AdminOnly/>;
  return <>
    <div className="admin-filters">
      <select value={hidden} onChange={(event) => { setHidden(event.target.value as "" | "true" | "false"); setPage(1); }} aria-label="Visibility"><option value="">Visible and hidden</option><option value="false">Visible</option><option value="true">Hidden</option></select>
      <label className="cf-confirm"><input type="checkbox" checked={reported} onChange={(event) => { setReported(event.target.checked); setPage(1); }}/>Reported only</label>
    </div>
    {(error || actionError) && <div className="verification-alert" role="alert">{error || actionError}</div>}
    <section className="panel">
      {loading && !data ? <p className="verification-empty" role="status">Loading reviews…</p> : data && data.items.length === 0 ? <p className="verification-empty">No reviews.</p> : data && <>
        <div className="verification-table-wrap"><table className="verification-table admin-table">
          <thead><tr><th>Agent</th><th>Importer</th><th>Rating</th><th>Comment</th><th>Reports</th><th>Visibility</th><th/></tr></thead>
          <tbody>{data.items.map((row) => <tr key={row.id}>
            <td>{row.agent}</td><td>{row.importer}</td><td>{"★".repeat(row.rating)}{"☆".repeat(5 - row.rating)}</td><td>{row.comment || "—"}</td><td>{row.open_reports}</td>
            <td>{row.hidden ? <><StatusPill status="DEACTIVATED"/><p className="cf-muted">{row.hidden_reason}</p></> : <StatusPill status="ACTIVE"/>}</td>
            <td>{row.hidden
              ? <button className="text-button" onClick={() => void adminApi.restoreReview(row.id).then(() => reload()).catch((restoreError: unknown) => setActionError(errorOf(restoreError)))}>Restore</button>
              : <button className="text-button" onClick={() => setHiding(row.id)}>Hide</button>}</td>
          </tr>)}</tbody>
        </table></div>
        <Pager page={data.page} size={data.size} total={data.total} onPage={setPage}/>
      </>}
    </section>
    {hiding && <ReasonDialog title="Hide review" label="Reason (kept in the audit log; the importer can see it is hidden)" confirm="Hide review" danger onCancel={() => setHiding(undefined)} onSubmit={async (reason) => { await adminApi.hideReview(hiding, reason); setHiding(undefined); await reload(); }}/>}
  </>;
}
