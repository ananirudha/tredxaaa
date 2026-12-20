// Administrator: human document checking. Every request from importers and exporters, assign
// each file to an eligible C&F agent (never the requester), follow the work, review the corrected
// file and either accept it (requester notified) or return it for further correction.

import { useState } from "react";
import { FilePreview, Pill } from "../clearanceUi";
import { downloadBlob, formatMoney, formatSize } from "../tradeApi";
import {
  DECISION_TONES, HUMAN_CHECK_LABELS, HUMAN_CHECK_TONES, humanCheckApi,
  type AdminDetail, type AdminQuery, type EligibleAgent, type HumanCheckStatus,
} from "../humanCheckApi";
import { AdminHead, AdminOnly, Drawer, Pager, ReasonDialog, Tabs, errorOf, formatDateTime, formatDay, useAdminLoad } from "./shared";

type TabValue = "ALL" | HumanCheckStatus;
const TABS: { value: TabValue; label: string }[] = [
  { value: "ALL", label: "All" },
  { value: "AWAITING_ASSIGNMENT", label: "Awaiting Assignment" },
  { value: "ASSIGNED", label: "Assigned" },
  { value: "UNDER_REVIEW", label: "Under Review" },
  { value: "SUBMITTED_TO_ADMIN", label: "Submitted to Administrator" },
  { value: "REVISION_REQUIRED", label: "Revision Required" },
  { value: "COMPLETED", label: "Completed" },
  { value: "SUBMITTED", label: "Payment pending" },
  { value: "CANCELLED", label: "Cancelled" },
];

function StatusBadge({ status }: { status: HumanCheckStatus }) {
  return <Pill tone={HUMAN_CHECK_TONES[status]}>{HUMAN_CHECK_LABELS[status]}</Pill>;
}

function paymentText(status: string, isTest: boolean): string {
  if (status === "SUCCEEDED") return isTest ? "Test payment (no money moved)" : "Paid";
  return status === "FAILED" ? "Payment failed" : "Payment pending";
}

export function AdminHumanChecks({ initialRequestId }: { initialRequestId?: string }) {
  const [filters, setFilters] = useState<AdminQuery & { tab: TabValue }>({ tab: "ALL", page: 1, size: 20 });
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState<string | undefined>(initialRequestId);
  const { data, error, forbidden, loading, reload } = useAdminLoad(
    () => humanCheckApi.adminList({ status: filters.tab === "ALL" ? undefined : filters.tab, role: filters.role, q: filters.q, page: filters.page, size: filters.size }),
    [JSON.stringify(filters)],
  );
  if (forbidden) return <AdminOnly/>;
  const set = (change: Partial<typeof filters>) => setFilters((current) => ({ ...current, page: 1, ...change }));
  const counts = data ? { ...data.counts, ALL: Object.values(data.counts).reduce((sum, value) => sum + value, 0) } : undefined;

  return <>
    <AdminHead eyebrow="HUMAN CHECK REQUESTS" title="Human check requests" sub="Manual document checking requested by importers and exporters (৳1,250 per file). Assign each file to an approved C&F agent, review the corrected file and complete the request."/>
    <Tabs value={filters.tab} options={TABS} onChange={(tab) => set({ tab })} counts={counts}/>
    <div className="admin-filters">
      <form onSubmit={(event) => { event.preventDefault(); set({ q: search.trim() || undefined }); }}><input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Request ID, file name, document or company"/><button className="secondary">Search</button></form>
      <select value={filters.role ?? ""} onChange={(event) => set({ role: event.target.value || undefined })} aria-label="Requester role"><option value="">Any requester</option><option value="Importer">Importers</option><option value="Exporter">Exporters</option></select>
    </div>
    {error && <div className="verification-alert" role="alert">{error}</div>}
    <section className="panel">
      {loading && !data ? <p className="verification-empty" role="status">Loading requests…</p> : data && data.items.length === 0 ? <p className="verification-empty">No human check requests match.</p> : data && <>
        <div className="verification-table-wrap"><table className="verification-table admin-table">
          <thead><tr><th>Request ID</th><th>Document / file</th><th>Requester</th><th>Role</th><th>Order</th><th>Submitted</th><th>Fee</th><th>Status</th><th>Assigned C&amp;F agent</th><th>Action</th></tr></thead>
          <tbody>{data.items.map((row) => <tr key={row.id} className="admin-clickable" onClick={() => setSelected(row.id)}>
            <td><strong>{row.reference}</strong></td>
            <td><strong>{row.document_label}</strong><p className="cf-muted">{row.filename}</p></td>
            <td>{row.requester_name}<p className="cf-muted">{row.requester_company}</p></td>
            <td>{row.requester_role}</td>
            <td>{row.import_request_reference ?? "—"}</td>
            <td>{formatDateTime(row.submitted_at)}</td>
            <td>{formatMoney(row.fee, row.currency)}<p className="cf-muted">{paymentText(row.payment_status, row.payment_is_test)}</p></td>
            <td><StatusBadge status={row.status}/>{row.has_pending_return && <p className="cf-muted">Corrected file to review</p>}</td>
            <td>{row.assigned_agent ?? "—"}{row.deadline && <p className="cf-muted">Due {formatDay(row.deadline)}</p>}</td>
            <td><button className="text-button" onClick={(event) => { event.stopPropagation(); setSelected(row.id); }}>
              {row.status === "AWAITING_ASSIGNMENT" ? "Assign" : row.status === "SUBMITTED_TO_ADMIN" ? "Review" : "View"}</button></td>
          </tr>)}</tbody>
        </table></div>
        <Pager page={data.page} size={data.size} total={data.total} onPage={(page) => setFilters((current) => ({ ...current, page }))}/>
      </>}
    </section>
    {selected && <RequestDrawer id={selected} onClose={() => setSelected(undefined)} onChanged={() => void reload()}/>}
  </>;
}

function RequestDrawer({ id, onClose, onChanged }: { id: string; onClose: () => void; onChanged: () => void }) {
  const { data, setData, error } = useAdminLoad(() => humanCheckApi.adminDetail(id), [id]);
  const [actionError, setActionError] = useState("");
  const [notice, setNotice] = useState("");
  const [preview, setPreview] = useState<{ file: Blob; name: string }>();
  const [withdrawing, setWithdrawing] = useState(false);
  const [revising, setRevising] = useState<string>();
  const [acceptNote, setAcceptNote] = useState("");
  const [busy, setBusy] = useState(false);

  const done = (next: AdminDetail, message: string) => { setData(next); setNotice(message); setActionError(""); onChanged(); };
  const openFile = async (load: () => Promise<Blob>, name: string, action: "preview" | "download") => {
    setActionError("");
    try { const file = await load(); if (action === "preview") setPreview({ file, name }); else downloadBlob(file, name); }
    catch (fileError) { setActionError(errorOf(fileError)); }
  };
  const accept = async (returnId: string) => {
    if (!data || !window.confirm("Accept this corrected file and complete the request? The requester is notified and can download it.")) return;
    setBusy(true);
    try { done(await humanCheckApi.accept(data.id, returnId, acceptNote.trim()), "Request completed. The requester has been notified."); setAcceptNote(""); }
    catch (acceptError) { setActionError(errorOf(acceptError)); }
    finally { setBusy(false); }
  };

  const pendingReturn = data?.returns.find((row) => row.decision === "PENDING");
  return <Drawer title={data ? `${data.reference} · ${data.document_label}` : "Human check request"} kicker="HUMAN CHECK REQUEST" onClose={onClose}>
    {(error || actionError) && <div className="verification-alert" role="alert">{error || actionError}</div>}
    {notice && <div className="verification-notice" role="status">{notice}</div>}
    {!data ? <p className="cf-muted">Loading…</p> : <>
      <dl className="admin-kv">
        <div><dt>Status</dt><dd><StatusBadge status={data.status}/></dd></div>
        <div><dt>File</dt><dd>{data.filename} · {formatSize(data.original_size)}</dd></div>
        <div><dt>Submitted</dt><dd>{formatDateTime(data.submitted_at)}</dd></div>
        <div><dt>Fee</dt><dd>{formatMoney(data.fee, data.currency)} · {paymentText(data.payment.status, data.payment.is_test)}</dd></div>
      </dl>
      <div className="verification-row-actions">
        <button className="secondary" onClick={() => void openFile(() => humanCheckApi.adminOriginal(data.id), data.filename, "preview")}>Preview original</button>
        <button className="secondary" onClick={() => void openFile(() => humanCheckApi.adminOriginal(data.id), data.filename, "download")}>Download original</button>
      </div>

      <h3>Requester</h3>
      <dl className="admin-kv">
        <div><dt>Name</dt><dd>{data.requester.name}</dd></div>
        <div><dt>Company</dt><dd>{data.requester.company}</dd></div>
        <div><dt>Role</dt><dd>{data.requester.role}</dd></div>
        <div><dt>Email</dt><dd>{data.requester.email || "—"}</dd></div>
        <div><dt>Phone</dt><dd>{data.requester.phone ?? "—"}</dd></div>
      </dl>
      {data.order && <><h3>Order</h3><dl className="admin-kv">
        <div><dt>Reference</dt><dd>{data.order.reference}</dd></div>
        <div><dt>Goods</dt><dd>{data.order.title}</dd></div>
        <div><dt>Importer</dt><dd>{data.order.importer_company}</dd></div>
        <div><dt>Port</dt><dd>{data.order.port_of_entry} · from {data.order.origin_country}</dd></div>
      </dl></>}
      <h3>Payment</h3>
      <dl className="admin-kv">
        <div><dt>Submission</dt><dd>{data.payment.submission_reference} · {data.payment.file_count} file{data.payment.file_count === 1 ? "" : "s"}</dd></div>
        <div><dt>Status</dt><dd>{paymentText(data.payment.status, data.payment.is_test)}</dd></div>
        <div><dt>Method</dt><dd>{data.payment.method ?? "—"}{data.payment.provider ? ` via ${data.payment.provider}` : ""}</dd></div>
        <div><dt>Reference</dt><dd>{data.payment.provider_ref ?? "—"}</dd></div>
      </dl>

      {data.can_assign && <AssignForm requestId={data.id} onAssigned={(next) => done(next, "Assigned. The C&F agent has been notified.")}/>}
      {data.status === "SUBMITTED" && <p className="cf-pending-note">The payment for this request isn't confirmed yet. It can be assigned once it is.</p>}

      <h3>Assignments</h3>
      {data.assignments.length === 0 ? <p className="cf-muted">Not assigned yet.</p> : <div className="verification-table-wrap"><table className="verification-table">
        <thead><tr><th>Assignment</th><th>C&amp;F agent</th><th>Deadline</th><th>Status</th></tr></thead>
        <tbody>{data.assignments.map((row) => <tr key={row.id}>
          <td><strong>{row.reference}</strong><p className="cf-muted">{formatDateTime(row.assigned_at)}{row.assigned_by ? ` by ${row.assigned_by}` : ""}</p></td>
          <td>{row.agent_company}<p className="cf-muted">{row.agent_name}</p>{row.instructions && <p className="cf-muted">Instructions: {row.instructions}</p>}</td>
          <td>{formatDay(row.deadline)}</td>
          <td><Pill tone={row.status === "ACTIVE" ? "blue" : row.status === "COMPLETED" ? "green" : "slate"}>{row.status === "ACTIVE" ? (row.started_at ? "Working" : "Assigned") : row.status === "COMPLETED" ? "Completed" : "Withdrawn"}</Pill>{row.cancel_reason && <p className="cf-muted">{row.cancel_reason}</p>}</td>
        </tr>)}</tbody>
      </table></div>}
      {data.can_unassign && <button className="text-button" onClick={() => setWithdrawing(true)}>Withdraw assignment</button>}

      <h3>Corrected files</h3>
      {data.returns.length === 0 ? <p className="cf-muted">The assigned agent hasn't returned a corrected file yet.</p> : <div className="hc-returns">{[...data.returns].reverse().map((row) => <article key={row.id} className="hc-return">
        <div className="hc-return-head"><strong>v{row.version} · {row.filename}</strong><Pill tone={DECISION_TONES[row.decision]}>{row.decision_label}</Pill></div>
        <p className="cf-muted">Submitted {formatDateTime(row.submitted_at)} · {formatSize(row.size)}</p>
        <p className="hc-notes"><strong>Checking notes:</strong> {row.notes}</p>
        {row.decision_note && <p><strong>Your decision note:</strong> {row.decision_note}</p>}
        <div className="verification-row-actions">
          <button className="text-button" onClick={() => void openFile(() => humanCheckApi.adminReturnFile(data.id, row.id), row.filename, "preview")}>Preview corrected</button>
          <button className="text-button" onClick={() => void openFile(() => humanCheckApi.adminReturnFile(data.id, row.id), row.filename, "download")}>Download corrected</button>
          <button className="text-button" onClick={() => void openFile(() => humanCheckApi.adminOriginal(data.id), data.filename, "preview")}>Compare with original</button>
        </div>
        {data.can_decide && pendingReturn?.id === row.id && <div className="hc-decision">
          <label>Note for the record (optional)<input value={acceptNote} maxLength={2000} onChange={(event) => setAcceptNote(event.target.value)}/></label>
          <div className="modal-actions">
            <button className="secondary" disabled={busy} onClick={() => setRevising(row.id)}>Return for further correction</button>
            <button className="primary" disabled={busy} onClick={() => void accept(row.id)}>{busy ? "Working…" : "Accept and complete"}</button>
          </div>
        </div>}
      </article>)}</div>}

      <h3>History</h3>
      <ol className="hc-timeline">{data.events.map((event, index) => <li key={`${event.created_at}-${index}`}><StatusBadge status={event.status}/><span>{formatDateTime(event.created_at)}{event.actor_role ? ` · ${event.actor_role}` : ""}</span>{event.note && <p>{event.note}</p>}</li>)}</ol>
    </>}
    {withdrawing && data && <ReasonDialog title="Withdraw assignment" label="Why is it withdrawn? The agent sees this." confirm="Withdraw" danger onCancel={() => setWithdrawing(false)}
      onSubmit={async (reason) => { done(await humanCheckApi.unassign(data.id, reason), "Assignment withdrawn. Assign another C&F agent."); setWithdrawing(false); }}/>}
    {revising && data && <ReasonDialog title="Return for further correction" label="What still needs to be corrected? The assigned agent sees this." confirm="Return to agent" onCancel={() => setRevising(undefined)}
      onSubmit={async (reason) => { done(await humanCheckApi.requestRevision(data.id, revising, reason), "Returned to the C&F agent for further correction."); setRevising(undefined); }}/>}
    {preview && <FilePreview file={preview.file} name={preview.name} onClose={() => setPreview(undefined)}/>}
  </Drawer>;
}

function AssignForm({ requestId, onAssigned }: { requestId: string; onAssigned: (detail: AdminDetail) => void }) {
  const { data: agents, error } = useAdminLoad(() => humanCheckApi.eligibleAgents(requestId), [requestId]);
  const [agentId, setAgentId] = useState("");
  const [deadline, setDeadline] = useState("");
  const [instructions, setInstructions] = useState("");
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState("");
  const today = new Date().toISOString().slice(0, 10);
  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!agentId) { setFormError("Choose a C&F agent."); return; }
    setBusy(true); setFormError("");
    try { onAssigned(await humanCheckApi.assign(requestId, { agent_id: agentId, deadline: deadline || null, instructions: instructions.trim() })); }
    catch (assignError) { setFormError(errorOf(assignError)); }
    finally { setBusy(false); }
  };
  const label = (agent: EligibleAgent) => `${agent.company} · ${agent.name}${agent.customs_station ? ` · ${agent.customs_station}` : ""} · ${agent.active_checks} active check${agent.active_checks === 1 ? "" : "s"}`;
  return <form className="hc-assign" onSubmit={(event) => void submit(event)}>
    <h3>Assign a C&amp;F agent</h3>
    <p className="cf-muted">Only registered, approved and active C&amp;F agents are listed.</p>
    {(error || formError) && <div className="verification-alert" role="alert">{error || formError}</div>}
    {agents && agents.length === 0 ? <p className="verification-empty">No eligible C&amp;F agent is available.</p> : <>
      <label>C&amp;F agent<select value={agentId} onChange={(event) => setAgentId(event.target.value)} required disabled={!agents || busy}>
        <option value="">{agents ? "Choose an agent" : "Loading agents…"}</option>
        {agents?.map((agent) => <option key={agent.id} value={agent.id}>{label(agent)}</option>)}
      </select></label>
      <label>Deadline (optional)<input type="date" min={today} value={deadline} onChange={(event) => setDeadline(event.target.value)} disabled={busy}/></label>
      <label>Instructions for the agent (optional)<textarea rows={3} maxLength={2000} value={instructions} onChange={(event) => setInstructions(event.target.value)} disabled={busy}/></label>
      <div className="modal-actions"><button className="primary" disabled={busy || !agentId}>{busy ? "Assigning…" : "Assign"}</button></div>
    </>}
  </form>;
}
