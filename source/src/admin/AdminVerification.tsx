import { useState } from "react";
import type { DocumentKind } from "../api";
import { FilePreview } from "../clearanceUi";
import { adminApi, APPLICATION_LABELS, DOCUMENT_LABELS, STEP_LABELS, type ApplicationDetail, type QueueTab } from "./adminApi";
import { RenewalQueue } from "./AdminRenewals";
import { AdminHead, AdminOnly, Drawer, Pager, ReasonDialog, StatusPill, Tabs, errorOf, formatDateTime, formatDay, taka, useAdminLoad } from "./shared";

const TABS: { value: QueueTab; label: string }[] = [
  { value: "SUBMITTED", label: "Awaiting review" }, { value: "CHANGES_REQUESTED", label: "Changes requested" },
  { value: "APPROVED", label: "Approved" }, { value: "REJECTED", label: "Rejected" }, { value: "DRAFT", label: "Not submitted" },
];
const PAYMENT_LABELS = { PAID: "Paid", TEST_PAID: "Paid (test)", FAILED: "Payment failed", UNPAID: "Unpaid" };

/** Business verification queue and application review. */
export function AdminVerification({ initialApplicationId, initialSubmissionId }: { initialApplicationId?: string; initialSubmissionId?: string }) {
  const [view, setView] = useState<"applications" | "renewals">(initialSubmissionId ? "renewals" : "applications");
  if (view === "renewals") return <>
    <AdminHead eyebrow="BUSINESS VERIFICATION" title="Renewals & re-verification" sub="Review renewed licences and documents requested again. Approving updates the document's dates on the business record; the original registration is unchanged."/>
    <Tabs value={view} options={[{ value: "applications", label: "Registrations" }, { value: "renewals", label: "Renewals & re-verification" }]} onChange={setView}/>
    <RenewalQueue initialSubmissionId={initialSubmissionId}/>
  </>;
  return <ApplicationQueue initialApplicationId={initialApplicationId} onRenewals={() => setView("renewals")}/>;
}

function ApplicationQueue({ initialApplicationId, onRenewals }: { initialApplicationId?: string; onRenewals: () => void }) {
  const [tab, setTab] = useState<QueueTab>("SUBMITTED");
  const [search, setSearch] = useState("");
  const [q, setQ] = useState("");
  const [accountType, setAccountType] = useState("");
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<string | undefined>(initialApplicationId);
  const { data, error, forbidden, loading, reload } = useAdminLoad(() => adminApi.queue({ tab, q: q || undefined, account_type: accountType || undefined, page, size: 20 }), [tab, q, accountType, page]);
  if (forbidden) return <AdminOnly/>;
  return <>
    <AdminHead eyebrow="BUSINESS VERIFICATION" title="Verification queue" sub="Review registrations, compare documents with entered details, then approve, reject or ask for changes."/>
    <Tabs value="applications" options={[{ value: "applications", label: "Registrations" }, { value: "renewals", label: "Renewals & re-verification" }]} onChange={(value) => { if (value === "renewals") onRenewals(); }}/>
    <div className="admin-toolbar">
      <Tabs value={tab} options={TABS} counts={data?.counts} onChange={(value) => { setTab(value); setPage(1); }}/>
      <div className="admin-filters compact">
        <form onSubmit={(event) => { event.preventDefault(); setQ(search.trim()); setPage(1); }}><input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Company, applicant, email or reference"/><button className="secondary">Search</button></form>
        <select value={accountType} onChange={(event) => { setAccountType(event.target.value); setPage(1); }} aria-label="Account type"><option value="">All account types</option><option>Importer</option><option>Exporter</option><option>C&amp;F Agent</option></select>
      </div>
    </div>
    {error && <div className="verification-alert" role="alert">{error}</div>}
    <section className="panel">
      {loading && !data ? <p className="verification-empty" role="status">Loading applications…</p> : data && data.items.length === 0 ? <p className="verification-empty">No applications in this list.</p> : data && <>
        <div className="verification-table-wrap"><table className="verification-table admin-table">
          <thead><tr><th>Business</th><th>Type</th><th>Applicant</th><th>{tab === "DRAFT" ? "Started" : "Submitted"}</th><th>Documents</th><th>Payment</th><th>Last decision</th></tr></thead>
          <tbody>{data.items.map((row) => <tr key={row.id} className="admin-clickable" onClick={() => setSelected(row.id)}>
            <td><strong>{row.company_name ?? "Unnamed business"}</strong><p className="cf-muted">{row.reference ?? "No reference yet"}{row.resubmitted_at && " · resubmitted"}</p></td>
            <td>{row.account_type}</td>
            <td>{row.applicant_name}<p className="cf-muted">{row.applicant_email}</p></td>
            <td>{formatDateTime(row.resubmitted_at ?? row.submitted_at ?? row.created_at)}</td>
            <td>{row.document_count}</td>
            <td><StatusPill status={row.payment_status}/> <span className="sr-only">{PAYMENT_LABELS[row.payment_status]}</span></td>
            <td>{row.last_reviewer ? `${row.last_reviewer} · ${formatDay(row.reviewed_at)}` : "—"}</td>
          </tr>)}</tbody>
        </table></div>
        <Pager page={data.page} size={data.size} total={data.total} onPage={setPage}/>
      </>}
    </section>
    {selected && <ApplicationDrawer id={selected} onClose={() => setSelected(undefined)} onDecided={() => void reload()}/>}
  </>;
}

function ApplicationDrawer({ id, onClose, onDecided }: { id: string; onClose: () => void; onDecided: () => void }) {
  const { data, setData, error, forbidden } = useAdminLoad(() => adminApi.application(id), [id]);
  const [dialog, setDialog] = useState<"reject" | "changes">();
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState("");
  const [notice, setNotice] = useState("");
  const [preview, setPreview] = useState<{ file: Blob; name: string }>();

  if (forbidden) return <Drawer title="Application" onClose={onClose}><AdminOnly/></Drawer>;
  const application = data?.application;
  const approve = async () => {
    if (!data) return;
    if (!window.confirm(`Approve ${application?.company_name ?? "this business"}? The applicant is emailed and can start trading.`)) return;
    setBusy(true);
    setActionError("");
    try {
      await adminApi.approve(data.applicant.id);
      setData(await adminApi.application(id));
      setNotice("Application approved. The applicant has been emailed.");
      onDecided();
    } catch (approveError) {
      setActionError(errorOf(approveError));
    } finally {
      setBusy(false);
    }
  };
  const openDocument = async (kind: DocumentKind, name: string) => {
    setActionError("");
    try { setPreview({ file: await adminApi.applicationDocument(id, kind), name }); } catch (openError) { setActionError(errorOf(openError)); }
  };
  const canDecide = application?.status === "SUBMITTED";
  const canRequestChanges = application?.status === "SUBMITTED" || application?.status === "REJECTED";
  const agent = application?.account_type === "C&F Agent";
  const paid = application?.payments.find((payment) => payment.status === "SUCCEEDED");

  return <Drawer title={application?.company_name ?? "Application"} kicker={application ? `${application.reference ?? "NOT SUBMITTED"} · ${APPLICATION_LABELS[application.status].toUpperCase()}` : "APPLICATION"} onClose={onClose}>
    {(error || actionError) && <div className="verification-alert" role="alert">{error || actionError}</div>}
    {notice && <p className="profile-saved" role="status">{notice}</p>}
    {!data || !application ? <p className="cf-muted">Loading…</p> : <>
      <div className="admin-actions">
        {canDecide && <button className="primary" disabled={busy} onClick={() => void approve()}>{busy ? "Approving…" : "Approve"}</button>}
        {canRequestChanges && <button className="secondary" disabled={busy} onClick={() => setDialog("changes")}>Request changes</button>}
        {canDecide && <button className="secondary danger" disabled={busy} onClick={() => setDialog("reject")}>Reject</button>}
      </div>
      {application.status === "CHANGES_REQUESTED" && application.changes_requested && <div className="cf-pending"><div><strong>Changes requested {formatDateTime(application.changes_requested.requested_at)}</strong><p>{application.changes_requested.message}</p>{application.changes_requested.documents.length > 0 && <p>Documents: {application.changes_requested.documents.map((kind) => DOCUMENT_LABELS[kind]).join(", ")}</p>}</div></div>}
      <div className="admin-columns">
        <section><h3>Applicant</h3><dl className="admin-kv">
          <div><dt>Account holder</dt><dd>{data.applicant.name} · {data.applicant.email}</dd></div>
          <div><dt>Contact</dt><dd>{application.contact_name ?? "—"} · {application.designation ?? "—"}</dd></div>
          <div><dt>Contact email / mobile</dt><dd>{application.contact_email ?? "—"} · {application.contact_phone ?? "—"}</dd></div>
          <div><dt>Account</dt><dd><StatusPill status={data.applicant.account_status}/> · registered {formatDay(data.applicant.created_at)}</dd></div>
        </dl></section>
        <section><h3>Business</h3><dl className="admin-kv">
          <div><dt>{agent ? "C&F agency" : "Company"}</dt><dd>{application.company_name ?? "—"}</dd></div>
          <div><dt>{agent ? "Registered business name" : "Business type"}</dt><dd>{application.business_type ?? "—"}</dd></div>
          <div><dt>Address</dt><dd>{[application.address, application.city, application.district, application.country].filter(Boolean).join(", ") || "—"}</dd></div>
          {!agent && <div><dt>Phone / website</dt><dd>{application.business_phone ?? "—"} · {application.website ?? "—"}</dd></div>}
        </dl></section>
        <section><h3>Legal &amp; licence</h3><dl className="admin-kv">
          <div><dt>Licence number</dt><dd>{application.licence_number ?? "—"}</dd></div>
          {agent ? <>
            <div><dt>Issuing authority</dt><dd>{application.issuing_authority ?? "—"}</dd></div>
            <div><dt>Validity</dt><dd>{formatDay(application.licence_issue_date)} – {formatDay(application.licence_expiry_date)}</dd></div>
            <div><dt>Customs station</dt><dd>{application.customs_station ?? "—"}</dd></div>
          </> : <div><dt>Registered / expires</dt><dd>{formatDay(application.licence_registration_date)} · {formatDay(application.licence_expiry_date)}</dd></div>}
          <div><dt>Trade Licence</dt><dd>{application.trade_licence_number ?? "—"}</dd></div>
          <div><dt>e-TIN / BIN</dt><dd>{application.etin_number ?? "—"} · {application.bin_vat_number ?? "—"}</dd></div>
        </dl></section>
        <section><h3>Documents</h3>
          {application.documents.length === 0 ? <p className="cf-muted">No documents uploaded.</p> : <ul className="admin-list">{application.documents.map((document) => <li key={document.kind}>
            <strong>{DOCUMENT_LABELS[document.kind]}</strong> · {document.filename} ({Math.round(document.size / 1024)} KB) <button className="text-button" onClick={() => void openDocument(document.kind, document.filename)}>Open</button>
          </li>)}</ul>}
          {application.required_documents.filter((kind) => !application.documents.some((document) => document.kind === kind)).map((kind) => <p key={kind} className="cf-muted">Missing: {DOCUMENT_LABELS[kind]}</p>)}
          <p className="cf-muted">{String(data.extraction.message ?? "")}</p>
        </section>
        <section><h3>Payment</h3>
          <p>{paid ? `${paid.method} · ${taka(paid.amount / 100)} · ${formatDateTime(paid.paid_at)}` : application.payments.length ? `${application.payments.length} failed attempt${application.payments.length === 1 ? "" : "s"}` : "Not paid"}</p>
          <p className="cf-muted">Refunds: Not available.</p>
        </section>
      </div>
      <section><h3>Decision history</h3>
        {data.history.length === 0 ? <p className="cf-muted">No decisions yet.</p> : <ul className="admin-list">{data.history.map((item) => <li key={item.id}>
          <StatusPill status={item.decision}/> {formatDateTime(item.created_at)}{item.reviewer ? ` · ${item.reviewer}` : ""}
          {item.note && <p>{item.note}</p>}
          {item.requested_documents.length > 0 && <p className="cf-muted">Documents: {item.requested_documents.map((kind) => DOCUMENT_LABELS[kind as DocumentKind] ?? kind).join(", ")}</p>}
          {item.requested_steps.length > 0 && <p className="cf-muted">Sections: {item.requested_steps.map((step) => STEP_LABELS[step] ?? step).join(", ")}</p>}
        </li>)}</ul>}
      </section>
    </>}
    {dialog === "reject" && data && <ReasonDialog title="Reject application" label="Reason (sent to the applicant)" confirm="Reject" danger onCancel={() => setDialog(undefined)} onSubmit={async (reason) => {
      await adminApi.reject(data.applicant.id, reason);
      setData(await adminApi.application(id));
      setDialog(undefined);
      setNotice("Application rejected. The applicant has been emailed.");
      onDecided();
    }}/>}
    {dialog === "changes" && data && <RequestChangesDialog detail={data} onCancel={() => setDialog(undefined)} onDone={(next) => { setData(next); setDialog(undefined); setNotice("Changes requested. The applicant has been emailed and can edit their application."); onDecided(); }}/>}
    {preview && <FilePreview file={preview.file} name={preview.name} onClose={() => setPreview(undefined)}/>}
  </Drawer>;
}

function RequestChangesDialog({ detail, onCancel, onDone }: { detail: ApplicationDetail; onCancel: () => void; onDone: (detail: ApplicationDetail) => void }) {
  const [message, setMessage] = useState("");
  const [documents, setDocuments] = useState<DocumentKind[]>([]);
  const [steps, setSteps] = useState<number[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const toggle = <T,>(list: T[], value: T) => list.includes(value) ? list.filter((item) => item !== value) : [...list, value];
  const kinds = [...new Set([...detail.application.required_documents, ...detail.application.documents.map((document) => document.kind)])];
  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError("");
    try { onDone(await adminApi.requestChanges(detail.application.id, { message: message.trim(), documents, steps })); } catch (submitError) { setError(errorOf(submitError)); setBusy(false); }
  };
  return <div className="modal-backdrop" onClick={onCancel}><form className="modal" role="dialog" aria-modal="true" aria-label="Request changes" onClick={(event) => event.stopPropagation()} onSubmit={submit}>
    <div className="modal-top"><div><span className="kicker">REQUEST CHANGES</span><h2>{detail.application.company_name ?? "Application"}</h2><p>The applicant gets this message by email and can edit the sections you choose, then resubmit without paying again.</p></div><button type="button" aria-label="Close" onClick={onCancel}>×</button></div>
    <label>Message to the applicant<textarea rows={4} value={message} onChange={(event) => setMessage(event.target.value)} minLength={3} maxLength={2000} required autoFocus/></label>
    <fieldset className="admin-checks"><legend>Sections to correct</legend>{[2, 3, 4].map((step) => <label key={step}><input type="checkbox" checked={steps.includes(step)} onChange={() => setSteps(toggle(steps, step))}/>{STEP_LABELS[step]}</label>)}</fieldset>
    <fieldset className="admin-checks"><legend>Documents to upload again</legend>{kinds.map((kind) => <label key={kind}><input type="checkbox" checked={documents.includes(kind)} onChange={() => setDocuments(toggle(documents, kind))}/>{DOCUMENT_LABELS[kind]}</label>)}</fieldset>
    {error && <p className="auth-error" role="alert">{error}</p>}
    <div className="modal-actions"><button type="button" className="secondary" onClick={onCancel}>Cancel</button><button className="primary" disabled={busy || message.trim().length < 3}>{busy ? "Sending…" : "Send request"}</button></div>
  </form></div>;
}
