import { SavedPartnerSelect } from "../components/Partners";
import type { Partner } from "../lib/partners";
import { useCallback, useEffect, useState } from "react";
import { Icon } from "../components/Icon";
import { Badge, PageTitle } from "../components/ui";
import { errorMessage } from "../lib/api";
import { CLEARANCE_STATUS, clearanceApi, formatTaka, STATIONS, type Clearance, type ClearanceCandidate, type ClearanceStep, type StepKey } from "../lib/clearance";
import { formatDate } from "../lib/shipments";
import type { Page } from "../types";

function todayIso() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function stepLine(step: ClearanceStep, waiting: boolean): string {
  const who = step.updated_by_name ? ` · recorded by ${step.updated_by_name}` : "";
  if (step.status === "COMPLETED") return `Completed ${formatDate(step.completed_on)}${who}${step.note ? ` · ${step.note}` : ""}`;
  if (step.status === "NOT_APPLICABLE") return `Not needed${step.note ? ` · ${step.note}` : ""}${who}`;
  if (step.status === "BLOCKED") return `Blocked: ${step.note ?? ""}${who}`;
  return waiting ? "Waiting for the previous step" : "Next step";
}

const DOC_REVIEW_LABEL: Record<string, string> = { COMPLETED: "Ready for submission", IN_PROGRESS: "Checks in progress", BLOCKED: "Blocked", PENDING: "Not started", NOT_APPLICABLE: "Not needed" };

/** Clearance Management for the importer: one clearance per shipment, six steps in order. */
export function ImporterClearance({ go, initialShipmentId }: { go: (p: Page) => void; initialShipmentId?: string }) {
  const [cases, setCases] = useState<Clearance[] | null>(null);
  const [selectedId, setSelectedId] = useState("");
  const [current, setCurrent] = useState<Clearance | null>(null);
  const [starting, setStarting] = useState(false);
  const [editing, setEditing] = useState(false);
  const [stepKey, setStepKey] = useState<StepKey | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback((pick?: string) => {
    clearanceApi.list().then((list) => {
      setCases(list);
      const wanted = pick
        || list.find((c) => initialShipmentId && c.shipment.id === initialShipmentId && c.status !== "CANCELLED")?.id
        || list.find((c) => c.status === "IN_PROGRESS")?.id
        || list[0]?.id
        || "";
      setSelectedId((previous) => pick || previous || wanted);
    }).catch((e) => { setError(errorMessage(e, "Clearances could not be loaded.")); setCases([]); });
  }, [initialShipmentId]);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    if (!selectedId) { setCurrent(null); return; }
    clearanceApi.get(selectedId).then(setCurrent).catch((e) => setError(errorMessage(e, "This clearance could not be loaded.")));
  }, [selectedId]);

  const saved = (c: Clearance) => { setCurrent(c); setStarting(false); setStepKey(null); setEditing(false); setCancelling(false); load(c.id); };

  if (cases === null) return <><PageTitle eyebrow="CLEARANCE" title="Customs clearance management" sub="Loading your clearances…"/></>;

  const c = current;
  const steps = c?.steps ?? [];
  const percent = c && c.applicable_steps ? Math.round(c.completed_steps / c.applicable_steps * 100) : 0;
  const open = c?.status === "IN_PROGRESS";
  const statusBadge = c ? <Badge tone={c.blocked && open ? "red" : CLEARANCE_STATUS[c.status].tone}>{c.blocked && open ? "Blocked" : CLEARANCE_STATUS[c.status].label}</Badge> : undefined;

  return <>
    <PageTitle eyebrow={c ? `CLEARANCE ${c.reference}` : "CLEARANCE"} title="Customs clearance management" sub={c ? `Coordinate tasks, documents, and updates with ${c.agent_name}.` : "Track customs clearance of your shipments with your C&F agent."} action={statusBadge}/>
    <div className="clearance-bar">
      {cases.length > 0 && <label>Clearance<select value={selectedId} onChange={(e) => setSelectedId(e.target.value)}>{cases.map((item) => <option key={item.id} value={item.id}>{item.reference} · {item.shipment.reference} {item.shipment.title} ({CLEARANCE_STATUS[item.status].label.toLowerCase()})</option>)}</select></label>}
      <button className="primary" onClick={() => setStarting(true)}><Icon name="file" size={15}/>Start clearance</button>
    </div>
    {error && <p className="auth-error" role="alert">{error}</p>}
    {!c ? <section className="panel panel-empty-state"><h2>No clearances yet</h2><p>Start a clearance when you hand a shipment to your C&F agent. You'll record each customs step here as your agent reports it, and the shipment's timeline follows along.</p></section>
      : <div className="clearance-grid"><section className="panel task-panel">
        <div className="panel-title"><div><h2>Clearance checklist</h2><p>{c.completed_steps} of {c.applicable_steps} tasks completed</p></div><strong>{percent}%</strong></div>
        <div className="progress"><i style={{ width: `${percent}%` }}/></div>
        {steps.map((step, i) => {
          const done = step.status === "COMPLETED" || step.status === "NOT_APPLICABLE";
          const waiting = steps.slice(0, i).some((s) => s.status !== "COMPLETED" && s.status !== "NOT_APPLICABLE");
          return <button type="button" className={`task ${done ? "checked" : ""} ${step.status === "BLOCKED" ? "blocked" : ""}`} key={step.key} disabled={!open} onClick={() => setStepKey(step.key)}>
            <span>{done && <Icon name="check" size={14}/>}</span>
            <div><strong>{step.label}</strong><p>{stepLine(step, waiting)}</p></div>
            <em className="task-badge">{step.status === "BLOCKED" ? <Badge tone="red">Blocked</Badge> : open && c.next_step === step.key ? <Badge tone="amber">Action needed</Badge> : step.status === "NOT_APPLICABLE" ? <Badge tone="gray">Not needed</Badge> : null}</em>
          </button>;
        })}
        <p className="modal-note">C&F agents aren't on Tradexa yet, so your team records each step as your agent reports it. Only the account owner can record the customs release, which completes C&F clearance on the shipment's timeline. Passing document checks never does.</p>
        {open && <div className="row-actions"><button className="secondary" onClick={() => setEditing(true)}>Edit agent & details</button><button className="secondary" onClick={() => setCancelling(true)}>Cancel clearance</button></div>}
        {c.status === "CANCELLED" && <p className="modal-note">Cancelled: {c.cancel_reason}</p>}
      </section>
      <aside className="panel clearance-side"><h2>Transaction details</h2><dl>
        <div><dt>Shipment</dt><dd>{c.shipment.reference}</dd></div>
        <div><dt>Product</dt><dd>{c.shipment.title}{c.shipment.hs_code ? ` · HS ${c.shipment.hs_code}` : ""}</dd></div>
        <div><dt>Port</dt><dd>{c.shipment.port_of_discharge || "Not set"}</dd></div>
        <div><dt>Customs station</dt><dd>{c.customs_station || "Not set"}</dd></div>
        <div><dt>C&F agent</dt><dd>{c.agent_name}{c.agent_license_number ? ` · Licence ${c.agent_license_number}` : ""}</dd></div>
        <div><dt>Bill of Entry</dt><dd>{c.bill_of_entry_number ? `${c.bill_of_entry_number} · ${formatDate(c.bill_of_entry_date)}` : "Not lodged"}</dd></div>
        <div><dt>Assessed duty & taxes</dt><dd>{formatTaka(c.assessed_duty)}</dd></div>
        {c.duty_paid_on && <div><dt>Duty paid</dt><dd>{formatDate(c.duty_paid_on)}{c.duty_payment_reference ? ` · ${c.duty_payment_reference}` : ""}</dd></div>}
        <div><dt>Release order</dt><dd>{c.release_order_number ? `${c.release_order_number} · ${formatDate(c.released_on)}` : "Not issued"}</dd></div>
      </dl>
      {c.documents && <div className={`document-health ${c.documents.documents_review === "COMPLETED" ? "" : "warn"}`}><Icon name="shield"/><div><span>Document health · {c.documents.readiness_percent}% ready</span><strong>{c.documents.open_mismatches ? `${c.documents.open_mismatches} open mismatch${c.documents.open_mismatches === 1 ? "" : "es"}` : DOC_REVIEW_LABEL[c.documents.documents_review] ?? c.documents.documents_review}</strong></div><Badge tone={c.documents.documents_review === "COMPLETED" ? "green" : "amber"}>{c.documents.documents_review === "COMPLETED" ? "Verified" : "Check"}</Badge></div>}
      {c.agent_email
        ? <a className="primary full" href={`mailto:${c.agent_email}?subject=${encodeURIComponent(`Clearance ${c.reference} · ${c.shipment.reference}`)}`}><Icon name="chat" size={16}/>Email {c.agent_contact_name || "your agent"}</a>
        : <button className="primary full" onClick={() => go("Documents")}><Icon name="file" size={16}/>Open documents</button>}
      </aside></div>}
    {starting && <StartModal onClose={() => setStarting(false)} onSaved={saved} initialShipmentId={initialShipmentId}/>}
    {editing && c && <DetailsModal clearance={c} onClose={() => setEditing(false)} onSaved={saved}/>}
    {stepKey && c && <StepModal clearance={c} stepKey={stepKey} onClose={() => setStepKey(null)} onSaved={saved}/>}
    {cancelling && c && <CancelModal clearance={c} onClose={() => setCancelling(false)} onSaved={saved}/>}
  </>;
}

type AgentForm = { agent_name?: string; agent_contact_name?: string; agent_email?: string; agent_phone?: string; agent_license_number?: string; customs_station?: string; notes?: string };

function AgentFields({ form, set }: { form: AgentForm; set: (key: keyof AgentForm, value: string) => void }) {
  const pick = (p: Partner) => {
    set("agent_name", p.name);
    if (p.contact_name) set("agent_contact_name", p.contact_name);
    if (p.email) set("agent_email", p.email);
    if (p.phone) set("agent_phone", p.phone);
    if (p.license_number) set("agent_license_number", p.license_number);
    const station = p.customs_stations?.split(",")[0]?.trim();
    if (station) set("customs_station", station);
  };
  return <>
    <SavedPartnerSelect kind="CNF_AGENT" onPick={pick}/>
    <label>C&F agent<input value={form.agent_name ?? ""} onChange={(e) => set("agent_name", e.target.value)} placeholder="Your agent's business name" maxLength={200} required/></label>
    <div className="form-row"><label>Contact person<input value={form.agent_contact_name ?? ""} onChange={(e) => set("agent_contact_name", e.target.value)} maxLength={200}/></label><label>Licence number<input value={form.agent_license_number ?? ""} onChange={(e) => set("agent_license_number", e.target.value)} maxLength={80}/></label></div>
    <div className="form-row"><label>Email<input type="email" value={form.agent_email ?? ""} onChange={(e) => set("agent_email", e.target.value)}/></label><label>Phone<input value={form.agent_phone ?? ""} onChange={(e) => set("agent_phone", e.target.value)} maxLength={40}/></label></div>
    <label>Customs station<select value={form.customs_station ?? ""} onChange={(e) => set("customs_station", e.target.value)}><option value="">Not set</option>{[...new Set([...(form.customs_station ? [form.customs_station] : []), ...STATIONS])].map((s) => <option key={s}>{s}</option>)}</select></label>
    <label>Notes<textarea rows={2} value={form.notes ?? ""} onChange={(e) => set("notes", e.target.value)} maxLength={4000}/></label>
  </>;
}

function payload(form: AgentForm, keepEmpty: boolean) {
  const out: Record<string, string | null> = {};
  for (const [key, raw] of Object.entries(form)) {
    const value = (raw ?? "").trim();
    if (value) out[key] = value;
    else if (keepEmpty && key !== "agent_name") out[key] = null;
  }
  return out;
}

function useSaving() {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const run = async (action: () => Promise<void>, fallback: string) => {
    setSaving(true);
    setError("");
    try { await action(); } catch (e) { setError(errorMessage(e, fallback)); } finally { setSaving(false); }
  };
  return { saving, error, run };
}

function StartModal({ onClose, onSaved, initialShipmentId }: { onClose: () => void; onSaved: (c: Clearance) => void; initialShipmentId?: string }) {
  const [candidates, setCandidates] = useState<ClearanceCandidate[] | null>(null);
  const [shipmentId, setShipmentId] = useState("");
  const [form, setForm] = useState<AgentForm>({ customs_station: STATIONS[0] });
  const { saving, error, run } = useSaving();
  useEffect(() => {
    clearanceApi.candidates().then((list) => {
      setCandidates(list);
      const first = list.find((s) => s.id === initialShipmentId) ?? list[0];
      if (first) { setShipmentId(first.id); if (first.agent_name) setForm((f) => ({ ...f, agent_name: first.agent_name ?? "" })); }
    }).catch(() => setCandidates([]));
  }, [initialShipmentId]);
  const set = (key: keyof AgentForm, value: string) => setForm((f) => ({ ...f, [key]: value }));
  return <div className="modal-backdrop" onClick={onClose}><form className="modal wide-modal" role="dialog" aria-labelledby="clr-start" onClick={(e) => e.stopPropagation()} onSubmit={(e) => { e.preventDefault(); void run(async () => onSaved(await clearanceApi.create({ shipment_id: shipmentId, ...payload(form, false) })), "The clearance could not be started."); }}>
    <div className="modal-top"><div><span className="kicker">NEW CLEARANCE</span><h2 id="clr-start">Start customs clearance</h2></div><button type="button" onClick={onClose} aria-label="Close">×</button></div>
    {candidates === null ? <p className="modal-note">Loading shipments…</p> : candidates.length === 0 ? <p className="modal-note">Every active shipment already has a clearance. Create a shipment first, or open an existing clearance.</p> : <>
      <label>Shipment<select value={shipmentId} onChange={(e) => setShipmentId(e.target.value)}>{candidates.map((s) => <option key={s.id} value={s.id}>{s.reference} · {s.title}</option>)}</select></label>
      <AgentFields form={form} set={set}/>
      <p className="modal-note">This sets C&F clearance to "in progress" on the shipment's timeline and adds the agent to the shipment.</p>
    </>}
    {error && <p className="auth-error" role="alert">{error}</p>}
    <div className="modal-actions"><button type="button" className="secondary" onClick={onClose}>Cancel</button><button className="primary" type="submit" disabled={saving || !shipmentId}>{saving ? "Starting..." : "Start clearance"}</button></div>
  </form></div>;
}

function DetailsModal({ clearance, onClose, onSaved }: { clearance: Clearance; onClose: () => void; onSaved: (c: Clearance) => void }) {
  const [form, setForm] = useState<AgentForm>(() => {
    const out: AgentForm = {};
    for (const key of ["agent_name", "agent_contact_name", "agent_email", "agent_phone", "agent_license_number", "customs_station", "notes"] as (keyof AgentForm)[]) {
      const value = clearance[key];
      if (value) out[key] = value;
    }
    return out;
  });
  const { saving, error, run } = useSaving();
  const set = (key: keyof AgentForm, value: string) => setForm((f) => ({ ...f, [key]: value }));
  return <div className="modal-backdrop" onClick={onClose}><form className="modal wide-modal" role="dialog" aria-labelledby="clr-edit" onClick={(e) => e.stopPropagation()} onSubmit={(e) => { e.preventDefault(); void run(async () => onSaved(await clearanceApi.update(clearance.id, payload(form, true))), "The changes could not be saved."); }}>
    <div className="modal-top"><div><span className="kicker">{clearance.reference}</span><h2 id="clr-edit">Agent & clearance details</h2></div><button type="button" onClick={onClose} aria-label="Close">×</button></div>
    <AgentFields form={form} set={set}/>
    {error && <p className="auth-error" role="alert">{error}</p>}
    <div className="modal-actions"><button type="button" className="secondary" onClick={onClose}>Cancel</button><button className="primary" type="submit" disabled={saving}>{saving ? "Saving..." : "Save changes"}</button></div>
  </form></div>;
}

type Action = "COMPLETED" | "NOT_APPLICABLE" | "BLOCKED" | "PENDING";

function StepModal({ clearance, stepKey, onClose, onSaved }: { clearance: Clearance; stepKey: StepKey; onClose: () => void; onSaved: (c: Clearance) => void }) {
  const step = clearance.steps.find((s) => s.key === stepKey)!;
  const done = step.status === "COMPLETED" || step.status === "NOT_APPLICABLE";
  const actions: { value: Action; label: string }[] = done
    ? [{ value: "PENDING", label: "Reopen this step" }]
    : [
      { value: "COMPLETED", label: "Mark as done" },
      ...(stepKey === "PHYSICAL_INSPECTION" ? [{ value: "NOT_APPLICABLE" as Action, label: "No inspection ordered" }] : []),
      { value: "BLOCKED", label: step.status === "BLOCKED" ? "Still blocked (update the reason)" : "Mark as blocked" },
      ...(step.status === "BLOCKED" ? [{ value: "PENDING" as Action, label: "No longer blocked" }] : []),
    ];
  const [action, setAction] = useState<Action>(actions[0].value);
  const [note, setNote] = useState("");
  const [date, setDate] = useState(todayIso());
  const [fields, setFields] = useState<Record<string, string>>({
    bill_of_entry_number: clearance.bill_of_entry_number ?? "",
    assessed_duty: clearance.assessed_duty ?? "",
    duty_payment_reference: clearance.duty_payment_reference ?? "",
    release_order_number: "",
  });
  const { saving, error, run } = useSaving();
  const set = (key: string, value: string) => setFields((f) => ({ ...f, [key]: value }));
  const releaseBlocked = stepKey === "RELEASE_ORDER_ISSUED" && action === "COMPLETED" && !clearance.can_release;
  const docsOpen = stepKey === "DOCUMENTS_REVIEWED" && action === "COMPLETED" && clearance.documents && clearance.documents.documents_review !== "COMPLETED";

  const submit = () => run(async () => {
    const body: Record<string, unknown> = { status: action, note: note.trim() || null };
    if (action === "COMPLETED") {
      body.completed_on = date;
      if (stepKey === "BILL_OF_ENTRY_SUBMITTED") { body.bill_of_entry_number = fields.bill_of_entry_number.trim() || null; body.bill_of_entry_date = date; }
      if (stepKey === "ASSESSMENT_RECEIVED") body.assessed_duty = fields.assessed_duty.trim() || null;
      if (stepKey === "DUTY_PAID") body.duty_payment_reference = fields.duty_payment_reference.trim() || null;
      if (stepKey === "RELEASE_ORDER_ISSUED") body.release_order_number = fields.release_order_number.trim() || null;
    }
    onSaved(await clearanceApi.step(clearance.id, stepKey, body));
  }, "The step could not be saved.");

  return <div className="modal-backdrop" onClick={onClose}><form className="modal" role="dialog" aria-labelledby="clr-step" onClick={(e) => e.stopPropagation()} onSubmit={(e) => { e.preventDefault(); void submit(); }}>
    <div className="modal-top"><div><span className="kicker">{clearance.reference} · STEP {step.position + 1} OF 6</span><h2 id="clr-step">{step.label}</h2></div><button type="button" onClick={onClose} aria-label="Close">×</button></div>
    <label>Update<select value={action} onChange={(e) => setAction(e.target.value as Action)}>{actions.map((a) => <option key={a.value} value={a.value}>{a.label}</option>)}</select></label>
    {action === "COMPLETED" && <>
      {stepKey === "BILL_OF_ENTRY_SUBMITTED" && <label>Bill of Entry number<input value={fields.bill_of_entry_number} onChange={(e) => set("bill_of_entry_number", e.target.value)} placeholder="As shown in ASYCUDA World" maxLength={80} required/></label>}
      {stepKey === "ASSESSMENT_RECEIVED" && <label>Duty & taxes assessed (BDT)<input type="number" min="0" step="0.01" value={fields.assessed_duty} onChange={(e) => set("assessed_duty", e.target.value)} required/></label>}
      {stepKey === "DUTY_PAID" && <label>Payment reference (optional)<input value={fields.duty_payment_reference} onChange={(e) => set("duty_payment_reference", e.target.value)} maxLength={80}/></label>}
      {stepKey === "RELEASE_ORDER_ISSUED" && <label>Release order number<input value={fields.release_order_number} onChange={(e) => set("release_order_number", e.target.value)} maxLength={80} required/></label>}
      <label>Date<input type="date" value={date} max={todayIso()} onChange={(e) => setDate(e.target.value)} required/></label>
    </>}
    {docsOpen && <p className="modal-note">Tradexa's document checks aren't complete for this shipment ({clearance.documents!.open_mismatches} open mismatches, {clearance.documents!.missing} documents missing). Add a note on what your agent reviewed.</p>}
    {releaseBlocked && <p className="modal-note">Only the account owner can record the customs release. Ask them to record it.</p>}
    <label>Note{action === "BLOCKED" || docsOpen || (action === "PENDING" && done) ? "" : " (optional)"}<textarea rows={2} value={note} onChange={(e) => setNote(e.target.value)} maxLength={2000} required={action === "BLOCKED" || Boolean(docsOpen) || (action === "PENDING" && done)} placeholder={action === "BLOCKED" ? (step.status === "BLOCKED" ? `Now: ${step.note ?? ""}` : "What is this step waiting for?") : ""}/></label>
    {error && <p className="auth-error" role="alert">{error}</p>}
    <div className="modal-actions"><button type="button" className="secondary" onClick={onClose}>Cancel</button><button className="primary" type="submit" disabled={saving || releaseBlocked}>{saving ? "Saving..." : "Save"}</button></div>
  </form></div>;
}

function CancelModal({ clearance, onClose, onSaved }: { clearance: Clearance; onClose: () => void; onSaved: (c: Clearance) => void }) {
  const [reason, setReason] = useState("");
  const { saving, error, run } = useSaving();
  return <div className="modal-backdrop" onClick={onClose}><form className="modal" role="dialog" aria-labelledby="clr-cancel" onClick={(e) => e.stopPropagation()} onSubmit={(e) => { e.preventDefault(); void run(async () => onSaved(await clearanceApi.cancel(clearance.id, reason.trim())), "The clearance could not be cancelled."); }}>
    <div className="modal-top"><div><span className="kicker">{clearance.reference}</span><h2 id="clr-cancel">Cancel this clearance?</h2></div><button type="button" onClick={onClose} aria-label="Close">×</button></div>
    <p className="modal-note">C&F clearance on the shipment's timeline goes back to pending. You can start a new clearance for the shipment afterwards, for example with another agent.</p>
    <label>Reason<input value={reason} onChange={(e) => setReason(e.target.value)} maxLength={300} required/></label>
    {error && <p className="auth-error" role="alert">{error}</p>}
    <div className="modal-actions"><button type="button" className="secondary" onClick={onClose}>Keep it</button><button className="primary" type="submit" disabled={saving}>{saving ? "Cancelling..." : "Cancel clearance"}</button></div>
  </form></div>;
}
