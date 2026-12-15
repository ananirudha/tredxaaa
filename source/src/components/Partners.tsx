import { useCallback, useEffect, useState } from "react";
import { errorMessage } from "../lib/api";
import { STATIONS } from "../lib/clearance";
import { KIND_LABEL, PARTNER_FIELDS, partnerInitials, partnersApi, type Partner, type PartnerDetail, type PartnerForm, type PartnerKind, type PartnerSuggestion } from "../lib/partners";
import { formatDate } from "../lib/shipments";
import type { Page } from "../types";
import { Icon } from "./Icon";
import { Badge } from "./ui";

const TITLE: Record<PartnerKind, string> = { EXPORTER: "Your exporters", CNF_AGENT: "Your C&F agents" };
const ADD: Record<PartnerKind, string> = { EXPORTER: "Add exporter", CNF_AGENT: "Add C&F agent" };

function usageLine(p: Partner): string {
  const u = p.usage;
  if (!u) return "";
  if (p.kind === "EXPORTER") return u.orders ? `${u.orders} order${u.orders === 1 ? "" : "s"}${u.active_orders ? ` · ${u.active_orders} active` : ""}` : "No orders yet";
  return u.clearances ? `${u.clearances} clearance${u.clearances === 1 ? "" : "s"}${u.open_clearances ? ` · ${u.open_clearances} open` : ""}` : "No clearances yet";
}

/** The company's own saved exporters or C&F agents, with usage from its orders and clearances. */
export function PartnerDirectory({ kind, go }: { kind: PartnerKind; go: (p: Page) => void }) {
  const [items, setItems] = useState<Partner[] | null>(null);
  const [suggestions, setSuggestions] = useState<PartnerSuggestion[]>([]);
  const [showArchived, setShowArchived] = useState(false);
  const [term, setTerm] = useState("");
  const [error, setError] = useState("");
  const [editing, setEditing] = useState<{ partner?: Partner; prefill?: PartnerForm } | null>(null);
  const [openId, setOpenId] = useState("");
  const [detail, setDetail] = useState<PartnerDetail | null>(null);

  const load = useCallback(() => {
    partnersApi.list(kind, showArchived).then((list) => { setItems(list); setError(""); }).catch((e) => setError(errorMessage(e, "Your saved partners could not be loaded.")));
    partnersApi.suggestions(kind).then(setSuggestions).catch(() => setSuggestions([]));
  }, [kind, showArchived]);
  useEffect(load, [load]);

  useEffect(() => {
    if (!openId) { setDetail(null); return; }
    partnersApi.get(openId).then(setDetail).catch(() => setDetail(null));
  }, [openId]);

  const toggleArchive = async (p: Partner) => {
    try {
      await (p.archived_at ? partnersApi.restore(p.id) : partnersApi.archive(p.id));
      load();
    } catch (e) {
      setError(errorMessage(e, "That change could not be saved."));
    }
  };

  const q = term.trim().toLowerCase();
  const visible = (items ?? []).filter((p) => !q || [p.name, p.location, p.country, p.contact_name, p.specialties, p.customs_stations].some((v) => v?.toLowerCase().includes(q)));
  const label = KIND_LABEL[kind];

  return <section className="partner-directory" aria-labelledby={`partners-${kind}`}>
    <div className="partner-head">
      <div><h2 id={`partners-${kind}`}>{TITLE[kind]}</h2><p>Saved by your team. Order and clearance counts come from your own records, matched by name.</p></div>
      <button className="primary" onClick={() => setEditing({})}><Icon name="plus" size={16}/>{ADD[kind]}</button>
    </div>
    {suggestions.length > 0 && <div className="partner-suggestions">
      <span>{kind === "EXPORTER" ? "On your orders but not saved:" : "On your clearances but not saved:"}</span>
      {suggestions.map((s) => <button key={s.name} onClick={() => setEditing({ prefill: Object.fromEntries(Object.entries({ name: s.name, country: s.country, contact_name: s.contact_name, email: s.email, phone: s.phone, license_number: s.license_number, customs_stations: s.customs_stations }).filter(([, v]) => v)) as PartnerForm })}>
        <Icon name="plus" size={13}/>{s.name}<small>{s.times_used}×</small>
      </button>)}
    </div>}
    <div className="partner-tools">
      <div className="partner-search"><Icon name="search" size={15}/><input value={term} onChange={(e) => setTerm(e.target.value)} placeholder={`Search your ${label}s`} aria-label={`Search your ${label}s`}/></div>
      <label className="partner-archived"><input type="checkbox" checked={showArchived} onChange={(e) => setShowArchived(e.target.checked)}/>Show archived</label>
    </div>
    {error && <p className="auth-error" role="alert">{error}</p>}
    {items === null ? <p className="partner-empty">Loading…</p> : visible.length === 0 ? <p className="partner-empty">{items.length === 0 ? `No ${label}s saved yet. Add the ${label}s your company works with to reuse their details on ${kind === "EXPORTER" ? "orders" : "clearances"}.` : "Nothing matches your search."}</p> :
      <div className="partner-list">{visible.map((p) => {
        const open = openId === p.id;
        return <article className={`partner-card ${p.archived_at ? "archived" : ""}`} key={p.id}>
          <div className="partner-main">
            <div className="company-mark">{partnerInitials(p.name)}</div>
            <div className="partner-info">
              <div className="partner-name"><h3>{p.name}</h3>{p.preferred && <Badge tone="green">Preferred</Badge>}{p.archived_at && <Badge tone="slate">Archived</Badge>}</div>
              <p className="partner-meta">{[p.location, p.country, p.kind === "CNF_AGENT" && p.license_number ? `Licence ${p.license_number}` : null].filter(Boolean).join(" · ") || "No location saved"}</p>
              <p className="partner-meta">{[p.contact_name, p.email, p.phone].filter(Boolean).join(" · ") || "No contact details saved"}</p>
              {(p.specialties || p.customs_stations) && <div className="agent-specialties">{[...(p.customs_stations ? p.customs_stations.split(",") : []), ...(p.specialties ? p.specialties.split(",") : [])].map((t) => t.trim()).filter(Boolean).map((t) => <span key={t}>{t}</span>)}</div>}
            </div>
            <div className="partner-usage"><strong>{usageLine(p)}</strong><small>{p.usage?.last_used_at ? `Last ${formatDate(p.usage.last_used_at)}` : `Saved ${formatDate(p.created_at)}`}</small></div>
          </div>
          <div className="partner-actions">
            <button className="secondary" onClick={() => setOpenId(open ? "" : p.id)} aria-expanded={open}>{open ? "Hide history" : "History"}</button>
            {!p.archived_at && <button className="secondary" onClick={() => setEditing({ partner: p })}>Edit</button>}
            <button className="secondary" onClick={() => { void toggleArchive(p); }}>{p.archived_at ? "Restore" : "Archive"}</button>
          </div>
          {open && <div className="partner-history">
            {p.notes && <p className="partner-notes">{p.notes}</p>}
            {detail?.id !== p.id ? <p className="partner-empty">Loading…</p> : detail.history.length === 0 ? <p className="partner-empty">{kind === "EXPORTER" ? "No orders name this exporter yet." : "No clearances name this agent yet."}</p> :
              <ul>{detail.history.map((h) => <li key={h.id}><button onClick={() => go(h.type === "order" ? "Orders" : "Clearance")}><strong>{h.reference}</strong><span>{h.title}</span><Badge tone={h.status === "CANCELLED" ? "slate" : h.status === "IN_PROGRESS" || h.status === "DRAFT" || h.status === "CONFIRMED" ? "blue" : "green"}>{h.status.replace("_", " ").toLowerCase()}</Badge><small>{formatDate(h.at)}</small></button></li>)}</ul>}
          </div>}
        </article>;
      })}</div>}
    {editing && <PartnerModal kind={kind} partner={editing.partner} prefill={editing.prefill} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); load(); }}/>}
  </section>;
}

function PartnerModal({ kind, partner, prefill, onClose, onSaved }: { kind: PartnerKind; partner?: Partner; prefill?: PartnerForm; onClose: () => void; onSaved: () => void }) {
  const [form, setForm] = useState<PartnerForm>(() => {
    if (!partner) return { ...prefill };
    const out: PartnerForm = { preferred: partner.preferred };
    for (const key of PARTNER_FIELDS) if (partner[key]) out[key] = partner[key] ?? "";
    return out;
  });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const set = (key: keyof PartnerForm, value: string | boolean) => setForm((f) => ({ ...f, [key]: value }));
  const agent = kind === "CNF_AGENT";

  const submit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setSaving(true);
    setError("");
    const body: Record<string, unknown> = { preferred: !!form.preferred };
    for (const key of PARTNER_FIELDS) {
      const value = (form[key] ?? "").trim();
      if (key === "country") { if (value) body[key] = value.toUpperCase(); else if (partner) body[key] = null; continue; }
      if (value) body[key] = value;
      else if (partner && key !== "name") body[key] = null;
    }
    try {
      if (partner) await partnersApi.update(partner.id, body);
      else await partnersApi.create({ kind, ...body });
      onSaved();
    } catch (err) {
      setError(errorMessage(err, "The details could not be saved."));
    } finally {
      setSaving(false);
    }
  };

  return <div className="modal-backdrop" onClick={onClose}><form className="modal wide-modal" role="dialog" aria-labelledby="partner-title" onClick={(e) => e.stopPropagation()} onSubmit={submit}>
    <div className="modal-top"><div><span className="kicker">{agent ? "C&F AGENT" : "EXPORTER"}</span><h2 id="partner-title">{partner ? `Edit ${partner.name}` : agent ? "Save a C&F agent" : "Save an exporter"}</h2></div><button type="button" onClick={onClose} aria-label="Close">×</button></div>
    <label>Business name<input value={form.name ?? ""} onChange={(e) => set("name", e.target.value)} placeholder={agent ? "As registered with customs" : "As on their proforma invoice"} maxLength={200} required/></label>
    <div className="form-row"><label>{agent ? "City or port" : "City or region"}<input value={form.location ?? ""} onChange={(e) => set("location", e.target.value)} maxLength={120}/></label><label>Country<input value={form.country ?? ""} onChange={(e) => set("country", e.target.value)} placeholder="Two letters, e.g. BD" maxLength={2}/></label></div>
    <div className="form-row"><label>Contact person<input value={form.contact_name ?? ""} onChange={(e) => set("contact_name", e.target.value)} maxLength={200}/></label><label>Phone<input value={form.phone ?? ""} onChange={(e) => set("phone", e.target.value)} maxLength={40}/></label></div>
    <label>Email<input type="email" value={form.email ?? ""} onChange={(e) => set("email", e.target.value)}/></label>
    {agent && <div className="form-row"><label>Licence number<input value={form.license_number ?? ""} onChange={(e) => set("license_number", e.target.value)} maxLength={80}/></label><label>Customs stations<input value={form.customs_stations ?? ""} onChange={(e) => set("customs_stations", e.target.value)} placeholder={`e.g. ${STATIONS[0]}`} maxLength={200}/></label></div>}
    <label>{agent ? "Cargo or services they handle" : "Products they supply"}<input value={form.specialties ?? ""} onChange={(e) => set("specialties", e.target.value)} placeholder="Separate with commas" maxLength={300}/></label>
    <label>Notes<textarea rows={2} value={form.notes ?? ""} onChange={(e) => set("notes", e.target.value)} maxLength={4000}/></label>
    <label className="check-row"><input type="checkbox" checked={!!form.preferred} onChange={(e) => set("preferred", e.target.checked)}/>Preferred {KIND_LABEL[kind]} (listed first)</label>
    {error && <p className="auth-error" role="alert">{error}</p>}
    <div className="modal-actions"><button type="button" className="secondary" onClick={onClose}>Cancel</button><button className="primary" type="submit" disabled={saving}>{saving ? "Saving..." : partner ? "Save changes" : "Save"}</button></div>
  </form></div>;
}

/** A dropdown that fills a form from one of the company's saved partners. Renders nothing when none are saved. */
export function SavedPartnerSelect({ kind, onPick }: { kind: PartnerKind; onPick: (p: Partner) => void }) {
  const [items, setItems] = useState<Partner[]>([]);
  useEffect(() => { partnersApi.list(kind).then(setItems).catch(() => setItems([])); }, [kind]);
  if (items.length === 0) return null;
  return <label className="saved-partner">Fill from your saved {KIND_LABEL[kind]}s<select value="" onChange={(e) => { const p = items.find((i) => i.id === e.target.value); if (p) onPick(p); }}>
    <option value="">Choose…</option>
    {items.map((p) => <option key={p.id} value={p.id}>{p.name}{p.preferred ? " (preferred)" : ""}</option>)}
  </select></label>;
}
