import { useState } from "react";
import { downloadBlob } from "../tradeApi";
import { adminApi, type ReportName } from "./adminApi";
import { AdminHead, AdminOnly, DateRange, StatusPill, Stat, Tabs, errorOf, formatDateTime, humanize, renderValue, taka, useAdminLoad } from "./shared";

type Go = (page: string, id?: string) => void;

function sum(values: Record<string, number> | undefined, keys?: string[]): number {
  if (!values) return 0;
  return Object.entries(values).filter(([key]) => !keys || keys.includes(key)).reduce((total, [, value]) => total + (typeof value === "number" ? value : 0), 0);
}

/** Administrator overview: platform counts, queue, licences, trades, complaints, AI and payments. */
export function AdminOverview({ go }: { go: Go }) {
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const { data, error, forbidden, loading } = useAdminLoad(() => adminApi.overview(from || undefined, to || undefined), [from, to]);
  if (forbidden) return <AdminOnly/>;
  const ai = data?.ai_jobs.last_24h ?? {};
  const aiTotal = sum(ai);
  const aiFailed = sum(ai, ["FAILED", "TIMED_OUT"]);
  const realRevenue = data ? Object.values(data.payments.real).reduce((total, item) => total + item.amount, 0) : 0;
  const testRevenue = data ? Object.values(data.payments.test).reduce((total, item) => total + item.amount, 0) : 0;
  return <>
    <AdminHead eyebrow="ADMINISTRATION" title="Platform overview" sub={data ? `Activity from ${data.date_from} to ${data.date_to}. Counts without a period are current totals.` : "Live platform figures."}
      action={<DateRange from={from} to={to} onChange={(nextFrom, nextTo) => { setFrom(nextFrom); setTo(nextTo); }}/>}/>
    {error && <div className="verification-alert" role="alert">{error}</div>}
    {loading && !data && <p className="verification-empty" role="status">Loading overview…</p>}
    {data && <>
      <section className="admin-stats">
        <Stat label="Business accounts" value={sum(data.users_by_role).toLocaleString()} note={Object.entries(data.users_by_role).map(([role, count]) => `${role}: ${count}`).join(" · ") || "None yet"}/>
        <Stat label="New registrations" value={data.new_registrations} note={Object.entries(data.new_registrations_by_role).map(([role, count]) => `${role}: ${count}`).join(" · ") || "In this period"}/>
        <Stat label="Awaiting review" value={data.applications.SUBMITTED ?? 0} note={`${data.applications.CHANGES_REQUESTED ?? 0} waiting on applicants`} tone={(data.applications.SUBMITTED ?? 0) > 0 ? "amber" : ""}/>
        <Stat label="Suspended / deactivated" value={`${data.accounts.SUSPENDED ?? 0} / ${data.accounts.DEACTIVATED ?? 0}`} note={`${data.accounts.ACTIVE ?? 0} active`}/>
        <Stat label="Licences" value={`${data.licences.expired} expired`} note={`${data.licences.expiring} expiring within ${data.licences.warning_days} days`} tone={data.licences.expired > 0 ? "red" : ""}/>
        <Stat label="Import requests" value={sum(data.import_requests, ["OPEN", "IN_CLEARANCE"])} note={`${data.import_requests.created_in_range ?? 0} created in period · ${data.import_requests.COMPLETED ?? 0} completed`}/>
        <Stat label="Assignments" value={data.assignments.ACCEPTED ?? 0} note={`${data.assignments.AWAITING_ACCEPTANCE ?? 0} awaiting acceptance · ${data.exporter_links_pending} exporter confirmations pending`}/>
        <Stat label="Open complaints" value={sum(data.complaints, ["OPEN", "IN_REVIEW"])} note={`${data.complaints.disputes_open ?? 0} open disputes`} tone={sum(data.complaints, ["OPEN", "IN_REVIEW"]) > 0 ? "amber" : ""}/>
        <Stat label="AI jobs (24 h)" value={aiTotal} note={aiTotal ? `${aiFailed} failed (${Math.round(aiFailed / aiTotal * 100)}%)` : "No jobs"} tone={aiFailed > 0 ? "red" : ""}/>
        <Stat label="Revenue in period" value={taka(realRevenue)} note={`${taka(testRevenue)} test payments · ${data.payments.failed_in_range} failed`}/>
      </section>
      <div className="admin-grid">
        <section className="panel"><div className="panel-title"><div><h2>Longest waiting applications</h2><p>Submitted applications, oldest first</p></div><button className="text-button" onClick={() => go("AdminVerification")}>Open queue</button></div>
          {data.oldest_waiting.length === 0 ? <p className="cf-muted">Nothing is waiting for review.</p> : <table className="verification-table"><tbody>{data.oldest_waiting.map((item) => <tr key={item.id} className="admin-clickable" onClick={() => go("AdminVerification", item.id)}>
            <td><strong>{item.company_name ?? "Unnamed business"}</strong><p className="cf-muted">{item.reference ?? "—"}</p></td><td>{formatDateTime(item.waiting_since)}</td><td>{item.overdue ? <StatusPill status="FAILED"/> : <StatusPill status="SUBMITTED"/>}</td></tr>)}</tbody></table>}
          {data.oldest_waiting.some((item) => item.overdue) && <p className="cf-muted">Red rows have waited longer than the review time limit.</p>}
        </section>
        <section className="panel"><div className="panel-title"><div><h2>Recent administrator activity</h2><p>Latest admin actions</p></div><button className="text-button" onClick={() => go("AdminAudit")}>Audit log</button></div>
          {data.recent_admin_activity.length === 0 ? <p className="cf-muted">No admin activity yet.</p> : <ul className="admin-activity">{data.recent_admin_activity.map((event) => <li key={event.id}><strong>{humanize(event.action.replace(/^admin\./, ""))}</strong><span>{event.actor_name ?? "System"}{event.target_name ? ` → ${event.target_name}` : ""}</span><time>{formatDateTime(event.created_at)}</time></li>)}</ul>}
        </section>
      </div>
    </>}
  </>;
}

const REPORTS: { value: ReportName; label: string }[] = [
  { value: "platform", label: "Platform" }, { value: "trade", label: "Trade" }, { value: "revenue", label: "Revenue" },
  { value: "reviews", label: "Reviews" }, { value: "complaints", label: "Complaints" },
];

/** Reports with CSV / XLSX export. */
export function AdminReports() {
  const [name, setName] = useState<ReportName>("platform");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [exporting, setExporting] = useState("");
  const [exportError, setExportError] = useState("");
  const { data, error, forbidden, loading } = useAdminLoad(() => adminApi.report(name, from || undefined, to || undefined), [name, from, to]);
  if (forbidden) return <AdminOnly/>;
  const download = async (format: "csv" | "xlsx") => {
    setExporting(format);
    setExportError("");
    try {
      const blob = await adminApi.exportReport(name, format, from || undefined, to || undefined);
      downloadBlob(blob, `tradexa-${name}-${data?.date_from ?? "from"}-${data?.date_to ?? "to"}.${format}`);
    } catch (downloadError) {
      setExportError(errorOf(downloadError));
    } finally {
      setExporting("");
    }
  };
  return <>
    <AdminHead eyebrow="REPORTS & ANALYTICS" title="Reports" sub="Figures come from live platform records. Exports are logged in the audit log."
      action={<div className="admin-actions"><button className="secondary" disabled={!!exporting} onClick={() => void download("csv")}>{exporting === "csv" ? "Exporting…" : "Export CSV"}</button><button className="secondary" disabled={!!exporting} onClick={() => void download("xlsx")}>{exporting === "xlsx" ? "Exporting…" : "Export Excel"}</button></div>}/>
    <div className="admin-toolbar"><Tabs value={name} options={REPORTS} onChange={setName}/><DateRange from={from} to={to} onChange={(nextFrom, nextTo) => { setFrom(nextFrom); setTo(nextTo); }}/></div>
    {(error || exportError) && <div className="verification-alert" role="alert">{error || exportError}</div>}
    {loading && !data && <p className="verification-empty" role="status">Loading report…</p>}
    {data && <>
      <p className="cf-muted">{data.date_from} to {data.date_to}</p>
      {Object.keys(data.summary).length > 0 && <section className="admin-stats">{Object.entries(data.summary).map(([key, value]) => <Stat key={key} label={humanize(key)} value={key.includes("amount") || key.includes("revenue") ? taka(value as number) : renderValue(value)}/>)}</section>}
      {data.tables.map((table) => <section className="panel admin-report-table" key={table.key}>
        <div className="panel-title"><div><h2>{table.title}</h2>{table.note && <p>{table.note}</p>}</div></div>
        {table.rows.length === 0 ? <p className="cf-muted">No data for this period.</p> : <div className="verification-table-wrap"><table className="verification-table">
          <thead><tr>{table.columns.map((column) => <th key={column.key}>{column.label}</th>)}</tr></thead>
          <tbody>{table.rows.map((row, index) => <tr key={index}>{table.columns.map((column) => <td key={column.key}>{renderValue(row[column.key])}</td>)}</tr>)}</tbody>
        </table></div>}
      </section>)}
      {data.unavailable.length > 0 && <section className="panel"><h2>Not available</h2>{data.unavailable.map((item, index) => <p key={index}><strong>{item.title ?? item.key ?? "Figure"}:</strong> {item.reason ?? "Not tracked by the platform yet."}</p>)}</section>}
    </>}
  </>;
}
