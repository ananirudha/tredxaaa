import { useCallback, useEffect, useState } from "react";
import { messagesApi, type OpenConversation } from "../messagesApi";
import { shipmentsApi, type Shipment, type ShipmentDetail, type ShipmentInput, type ShipmentSummary, type TimelineItem } from "../shipmentsApi";
import { downloadBlob, errorText, startPolling, tradeApi } from "../tradeApi";
import { Badge, Icon, PageTitle } from "../ui";

export type ShipmentPage = "Shipments" | "Messages" | "Agents" | "Documents" | "Clearance" | "BuyerRequests";
type Go = (page: ShipmentPage, focus?: { id?: string; requestId?: string }) => void;

/** Standard milestones on the progress strip; a step is done only once someone reported it. */
const STEPS: { code: string; label: string }[] = [
  { code: "BOOKED", label: "Shipment booked" },
  { code: "DEPARTED", label: "Departed" },
  { code: "IN_TRANSIT", label: "In transit" },
  { code: "ARRIVED_AT_PORT", label: "Arrived at port" },
  { code: "CUSTOMS_CLEARANCE", label: "Customs clearance" },
  { code: "RELEASED", label: "Released" },
  { code: "DELIVERED", label: "Delivered" },
];

function day(value: string | null | undefined): string {
  return value ? new Date(value).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "Not provided";
}
function stamp(value: string): string {
  return new Date(value).toLocaleString(undefined, { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
}
function toLocalInput(value: string | null): string {
  if (!value) return "";
  const date = new Date(value);
  return new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
}
function fromLocalInput(value: string): string | null {
  return value ? new Date(value).toISOString() : null;
}

/** Status for the summary badge, from what has actually been reported. */
function currentStatus(timeline: TimelineItem[], shipment: Shipment | null): [string, string] {
  const reported = new Set(timeline.map((item) => item.milestone));
  for (const [code, label, tone] of [
    ["DELIVERED", "Delivered", "green"], ["RELEASED", "Released", "green"], ["CUSTOMS_CLEARANCE", "In customs clearance", "purple"],
    ["ARRIVED_AT_PORT", "Arrived at port", "blue"], ["IN_TRANSIT", "In transit", "blue"], ["DEPARTED", "Departed", "blue"], ["BOOKED", "Booked", "slate"],
  ] as const) if (reported.has(code)) return [label, tone];
  return shipment ? ["No milestones reported", "slate"] : ["Awaiting shipment details", "amber"];
}

async function openConversation(go: Go, body: OpenConversation, setError: (message: string) => void): Promise<void> {
  try {
    const conversation = await messagesApi.open(body);
    go("Messages", { id: conversation.id });
  } catch (openError) {
    setError(errorText(openError, "The conversation could not be opened."));
  }
}

export function ShipmentTracking({ role, focusId, go }: { role: string; focusId?: string; go: Go }) {
  return focusId ? <ShipmentDetailView requestId={focusId} role={role} go={go}/> : <ShipmentList role={role} go={go}/>;
}

function ShipmentList({ role, go }: { role: string; go: Go }) {
  const [items, setItems] = useState<ShipmentSummary[]>();
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try { setItems(await shipmentsApi.list()); setError(""); } catch (loadError) { setError(errorText(loadError, "Shipments could not be loaded.")); setItems((current) => current ?? []); }
  }, []);
  useEffect(() => { void load(); return startPolling(() => void load(), 60_000); }, [load]);
  const empty = role === "Exporter"
    ? "No shipments yet. Shipments appear here for import requests you have confirmed as the exporter."
    : role === "C&F Agent"
      ? "No shipments yet. Shipments appear here once you accept a C&F assignment."
      : "No shipments yet. Create an import request; its shipment appears here once your exporter enters the shipment details.";
  return <>
    <PageTitle eyebrow="SHIPMENT TRACKING" title="Your shipments" sub="One shipment per import request, with milestones reported by the parties to the trade."/>
    {error && <div className="verification-alert" role="alert">{error}</div>}
    <section className="panel">
      {!items ? <p className="verification-empty" role="status">Loading…</p> : items.length === 0 ? <p className="verification-empty">{empty}</p>
        : <div className="verification-table-wrap"><table className="verification-table">
          <thead><tr><th>Import request</th><th>Route</th><th>Carrier</th><th>Estimated arrival</th><th>Latest milestone</th><th/></tr></thead>
          <tbody>{items.map((item) => <tr key={item.request.id}>
            <td><strong>{item.request.reference}</strong><p className="cf-muted">{item.request.title}</p></td>
            <td>{item.shipment?.port_of_loading || item.request.origin_country} → {item.shipment?.port_of_discharge || item.request.port_of_entry}</td>
            <td>{item.shipment?.carrier || <span className="cf-muted">Not provided</span>}</td>
            <td>{item.shipment?.eta ? day(item.shipment.eta) : <span className="cf-muted">Not provided</span>}</td>
            <td>{item.latest_milestone ? <><Badge tone="blue">{item.latest_milestone}</Badge><p className="cf-muted">{item.latest_at ? stamp(item.latest_at) : ""}</p></> : <Badge tone={item.shipment ? "slate" : "amber"}>{item.shipment ? "No milestones yet" : "No shipment details yet"}</Badge>}</td>
            <td><button className="primary" onClick={() => go("Shipments", { id: item.request.id })}>Track</button></td>
          </tr>)}</tbody>
        </table></div>}
    </section>
  </>;
}

function ShipmentDetailView({ requestId, role, go }: { requestId: string; role: string; go: Go }) {
  const [data, setData] = useState<ShipmentDetail>();
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [editing, setEditing] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const load = useCallback(async () => {
    try { setData(await shipmentsApi.get(requestId)); setError(""); } catch (loadError) { setError(errorText(loadError, "This shipment could not be loaded.")); }
  }, [requestId]);
  useEffect(() => { void load(); return startPolling(() => void load(), 60_000); }, [load]);

  if (!data) return <>
    <PageTitle eyebrow="SHIPMENT TRACKING" title="Shipment" sub="Loading shipment details…" action={<button className="secondary" onClick={() => go("Shipments")}>All shipments</button>}/>
    {error ? <div className="verification-alert" role="alert">{error}</div> : <p className="verification-empty" role="status">Loading…</p>}
  </>;

  const { request, shipment, agent, timeline, tracking, permissions } = data;
  const [statusLabel, statusTone] = currentStatus(timeline, shipment);
  const reported = new Map<string, TimelineItem>();
  timeline.forEach((item) => { if (!reported.has(item.milestone)) reported.set(item.milestone, item); });
  const done = STEPS.filter((step) => reported.has(step.code)).length;
  const download = async () => {
    setDownloading(true);
    try { downloadBlob(await shipmentsApi.reportPdf(request.id), `shipment-report-${request.reference}.pdf`); } catch (downloadError) { setError(errorText(downloadError, "The report could not be downloaded.")); } finally { setDownloading(false); }
  };
  const agentPlace = agent ? [agent.customs_station, agent.city || agent.district].filter(Boolean).join(" · ") : "";
  const initials = (agent?.company ?? "").split(/\s+/).filter(Boolean).slice(0, 2).map((part) => part[0]).join("").toUpperCase();

  return <>
    <PageTitle eyebrow="SHIPMENT TRACKING" title={`${request.port_of_entry}-bound shipment`} sub={`Shipment for import request ${request.reference} · ${request.title}`}
      action={<div className="shipment-actions"><button className="secondary" onClick={() => go("Shipments")}>All shipments</button><button className="secondary" disabled={downloading} onClick={() => void download()}>{downloading ? "Preparing…" : "Download shipment report"}</button></div>}/>
    {error && <div className="verification-alert" role="alert">{error}</div>}
    {notice && <div className="verification-notice" role="status">{notice}</div>}
    <div className="shipment-summary">
      <div><span>IMPORT REQUEST</span><strong>{request.reference}</strong></div>
      <div><span>BILL OF LADING</span><strong>{shipment?.bill_of_lading_number || "Not provided"}</strong></div>
      <div><span>CARRIER</span><strong>{shipment?.carrier || "Not provided"}</strong></div>
      <div><span>ESTIMATED ARRIVAL</span><strong>{shipment?.eta ? day(shipment.eta) : "Not provided"}</strong></div>
      <Badge tone={statusTone}>{statusLabel}</Badge>
    </div>
    <div className="shipment-grid">
      <section className="map-card">
        <div className="map-top">
          <div><span>PORT OF LOADING</span><strong>{shipment?.port_of_loading || `Not provided (origin: ${request.origin_country})`}</strong></div>
          <div className="route-line"><i/><span className="ship"><Icon name="ship" size={16}/></span><i/></div>
          <div className="right"><span>PORT OF DISCHARGE</span><strong>{shipment?.port_of_discharge || `Not provided (entry: ${request.port_of_entry})`}</strong></div>
        </div>
        {shipment ? <dl className="shipment-facts">
          <div><dt>ETD · estimated departure</dt><dd>{day(shipment.etd)}</dd></div>
          <div><dt>ATD · actual departure</dt><dd>{day(shipment.atd)}</dd></div>
          <div><dt>ETA · estimated arrival</dt><dd>{day(shipment.eta)}</dd></div>
          <div><dt>ATA · actual arrival</dt><dd>{day(shipment.ata)}</dd></div>
          <div><dt>Vessel</dt><dd>{shipment.vessel_name || "Not provided"}</dd></div>
          <div><dt>Voyage</dt><dd>{shipment.voyage_number || "Not provided"}</dd></div>
          <div className="wide"><dt>Containers</dt><dd>{shipment.container_numbers.length ? shipment.container_numbers.join(", ") : "Not provided"}</dd></div>
          <div className="wide"><dt>Exporter</dt><dd>{request.exporter_company || "Not provided"}{request.exporter_company && !request.exporter_confirmed ? " (not confirmed on Tradexa)" : ""}</dd></div>
        </dl> : <p className="verification-empty shipment-facts-empty">{permissions.can_edit_details
          ? "Enter the carrier, bill of lading, vessel and dates so the importer and C&F agent can follow the shipment."
          : request.exporter_confirmed
            ? `${request.exporter_company} hasn't entered the shipment details yet.`
            : "Shipment details are entered by the exporter once they confirm this import request on Tradexa."}</p>}
        <div className="data-notice"><Icon name="alert" size={15}/><span>{tracking.message} Milestones below are reported by the parties to this trade.</span></div>
        {(permissions.can_edit_details || (role === "Importer" && request.exporter_confirmed)) && <div className="shipment-card-actions">
          {permissions.can_edit_details && <button className="primary" onClick={() => setEditing(!editing)}>{editing ? "Close editor" : shipment ? "Edit shipment details" : "Enter shipment details"}</button>}
          {role === "Importer" && request.exporter_confirmed && <button className="secondary" onClick={() => void openConversation(go, { kind: "IMPORT_REQUEST", import_request_id: request.id }, setError)}><Icon name="chat" size={16}/>Message exporter</button>}
          {role === "Exporter" && <button className="secondary" onClick={() => void openConversation(go, { kind: "IMPORT_REQUEST", import_request_id: request.id }, setError)}><Icon name="chat" size={16}/>Message importer</button>}
        </div>}
      </section>
      <aside className="agent-card panel">
        <span className="kicker">ASSIGNED C&F AGENT</span>
        {agent ? <>
          <div className="agent-profile"><div className="avatar large">{initials || "CF"}</div><div><strong>{agent.company}</strong><p>{agentPlace || "Location not provided"}</p></div></div>
          <div className="agent-status"><div className="shipment-agent-badges"><Badge tone={agent.status === "ACCEPTED" || agent.status === "COMPLETED" ? "green" : "amber"}>{agent.status === "ACCEPTED" ? "Assignment accepted" : agent.status === "COMPLETED" ? "Clearance completed" : "Awaiting acceptance"}</Badge>
            {agent.licence_valid === false && <Badge tone="red">Licence expired</Badge>}</div></div>
          <div className="agent-contact"><span>Assignment</span><strong>{agent.accepted_at ? `Accepted ${day(agent.accepted_at)}` : "Not accepted yet"}</strong><p>Clearance stages appear on the timeline as “Reported by your C&amp;F agent”.</p></div>
          {role === "Importer" && (agent.status === "ACCEPTED" || agent.status === "COMPLETED") && <button className="secondary full" onClick={() => void openConversation(go, { kind: "ASSIGNMENT", assignment_id: agent.assignment_id }, setError)}><Icon name="chat" size={16}/>Message agent</button>}
          {role === "C&F Agent" && <button className="secondary full" onClick={() => void openConversation(go, { kind: "ASSIGNMENT", assignment_id: agent.assignment_id }, setError)}><Icon name="chat" size={16}/>Message importer</button>}
        </> : <>
          <p className="verification-empty">{role === "Exporter" ? "Customs clearance is handled between the importer and their C&F agent." : "No C&F agent is assigned to this import request yet."}</p>
          {role === "Importer" && <button className="secondary full" onClick={() => go("Agents", { requestId: request.id })}><Icon name="users" size={16}/>Find C&amp;F agents</button>}
        </>}
      </aside>
    </div>
    {editing && permissions.can_edit_details && <ShipmentEditor requestId={request.id} shipment={shipment} onSaved={(next) => { setData(next); setEditing(false); setNotice("Shipment details saved."); }}/>}
    <section className="panel timeline-panel">
      <div className="panel-title"><div><h2>Shipment milestones</h2><p>Reported movement and clearance progress, oldest first</p></div><span>{done} of {STEPS.length} reported</span></div>
      <div className="shipment-timeline">{STEPS.map((step, index) => {
        const item = reported.get(step.code);
        return <div className={item ? "done" : ""} key={step.code}><span>{item ? <Icon name="check" size={13}/> : index + 1}</span><strong>{step.label}</strong><small>{item ? day(item.at) : "Not reported"}</small></div>;
      })}</div>
      {timeline.length === 0 ? <p className="verification-empty">No milestones have been reported yet.</p>
        : <ol className="shipment-log">{timeline.map((item) => <li key={`${item.kind}-${item.id}`}>
          <div><strong>{item.title}</strong><time>{stamp(item.at)}</time></div>
          <p>{item.reported_by_label}{item.reporter ? ` · ${item.reporter}` : ""}</p>
          {item.note && <p className="shipment-log-note">{item.note}</p>}
          {item.document && <p className="cf-muted">Document: {item.document.label}</p>}
          <Badge tone={item.verified ? "green" : "slate"}>{item.verified ? "Officially verified" : "Party-reported · not verified"}</Badge>
        </li>)}</ol>}
      {permissions.milestones.length > 0 && <ReportMilestone requestId={request.id} role={role} assignmentId={agent?.assignment_id} milestones={permissions.milestones} onReported={(next) => { setData(next); setNotice("Milestone reported."); }}/>}
    </section>
  </>;
}

function ShipmentEditor({ requestId, shipment, onSaved }: { requestId: string; shipment: Shipment | null; onSaved: (detail: ShipmentDetail) => void }) {
  const [form, setForm] = useState({
    carrier: shipment?.carrier ?? "", bill_of_lading_number: shipment?.bill_of_lading_number ?? "", vessel_name: shipment?.vessel_name ?? "",
    voyage_number: shipment?.voyage_number ?? "", container_numbers: (shipment?.container_numbers ?? []).join(", "),
    port_of_loading: shipment?.port_of_loading ?? "", port_of_discharge: shipment?.port_of_discharge ?? "",
    etd: toLocalInput(shipment?.etd ?? null), atd: toLocalInput(shipment?.atd ?? null), eta: toLocalInput(shipment?.eta ?? null), ata: toLocalInput(shipment?.ata ?? null),
  });
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const set = (key: keyof typeof form) => (event: React.ChangeEvent<HTMLInputElement>) => setForm({ ...form, [key]: event.target.value });
  const save = async (event: React.FormEvent) => {
    event.preventDefault();
    setSaving(true);
    const body: ShipmentInput = {
      carrier: form.carrier || null, bill_of_lading_number: form.bill_of_lading_number || null, vessel_name: form.vessel_name || null,
      voyage_number: form.voyage_number || null, container_numbers: form.container_numbers.split(/[,\n]/).map((x) => x.trim()).filter(Boolean),
      port_of_loading: form.port_of_loading || null, port_of_discharge: form.port_of_discharge || null,
      etd: fromLocalInput(form.etd), atd: fromLocalInput(form.atd), eta: fromLocalInput(form.eta), ata: fromLocalInput(form.ata),
    };
    try { onSaved(await shipmentsApi.save(requestId, body)); } catch (saveError) { setError(errorText(saveError, "The shipment details could not be saved.")); } finally { setSaving(false); }
  };
  const field = (key: keyof typeof form, label: string, type = "text", placeholder = "") => <label>{label}<input type={type} value={form[key]} onChange={set(key)} placeholder={placeholder}/></label>;
  return <form className="panel shipment-editor" onSubmit={(event) => void save(event)}>
    <div className="panel-title"><div><h2>Shipment details</h2><p>Visible to the importer and their C&amp;F agent. Leave unknown fields empty.</p></div></div>
    {error && <div className="verification-alert" role="alert">{error}</div>}
    <div className="shipment-editor-grid">
      {field("carrier", "Carrier", "text", "e.g. Maersk Line")}{field("bill_of_lading_number", "Bill of lading number")}
      {field("vessel_name", "Vessel name")}{field("voyage_number", "Voyage number")}
      {field("port_of_loading", "Port of loading")}{field("port_of_discharge", "Port of discharge")}
      {field("etd", "ETD (estimated departure)", "datetime-local")}{field("atd", "ATD (actual departure)", "datetime-local")}
      {field("eta", "ETA (estimated arrival)", "datetime-local")}{field("ata", "ATA (actual arrival)", "datetime-local")}
      <label className="wide">Container numbers<input value={form.container_numbers} onChange={set("container_numbers")} placeholder="Separate with commas, e.g. MSKU1234567, MSCU7654321"/></label>
    </div>
    <div className="modal-actions"><button className="primary" disabled={saving}>{saving ? "Saving…" : "Save shipment details"}</button></div>
  </form>;
}

function ReportMilestone({ requestId, role, assignmentId, milestones, onReported }: { requestId: string; role: string; assignmentId?: string; milestones: string[]; onReported: (detail: ShipmentDetail) => void }) {
  const [milestone, setMilestone] = useState(milestones[0]);
  const [occurredAt, setOccurredAt] = useState(() => toLocalInput(new Date().toISOString()));
  const [note, setNote] = useState("");
  const [documentId, setDocumentId] = useState("");
  const [documents, setDocuments] = useState<{ id: string; label: string }[]>([]);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    // Only the importer and an accepted agent can read the Document Center.
    const source = role === "Importer" ? tradeApi.documents(requestId) : role === "C&F Agent" && assignmentId ? tradeApi.assignmentDocuments(assignmentId) : null;
    source?.then((list) => setDocuments(list.documents.filter((d) => !d.removed_at).map((d) => ({ id: d.id, label: `${d.document_type} · ${d.versions[d.versions.length - 1]?.filename ?? ""}` })))).catch(() => setDocuments([]));
  }, [requestId, role, assignmentId]);
  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!occurredAt) { setError("Enter when it happened."); return; }
    setSaving(true);
    try {
      onReported(await shipmentsApi.report(requestId, { milestone, occurred_at: new Date(occurredAt).toISOString(), note: note.trim() || null, document_id: documentId || null }));
      setNote(""); setDocumentId(""); setError("");
    } catch (reportError) { setError(errorText(reportError, "The milestone could not be reported.")); } finally { setSaving(false); }
  };
  return <form className="shipment-report-form" onSubmit={(event) => void submit(event)}>
    <h3>Report a milestone</h3>
    <p className="cf-muted">Your report is shown with your business name and marked as party-reported. It can't be edited or deleted later; add another update to correct it.</p>
    {error && <div className="verification-alert" role="alert">{error}</div>}
    <div className="shipment-editor-grid">
      <label>Milestone<select value={milestone} onChange={(event) => setMilestone(event.target.value)}>{milestones.map((m) => <option key={m}>{m}</option>)}</select></label>
      <label>When it happened<input type="datetime-local" value={occurredAt} max={toLocalInput(new Date().toISOString())} onChange={(event) => setOccurredAt(event.target.value)}/></label>
      <label className="wide">Note (optional)<input value={note} maxLength={2000} onChange={(event) => setNote(event.target.value)} placeholder="e.g. Container gated out at Chattogram"/></label>
      {documents.length > 0 && <label className="wide">Supporting document (optional)<select value={documentId} onChange={(event) => setDocumentId(event.target.value)}><option value="">None</option>{documents.map((d) => <option key={d.id} value={d.id}>{d.label}</option>)}</select></label>}
    </div>
    <div className="modal-actions"><button className="primary" disabled={saving}>{saving ? "Reporting…" : "Report milestone"}</button></div>
  </form>;
}
