import { useCallback, useEffect, useState } from "react";
import { Icon } from "../components/Icon";
import { Badge, PageTitle } from "../components/ui";
import { errorMessage } from "../lib/api";
import {
  formatDate,
  MILESTONE_LABELS,
  nextStatuses,
  shipmentsApi,
  STAGE_LABELS,
  STATUS_LABELS,
  STATUS_TONES,
  type Milestone,
  type MilestoneStatus,
  type NewShipment,
  type Shipment,
  type ShipmentStatus,
  type ShipmentSummary,
} from "../lib/shipments";

const PORTS = ["Chattogram Port, Bangladesh", "Mongla Port, Bangladesh", "Dhaka ICD, Bangladesh", "Payra Port, Bangladesh"];
const INCOTERMS = ["", "EXW", "FCA", "FAS", "FOB", "CFR", "CIF", "CPT", "CIP", "DAP", "DPU", "DDP"];

function stageCaption(milestone: Milestone): string {
  if (milestone.status === "COMPLETED") return formatDate(milestone.completed_at);
  return MILESTONE_LABELS[milestone.status];
}

function NewShipmentModal({ onClose, onCreated }: { onClose: () => void; onCreated: (shipment: Shipment) => void }) {
  const [form, setForm] = useState<NewShipment>({ title: "", port_of_discharge: PORTS[0], destination: PORTS[0] });
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const set = (key: keyof NewShipment, value: string) => setForm((current) => ({ ...current, [key]: value }));
  const submit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSaving(true);
    setError("");
    const body: NewShipment = { title: form.title.trim() };
    for (const [key, value] of Object.entries(form)) {
      if (key !== "title" && typeof value === "string" && value.trim()) (body as Record<string, string>)[key] = key === "origin_country" ? value.trim().toUpperCase() : value.trim();
    }
    try {
      onCreated(await shipmentsApi.create(body));
    } catch (createError) {
      setError(errorMessage(createError, "The shipment could not be created."));
    } finally {
      setSaving(false);
    }
  };
  return <div className="modal-backdrop" onClick={onClose}><form className="modal" onClick={(e) => e.stopPropagation()} onSubmit={submit}>
    <div className="modal-top"><div><span className="kicker">NEW SHIPMENT</span><h2>Create a shipment</h2></div><button type="button" onClick={onClose}>×</button></div>
    <label>Product or shipment title<input value={form.title} onChange={(e) => set("title", e.target.value)} placeholder="e.g. Raw cotton import" maxLength={200} required/></label>
    <div className="form-row"><label>HS code<input value={form.hs_code ?? ""} onChange={(e) => set("hs_code", e.target.value)} placeholder="e.g. 5201.00"/></label><label>Country of origin<input value={form.origin_country ?? ""} onChange={(e) => set("origin_country", e.target.value)} placeholder="Two letters, e.g. CN" maxLength={2}/></label></div>
    <div className="form-row"><label>Port of loading<input value={form.port_of_loading ?? ""} onChange={(e) => set("port_of_loading", e.target.value)} placeholder="If known"/></label><label>Incoterms<select value={form.incoterms ?? ""} onChange={(e) => set("incoterms", e.target.value)}>{INCOTERMS.map((term) => <option key={term} value={term}>{term || "Not set"}</option>)}</select></label></div>
    <div className="form-row"><label>Destination port<select value={form.port_of_discharge} onChange={(e) => { set("port_of_discharge", e.target.value); set("destination", e.target.value); }}>{PORTS.map((port) => <option key={port}>{port}</option>)}</select></label><label>Estimated arrival<input type="date" value={form.estimated_arrival ?? ""} onChange={(e) => set("estimated_arrival", e.target.value)}/></label></div>
    {error && <p className="auth-error" role="alert">{error}</p>}
    <div className="modal-actions"><button type="button" className="secondary" onClick={onClose}>Cancel</button><button className="primary" type="submit" disabled={saving}>{saving ? "Creating..." : "Create shipment"}</button></div>
  </form></div>;
}

function StatusModal({ shipment, onClose, onSaved }: { shipment: Shipment; onClose: () => void; onSaved: (shipment: Shipment) => void }) {
  const options = nextStatuses(shipment.status);
  const [status, setStatus] = useState<ShipmentStatus>(options[0]);
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const submit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSaving(true);
    setError("");
    try {
      onSaved(await shipmentsApi.changeStatus(shipment.id, status, note.trim()));
    } catch (saveError) {
      setError(errorMessage(saveError, "The status could not be updated."));
    } finally {
      setSaving(false);
    }
  };
  return <div className="modal-backdrop" onClick={onClose}><form className="modal" onClick={(e) => e.stopPropagation()} onSubmit={submit}>
    <div className="modal-top"><div><span className="kicker">{shipment.reference}</span><h2>Record shipment status</h2></div><button type="button" onClick={onClose}>×</button></div>
    <label>New status<select value={status} onChange={(e) => setStatus(e.target.value as ShipmentStatus)}>{options.map((option) => <option key={option} value={option}>{STATUS_LABELS[option]}</option>)}</select></label>
    <label>Note<input value={note} onChange={(e) => setNote(e.target.value)} placeholder="Optional, e.g. departed Ningbo" maxLength={2000}/></label>
    <p className="modal-hint">Recorded by you as a manual update. Customs clearance status is set by the clearance workflow.</p>
    {error && <p className="auth-error" role="alert">{error}</p>}
    <div className="modal-actions"><button type="button" className="secondary" onClick={onClose}>Cancel</button><button className="primary" type="submit" disabled={saving}>{saving ? "Saving..." : "Save status"}</button></div>
  </form></div>;
}

function StageModal({ shipment, milestone, onClose, onSaved }: { shipment: Shipment; milestone: Milestone; onClose: () => void; onSaved: () => void }) {
  const choices: MilestoneStatus[] = ["PENDING", "IN_PROGRESS", "COMPLETED", "BLOCKED", "NOT_APPLICABLE"];
  const [status, setStatus] = useState<MilestoneStatus>(milestone.status);
  const [note, setNote] = useState(milestone.note ?? "");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const submit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSaving(true);
    setError("");
    try {
      await shipmentsApi.updateStage(shipment.id, milestone.stage, status, note.trim());
      onSaved();
    } catch (saveError) {
      setError(errorMessage(saveError, "The stage could not be updated."));
    } finally {
      setSaving(false);
    }
  };
  return <div className="modal-backdrop" onClick={onClose}><form className="modal" onClick={(e) => e.stopPropagation()} onSubmit={submit}>
    <div className="modal-top"><div><span className="kicker">{shipment.reference}</span><h2>{STAGE_LABELS[milestone.stage]}</h2></div><button type="button" onClick={onClose}>×</button></div>
    <label>Stage status<select value={status} onChange={(e) => setStatus(e.target.value as MilestoneStatus)}>{choices.map((choice) => <option key={choice} value={choice}>{MILESTONE_LABELS[choice]}</option>)}</select></label>
    <label>Note<input value={note} onChange={(e) => setNote(e.target.value)} placeholder="Required for blocked, not applicable or reopened stages" maxLength={2000}/></label>
    {error && <p className="auth-error" role="alert">{error}</p>}
    <div className="modal-actions"><button type="button" className="secondary" onClick={onClose}>Cancel</button><button className="primary" type="submit" disabled={saving}>{saving ? "Saving..." : "Save stage"}</button></div>
  </form></div>;
}

export function Shipments({ initialShipmentId }: { initialShipmentId?: string } = {}) {
  const [list, setList] = useState<ShipmentSummary[] | null>(null);
  const [selectedId, setSelectedId] = useState<string>(initialShipmentId ?? "");
  const [shipment, setShipment] = useState<Shipment | null>(null);
  const [error, setError] = useState("");
  const [creating, setCreating] = useState(false);
  const [changingStatus, setChangingStatus] = useState(false);
  const [editingStage, setEditingStage] = useState<Milestone | null>(null);
  const [busy, setBusy] = useState(false);

  const loadList = useCallback(async (preferId?: string) => {
    try {
      const page = await shipmentsApi.list();
      setList(page.items);
      setSelectedId((current) => preferId || (page.items.some((item) => item.id === current) ? current : page.items.find((item) => item.is_priority)?.id || page.items[0]?.id || ""));
    } catch (loadError) {
      setError(errorMessage(loadError, "Shipments could not be loaded."));
      setList([]);
    }
  }, []);

  const loadShipment = useCallback(async (id: string) => {
    if (!id) {
      setShipment(null);
      return;
    }
    try {
      setShipment(await shipmentsApi.get(id));
    } catch (loadError) {
      setError(errorMessage(loadError, "The shipment could not be loaded."));
    }
  }, []);

  useEffect(() => { void loadList(); }, [loadList]);
  useEffect(() => { void loadShipment(selectedId); }, [selectedId, loadShipment]);

  const refresh = async (updated?: Shipment) => {
    if (updated) setShipment(updated);
    else await loadShipment(selectedId);
    await loadList(updated?.id);
  };

  const togglePriority = async () => {
    if (!shipment) return;
    setBusy(true);
    try {
      await refresh(await shipmentsApi.setPriority(shipment.id, !shipment.is_priority));
    } catch (priorityError) {
      setError(errorMessage(priorityError));
    } finally {
      setBusy(false);
    }
  };

  const newButton = <button className="primary" onClick={() => setCreating(true)}><Icon name="plus" size={16}/>New shipment</button>;
  const modal = creating && <NewShipmentModal onClose={() => setCreating(false)} onCreated={(created) => { setCreating(false); setSelectedId(created.id); void refresh(created); }}/>;

  if (list === null) return <PageTitle eyebrow="SHIPMENT TRACKING" title="Shipments" sub="Loading your shipments..."/>;

  if (list.length === 0) return <>
    <PageTitle eyebrow="SHIPMENT TRACKING" title="Shipments" sub="Track each import from booking to delivery." action={newButton}/>
    {error && <p className="auth-error page-error" role="alert">{error}</p>}
    <section className="panel empty-state"><Icon name="ship" size={26}/><h2>No shipments yet</h2><p>Create your first shipment to start its trade timeline. Documents, verification and clearance will attach to it.</p>{newButton}</section>
    {modal}
  </>;

  const shippingLine = shipment?.parties.find((party) => party.role === "SHIPPING_LINE");
  const agent = shipment?.parties.find((party) => party.role === "CNF_AGENT");
  const stages = shipment?.timeline.stages ?? [];
  const done = stages.filter((stage) => stage.status === "COMPLETED" || stage.status === "NOT_APPLICABLE").length;
  const canChangeStatus = shipment ? nextStatuses(shipment.status).length > 0 : false;

  return <>
    <PageTitle eyebrow="SHIPMENT TRACKING" title={shipment?.title ?? "Shipments"} sub={shipment ? [shipment.reference, shipment.destination].filter(Boolean).join(" · ") : ""} action={<div className="page-actions">
      <select className="shipment-picker" aria-label="Choose shipment" value={selectedId} onChange={(event) => setSelectedId(event.target.value)}>{list.map((item) => <option key={item.id} value={item.id}>{item.is_priority ? "★ " : ""}{item.reference} · {item.title}</option>)}</select>
      {shipment && <button className="secondary" disabled={busy || (!shipment.is_priority && (shipment.status === "DELIVERED" || shipment.status === "CANCELLED"))} onClick={() => { void togglePriority(); }}>{shipment.is_priority ? "★ Priority" : "☆ Mark as priority"}</button>}
      {newButton}
    </div>}/>
    {error && <p className="auth-error page-error" role="alert">{error}</p>}
    {shipment && <>
      <div className="shipment-summary"><div><span>SHIPMENT ID</span><strong>{shipment.reference}</strong></div><div><span>ROUTE</span><strong>{shipment.port_of_loading || "Origin not set"} → {shipment.port_of_discharge || "Destination not set"}</strong></div><div><span>CARRIER</span><strong>{shippingLine?.name || "Not recorded"}</strong></div><div><span>ESTIMATED ARRIVAL</span><strong>{formatDate(shipment.estimated_arrival) || "Not set"}</strong></div><Badge tone={STATUS_TONES[shipment.status]}>{STATUS_LABELS[shipment.status]}</Badge></div>
      <div className="shipment-grid">
        <section className="map-card"><div className="map-top"><div><span>FROM</span><strong>{shipment.port_of_loading || "Not set"}</strong></div><div className="route-line"><i/><span className="ship"><Icon name="ship" size={16}/></span><i/></div><div className="right"><span>TO</span><strong>{shipment.port_of_discharge || "Not set"}</strong></div></div><div className="map-visual"><div className="continent c-one"/><div className="continent c-two"/><svg viewBox="0 0 600 220" preserveAspectRatio="none"><path d="M70 70 C190 30 300 190 510 130" fill="none" stroke="#176b87" strokeWidth="3" strokeDasharray="7 6"/><circle cx="70" cy="70" r="7" fill="#176b87"/><circle cx="510" cy="130" r="9" fill="#fff" stroke="#176b87" strokeWidth="4"/></svg><div className="vessel-label"><Icon name="ship" size={16}/><div><strong>{STATUS_LABELS[shipment.status]}</strong><span>{shipment.actual_departure ? `Departed ${formatDate(shipment.actual_departure)}` : "No departure recorded"}{shipment.actual_arrival ? ` · arrived ${formatDate(shipment.actual_arrival)}` : ""}</span></div></div></div><div className="data-notice"><Icon name="alert" size={15}/><span>Route drawing is illustrative. Vessel positions are not tracked yet; statuses are recorded manually.</span></div></section>
        <aside className="agent-card panel"><span className="kicker">ASSIGNED C&F AGENT</span>{agent ? <><div className="agent-profile"><div className="avatar large">{agent.name.split(" ").slice(0, 2).map((part) => part[0]).join("").toUpperCase()}</div><div><strong>{agent.name}</strong>{agent.address && <p>{agent.address}</p>}</div></div>{(agent.contact_email || agent.contact_phone) && <div className="agent-contact"><span>Contact</span><strong>{agent.contact_email || agent.contact_phone}</strong></div>}</> : <div className="agent-contact"><strong>No C&F agent assigned</strong><p>Agent selection arrives with Find C&F Agents.</p></div>}</aside>
      </div>
      <section className="panel timeline-panel"><div className="panel-title"><div><h2>Trade timeline</h2><p>Stages change only when an update is recorded</p></div><div className="page-actions"><span>{done} of {stages.length} completed</span>{canChangeStatus && <button className="secondary" onClick={() => setChangingStatus(true)}>Record status</button>}</div></div>
        <div className="shipment-timeline">{stages.map((stage, index) => {
          const isDone = stage.status === "COMPLETED";
          const className = isDone ? "done" : stage.stage === shipment.timeline.current_stage ? "next" : "";
          const content = <><span>{isDone ? <Icon name="check" size={13}/> : index + 1}</span><strong>{STAGE_LABELS[stage.stage]}</strong><small>{stageCaption(stage)}</small></>;
          return stage.editable_by_importer && !shipment.archived_at
            ? <div role="button" tabIndex={0} className={`${className} stage-button`} key={stage.stage} onClick={() => setEditingStage(stage)} onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); setEditingStage(stage); } }} title="Update this stage">{content}</div>
            : <div className={className} key={stage.stage} title={stage.stage === "DOCUMENTS_REVIEW" ? "Updated by document verification" : stage.stage === "CNF_CLEARANCE" ? "Updated by the C&F clearance workflow" : undefined}>{content}</div>;
        })}</div>
      </section>
      {changingStatus && <StatusModal shipment={shipment} onClose={() => setChangingStatus(false)} onSaved={(updated) => { setChangingStatus(false); void refresh(updated); }}/>}
      {editingStage && <StageModal shipment={shipment} milestone={editingStage} onClose={() => setEditingStage(null)} onSaved={() => { setEditingStage(null); void refresh(); }}/>}
    </>}
    {modal}
  </>;
}
