import { useState } from "react";
import { downloadBlob } from "../tradeApi";
import { adminApi, type AuditQuery, type Setting } from "./adminApi";
import { AdminHead, AdminOnly, DateRange, Drawer, Pager, StatusPill, Stat, errorOf, formatDateTime, humanize, renderValue, useAdminLoad } from "./shared";

/** AI service health and the job log. */
export function AdminAI() {
  const status = useAdminLoad(() => adminApi.aiStatus(), []);
  const [filters, setFilters] = useState<{ kind?: string; status?: string; service?: string; from?: string; to?: string; page: number }>({ page: 1 });
  const jobs = useAdminLoad(() => adminApi.aiJobs({ ...filters, size: 50 }), [JSON.stringify(filters)]);
  const [selected, setSelected] = useState<string>();
  if (status.forbidden || jobs.forbidden) return <AdminOnly/>;
  const set = (change: Partial<typeof filters>) => setFilters((current) => ({ ...current, page: 1, ...change }));
  const job = jobs.data?.items.find((item) => item.id === selected);
  return <>
    <AdminHead eyebrow="AI SYSTEM MONITORING" title="AI services" sub="Health checks, last-24-hour volumes and every AI job. Error messages are sanitised; document contents are never stored here."
      action={<button className="secondary" onClick={() => { void status.reload(); void jobs.reload(); }}>Refresh</button>}/>
    {(status.error || jobs.error) && <div className="verification-alert" role="alert">{status.error || jobs.error}</div>}
    <section className="admin-stats">{status.data?.map((service) => {
      const total = Object.values(service.jobs_24h).reduce((sum, value) => sum + value, 0);
      return <article className={`admin-stat ${!service.configured ? "" : service.health_check === false ? "red" : "green"}`} key={service.service}>
        <span>{service.label}</span>
        <strong>{!service.configured ? "Not configured" : service.health_check === null ? "Configured" : service.health_check ? "Healthy" : "Unreachable"}</strong>
        <small>{total} jobs (24 h){service.failure_rate_24h !== null ? ` · ${Math.round(service.failure_rate_24h * 100)}% failed` : ""}{service.average_ms !== null ? ` · avg ${service.average_ms} ms · p95 ${service.p95_ms} ms` : ""}</small>
        {service.last_error && <small className="admin-error-text">Last error {formatDateTime(service.last_error.at)}: {service.last_error.code} {service.last_error.message}</small>}
      </article>;
    })}</section>
    <div className="admin-filters">
      <select value={filters.status ?? ""} onChange={(event) => set({ status: event.target.value || undefined })} aria-label="Job status"><option value="">Any status</option>{["QUEUED", "RUNNING", "SUCCEEDED", "FAILED", "TIMED_OUT"].map((item) => <option key={item} value={item}>{humanize(item)}</option>)}</select>
      <select value={filters.kind ?? ""} onChange={(event) => set({ kind: event.target.value || undefined })} aria-label="Job kind"><option value="">Any kind</option>{["DOCUMENT_VERIFICATION", "CORRECTION_SUGGEST", "CORRECTION_CONFIRM", "HUMAN_REVIEW_QUOTE", "HUMAN_REVIEW_REQUEST", "HUMAN_REVIEW_STATUS", "BILL_OF_ENTRY_DRAFT"].map((item) => <option key={item} value={item}>{humanize(item)}</option>)}</select>
      <select value={filters.service ?? ""} onChange={(event) => set({ service: event.target.value || undefined })} aria-label="Service"><option value="">Any service</option>{status.data?.map((service) => <option key={service.service} value={service.service}>{service.label}</option>)}</select>
      <DateRange from={filters.from ?? ""} to={filters.to ?? ""} onChange={(from, to) => set({ from: from || undefined, to: to || undefined })}/>
    </div>
    <section className="panel">
      {jobs.loading && !jobs.data ? <p className="verification-empty" role="status">Loading jobs…</p> : jobs.data && jobs.data.items.length === 0 ? <p className="verification-empty">No AI jobs match.</p> : jobs.data && <>
        <div className="verification-table-wrap"><table className="verification-table admin-table">
          <thead><tr><th>Queued</th><th>Kind</th><th>Status</th><th>Requested by</th><th>Duration</th><th>HTTP</th><th>Error</th></tr></thead>
          <tbody>{jobs.data.items.map((item) => <tr key={item.id} className="admin-clickable" onClick={() => setSelected(item.id)}>
            <td>{formatDateTime(item.queued_at)}</td><td>{humanize(item.kind)}{item.attempt > 1 ? ` (attempt ${item.attempt})` : ""}</td><td><StatusPill status={item.status}/></td>
            <td>{item.requested_by ?? "—"}</td><td>{item.duration_ms !== null ? `${item.duration_ms} ms` : "—"}</td><td>{item.http_status ?? "—"}</td><td>{item.error_code ?? "—"}</td>
          </tr>)}</tbody>
        </table></div>
        <Pager page={jobs.data.page} size={jobs.data.size} total={jobs.data.total} onPage={(page) => setFilters((current) => ({ ...current, page }))}/>
      </>}
    </section>
    {job && <Drawer title={humanize(job.kind)} kicker="AI JOB" onClose={() => setSelected(undefined)}><dl className="admin-kv">{Object.entries(job).map(([key, value]) => <div key={key}><dt>{humanize(key)}</dt><dd>{renderValue(value)}</dd></div>)}</dl></Drawer>}
  </>;
}

/** Audit log with filters and CSV export. */
export function AdminAudit({ initialTargetUserId }: { initialTargetUserId?: string }) {
  const [filters, setFilters] = useState<AuditQuery>({ page: 1, size: 50, target_user_id: initialTargetUserId });
  const [action, setAction] = useState("");
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState("");
  const [selected, setSelected] = useState<number>();
  const actions = useAdminLoad(() => adminApi.auditActions(), []);
  const { data, error, forbidden, loading } = useAdminLoad(() => adminApi.audit(filters), [JSON.stringify(filters)]);
  if (forbidden) return <AdminOnly/>;
  const set = (change: Partial<AuditQuery>) => setFilters((current) => ({ ...current, page: 1, ...change }));
  const exportCsv = async () => {
    setExporting(true);
    setExportError("");
    try { downloadBlob(await adminApi.exportAudit(filters), "tradexa-audit-log.csv"); } catch (downloadError) { setExportError(errorOf(downloadError)); } finally { setExporting(false); }
  };
  const event = data?.items.find((item) => item.id === selected);
  return <>
    <AdminHead eyebrow="AUDIT LOGS" title="Audit log" sub="Every sign-in, decision, document access and administrator action. Records can't be edited or deleted."
      action={<button className="secondary" disabled={exporting} onClick={() => void exportCsv()}>{exporting ? "Exporting…" : "Export CSV"}</button>}/>
    <div className="admin-filters">
      <form onSubmit={(formEvent) => { formEvent.preventDefault(); set({ action: action.trim() || undefined }); }}>
        <input list="audit-actions" value={action} onChange={(changeEvent) => setAction(changeEvent.target.value)} placeholder="Action, e.g. admin. or trade.document"/>
        <datalist id="audit-actions">{actions.data?.map((item) => <option key={item} value={item}/>)}</datalist>
        <button className="secondary">Filter</button>
      </form>
      <select value={filters.actor_role ?? ""} onChange={(changeEvent) => set({ actor_role: changeEvent.target.value || undefined })} aria-label="Actor role"><option value="">Any actor</option>{["Importer", "Exporter", "C&F Agent", "Administrator", "Developer"].map((role) => <option key={role}>{role}</option>)}</select>
      <select value={filters.outcome ?? ""} onChange={(changeEvent) => set({ outcome: (changeEvent.target.value || undefined) as AuditQuery["outcome"] })} aria-label="Outcome"><option value="">Any outcome</option><option value="SUCCESS">Success</option><option value="FAILURE">Failure</option></select>
      <input value={filters.entity_id ?? ""} onChange={(changeEvent) => set({ entity_id: changeEvent.target.value || undefined })} placeholder="Entity id"/>
      <DateRange from={filters.from ?? ""} to={filters.to ?? ""} onChange={(from, to) => set({ from: from || undefined, to: to || undefined })}/>
      {filters.target_user_id && <button className="text-button" onClick={() => set({ target_user_id: undefined })}>Clear user filter</button>}
    </div>
    {(error || exportError) && <div className="verification-alert" role="alert">{error || exportError}</div>}
    <section className="panel">
      {loading && !data ? <p className="verification-empty" role="status">Loading audit log…</p> : data && data.items.length === 0 ? <p className="verification-empty">No events match.</p> : data && <>
        <div className="verification-table-wrap"><table className="verification-table admin-table">
          <thead><tr><th>When</th><th>Action</th><th>Actor</th><th>Target</th><th>Entity</th><th>Outcome</th><th>IP</th></tr></thead>
          <tbody>{data.items.map((item) => <tr key={item.id} className="admin-clickable" onClick={() => setSelected(item.id)}>
            <td>{formatDateTime(item.created_at)}</td><td><code>{item.action}</code></td><td>{item.actor_name ?? "System"}{item.actor_role && <p className="cf-muted">{item.actor_role}</p>}</td>
            <td>{item.target_name ?? "—"}</td><td>{item.entity_type ? `${item.entity_type}` : "—"}</td><td><StatusPill status={item.outcome}/></td><td>{item.ip ?? "—"}</td>
          </tr>)}</tbody>
        </table></div>
        <Pager page={data.page} size={data.size} total={data.total} onPage={(page) => setFilters((current) => ({ ...current, page }))}/>
      </>}
    </section>
    {event && <Drawer title={event.action} kicker={`AUDIT EVENT #${event.id}`} onClose={() => setSelected(undefined)}>
      <dl className="admin-kv">
        <div><dt>When</dt><dd>{formatDateTime(event.created_at)}</dd></div>
        <div><dt>Actor</dt><dd>{event.actor_name ?? "System"} {event.actor_role ? `(${event.actor_role})` : ""}</dd></div>
        <div><dt>Target</dt><dd>{event.target_name ?? "—"}</dd></div>
        <div><dt>Entity</dt><dd>{event.entity_type ?? "—"} {event.entity_id ?? ""}</dd></div>
        <div><dt>Outcome</dt><dd>{event.outcome}</dd></div>
        <div><dt>IP / browser</dt><dd>{event.ip ?? "—"} · {event.user_agent ?? "—"}</dd></div>
      </dl>
      <h3>Details</h3><pre className="admin-json">{JSON.stringify(event.details, null, 2)}</pre>
    </Drawer>}
  </>;
}

/** Platform settings and read-only system information. */
export function AdminConfig() {
  const settings = useAdminLoad(() => adminApi.settings(), []);
  const system = useAdminLoad(() => adminApi.system(), []);
  if (settings.forbidden || system.forbidden) return <AdminOnly/>;
  const groups = [...new Set(settings.data?.map((item) => item.group) ?? [])];
  return <>
    <AdminHead eyebrow="CONFIGURATION" title="Platform settings" sub="Changes take effect immediately and are recorded in the audit log."/>
    {(settings.error || system.error) && <div className="verification-alert" role="alert">{settings.error || system.error}</div>}
    {groups.map((group) => <section className="panel" key={group}><h2>{group}</h2>
      {settings.data?.filter((item) => item.group === group).map((item) => <SettingRow key={item.key} setting={item} onSaved={(next) => settings.setData((current) => current?.map((entry) => entry.key === next.key ? next : entry))}/>)}
    </section>)}
    {system.data && <section className="panel"><h2>System</h2>
      <div className="admin-stats">
        <Stat label="Environment" value={system.data.environment}/>
        <Stat label="Payments" value={system.data.payment_provider} note={system.data.payment_provider_is_mock ? "Mock provider: no real money moves" : "Live provider"} tone={system.data.payment_provider_is_mock ? "amber" : "green"}/>
        <Stat label="File storage" value={system.data.storage_backend}/>
        <Stat label="Email sender" value={system.data.email_sender}/>
      </div>
      <h3>AI services</h3><ul className="admin-list">{system.data.ai_services.map((service, index) => <li key={index}>{String(service.label ?? service.service ?? "Service")}: {service.configured ? "configured" : "not configured"}</li>)}</ul>
      <h3>Roles</h3><ul className="admin-list">{system.data.roles.map((role, index) => <li key={index}><strong>{String(role.role ?? "")}</strong>{role.staff ? " — staff" : ""}</li>)}</ul>
      <h3>Security</h3><p>{system.data.two_factor}</p>
      {system.data.not_available.length > 0 && <><h3>Not available yet</h3><ul className="admin-list">{system.data.not_available.map((item, index) => <li key={index}><strong>{item.item ?? ""}</strong>{item.reason ? ` — ${item.reason}` : ""}</li>)}</ul></>}
    </section>}
  </>;
}

function SettingRow({ setting, onSaved }: { setting: Setting; onSaved: (setting: Setting) => void }) {
  const numeric = typeof setting.default === "number";
  const toText = (value: unknown) => numeric ? String(value) : JSON.stringify(value, null, 2);
  const [text, setText] = useState(toText(setting.value));
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);
  const dirty = text !== toText(setting.value);
  const save = async (value?: unknown) => {
    setError("");
    setSaved(false);
    let parsed: unknown = value;
    if (parsed === undefined) {
      try { parsed = numeric ? Number(text) : JSON.parse(text); } catch { setError("Enter valid JSON."); return; }
      if (numeric && !Number.isFinite(parsed as number)) { setError("Enter a number."); return; }
    }
    setBusy(true);
    try {
      const next = await adminApi.updateSetting(setting.key, parsed, setting.updated_at);
      onSaved(next);
      setText(toText(next.value));
      setSaved(true);
    } catch (saveError) {
      setError(errorOf(saveError));
    } finally {
      setBusy(false);
    }
  };
  return <div className="admin-setting">
    <div><strong>{setting.label}</strong><p className="cf-muted">{setting.help}</p><small className="cf-muted">Default: {numeric ? String(setting.default) : JSON.stringify(setting.default)}{setting.updated_at ? ` · changed ${formatDateTime(setting.updated_at)}` : ""}</small></div>
    <div>
      {numeric ? <input type="number" value={text} onChange={(event) => { setText(event.target.value); setSaved(false); }}/> : <textarea rows={Math.min(8, text.split("\n").length + 1)} value={text} onChange={(event) => { setText(event.target.value); setSaved(false); }} spellCheck={false}/>}
      {error && <p className="auth-error" role="alert">{error}</p>}
      {saved && <p className="profile-saved" role="status">Saved.</p>}
      <div className="admin-actions">
        <button className="primary" disabled={busy || !dirty} onClick={() => void save()}>{busy ? "Saving…" : "Save"}</button>
        {JSON.stringify(setting.value) !== JSON.stringify(setting.default) && <button className="text-button" disabled={busy} onClick={() => void save(setting.default)}>Reset to default</button>}
      </div>
    </div>
  </div>;
}
