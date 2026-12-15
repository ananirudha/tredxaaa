import { useState } from "react";
import { errorMessage } from "../lib/api";
import { SavedPartnerSelect } from "./Partners";
import { clean, CURRENCIES, ordersApi, requestsApi, UNITS, type ImportRequest, type Order, type OrderForm, type RequestForm } from "../lib/orders";

export const PORTS = ["Chattogram Port, Bangladesh", "Mongla Port, Bangladesh", "Dhaka ICD, Bangladesh", "Payra Port, Bangladesh"];
const INCOTERMS = ["", "EXW", "FCA", "FAS", "FOB", "CFR", "CIF", "CPT", "CIP", "DAP", "DPU", "DDP"];

function fromRecord<T extends Record<string, unknown>>(record: T | null | undefined, keys: string[]): Record<string, string> {
  const out: Record<string, string> = {};
  for (const key of keys) {
    const value = record?.[key];
    if (value !== null && value !== undefined) out[key] = String(value);
  }
  return out;
}

const REQUEST_KEYS = ["title", "product_description", "hs_code", "quantity", "quantity_unit", "target_price_note", "preferred_origin_country", "incoterms", "port_of_discharge", "target_delivery_date", "notes"];

/** Create or edit an import request. With `existing`, saves changes; otherwise creates (draft or open). */
export function RequestModal({ existing, onClose, onSaved }: { existing?: ImportRequest; onClose: () => void; onSaved: (request: ImportRequest) => void }) {
  const [form, setForm] = useState<RequestForm>(existing ? fromRecord(existing, REQUEST_KEYS) : { port_of_discharge: PORTS[0] });
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const set = (key: keyof RequestForm, value: string) => setForm((current) => ({ ...current, [key]: value }));

  const save = async (open: boolean) => {
    setSaving(true);
    setError("");
    try {
      onSaved(existing
        ? await requestsApi.update(existing.id, clean(form, true))
        : await requestsApi.create({ ...clean(form), open }));
    } catch (saveError) {
      setError(errorMessage(saveError, "The request could not be saved."));
    } finally {
      setSaving(false);
    }
  };

  return <div className="modal-backdrop" onClick={onClose}><form className="modal wide-modal" role="dialog" aria-labelledby="request-title" onClick={(e) => e.stopPropagation()} onSubmit={(e) => { e.preventDefault(); void save(true); }}>
    <div className="modal-top"><div><span className="kicker">{existing ? existing.reference : "NEW REQUEST"}</span><h2 id="request-title">{existing ? "Edit import request" : "Create an import request"}</h2></div><button type="button" onClick={onClose} aria-label="Close">×</button></div>
    <label>Product<input value={form.title ?? ""} onChange={(e) => set("title", e.target.value)} placeholder="e.g. Raw cotton" maxLength={200} required/></label>
    <div className="form-row"><label>HS code<input value={form.hs_code ?? ""} onChange={(e) => set("hs_code", e.target.value)} placeholder="e.g. 5201.00"/></label><label>Preferred origin<input value={form.preferred_origin_country ?? ""} onChange={(e) => set("preferred_origin_country", e.target.value)} placeholder="Two letters, e.g. IN" maxLength={2}/></label></div>
    <div className="form-row"><label>Quantity<input type="number" min="0" step="any" value={form.quantity ?? ""} onChange={(e) => set("quantity", e.target.value)} placeholder="e.g. 100"/></label><label>Unit<select value={form.quantity_unit ?? ""} onChange={(e) => set("quantity_unit", e.target.value)}>{UNITS.map((u) => <option key={u} value={u}>{u || "Not set"}</option>)}</select></label></div>
    <div className="form-row"><label>Destination port<select value={form.port_of_discharge ?? ""} onChange={(e) => set("port_of_discharge", e.target.value)}>{[...new Set([...(form.port_of_discharge ? [form.port_of_discharge] : []), ...PORTS])].map((p) => <option key={p}>{p}</option>)}</select></label><label>Target delivery<input type="date" value={form.target_delivery_date ?? ""} onChange={(e) => set("target_delivery_date", e.target.value)}/></label></div>
    <div className="form-row"><label>Incoterms<select value={form.incoterms ?? ""} onChange={(e) => set("incoterms", e.target.value)}>{INCOTERMS.map((t) => <option key={t} value={t}>{t || "Not set"}</option>)}</select></label><label>Target price (note)<input value={form.target_price_note ?? ""} onChange={(e) => set("target_price_note", e.target.value)} placeholder="e.g. Around USD 1.80/kg CIF" maxLength={200}/></label></div>
    <label>Notes<textarea rows={2} value={form.notes ?? ""} onChange={(e) => set("notes", e.target.value)} maxLength={4000} placeholder="Quality, certifications, packing…"/></label>
    <p className="modal-note">Exporters can't see import requests yet, so for now this is your own record of what you're looking for. You can turn it into an order once you agree terms with an exporter.</p>
    {error && <p className="auth-error" role="alert">{error}</p>}
    <div className="modal-actions"><button type="button" className="secondary" onClick={onClose}>Cancel</button>
      {!existing && <button type="button" className="secondary" disabled={saving} onClick={() => { void save(false); }}>Save draft</button>}
      <button className="primary" type="submit" disabled={saving}>{saving ? "Saving..." : existing ? "Save changes" : "Open request"}</button></div>
  </form></div>;
}

const ORDER_KEYS = ["title", "hs_code", "exporter_name", "exporter_country", "exporter_contact_email", "quantity", "quantity_unit", "total_amount", "currency", "incoterms", "payment_terms", "proforma_number", "port_of_loading", "port_of_discharge", "order_date", "notes"];

/** Create (optionally from a request) or edit an order. */
export function OrderModal({ existing, fromRequest, onClose, onSaved }: { existing?: Order; fromRequest?: ImportRequest; onClose: () => void; onSaved: (order: Order) => void }) {
  const [form, setForm] = useState<OrderForm>(() => {
    if (existing) return fromRecord(existing, ORDER_KEYS);
    const base: OrderForm = { currency: "USD", port_of_discharge: PORTS[0] };
    if (fromRequest) Object.assign(base, fromRecord(fromRequest, ["title", "hs_code", "quantity", "quantity_unit", "incoterms", "port_of_discharge"]), fromRequest.preferred_origin_country ? { exporter_country: fromRequest.preferred_origin_country } : {});
    return base;
  });
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const set = (key: keyof OrderForm, value: string) => setForm((current) => ({ ...current, [key]: value }));

  const submit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSaving(true);
    setError("");
    const body = clean(form, !!existing);
    if (!body.total_amount) body.currency = existing ? body.currency ?? null : null;
    try {
      onSaved(existing ? await ordersApi.update(existing.id, body) : await ordersApi.create({ ...Object.fromEntries(Object.entries(body).filter(([, v]) => v !== null)), ...(fromRequest ? { import_request_id: fromRequest.id } : {}) }));
    } catch (saveError) {
      setError(errorMessage(saveError, "The order could not be saved."));
    } finally {
      setSaving(false);
    }
  };

  return <div className="modal-backdrop" onClick={onClose}><form className="modal wide-modal" role="dialog" aria-labelledby="order-title" onClick={(e) => e.stopPropagation()} onSubmit={submit}>
    <div className="modal-top"><div><span className="kicker">{existing ? existing.reference : fromRequest ? `FROM ${fromRequest.reference}` : "NEW ORDER"}</span><h2 id="order-title">{existing ? "Edit order" : "Draft an order"}</h2></div><button type="button" onClick={onClose} aria-label="Close">×</button></div>
    <label>Product<input value={form.title ?? ""} onChange={(e) => set("title", e.target.value)} maxLength={200} required/></label>
    <SavedPartnerSelect kind="EXPORTER" onPick={(p) => setForm((f) => ({ ...f, exporter_name: p.name, ...(p.country ? { exporter_country: p.country } : {}), ...(p.email ? { exporter_contact_email: p.email } : {}) }))}/>
    <div className="form-row"><label>Exporter name<input value={form.exporter_name ?? ""} onChange={(e) => set("exporter_name", e.target.value)} placeholder="As on the proforma invoice" maxLength={200}/></label><label>Exporter country<input value={form.exporter_country ?? ""} onChange={(e) => set("exporter_country", e.target.value)} placeholder="Two letters" maxLength={2}/></label></div>
    <div className="form-row"><label>Exporter email<input type="email" value={form.exporter_contact_email ?? ""} onChange={(e) => set("exporter_contact_email", e.target.value)} placeholder="Optional"/></label><label>Proforma invoice no.<input value={form.proforma_number ?? ""} onChange={(e) => set("proforma_number", e.target.value)} maxLength={80}/></label></div>
    <div className="form-row"><label>Quantity<input type="number" min="0" step="any" value={form.quantity ?? ""} onChange={(e) => set("quantity", e.target.value)}/></label><label>Unit<select value={form.quantity_unit ?? ""} onChange={(e) => set("quantity_unit", e.target.value)}>{UNITS.map((u) => <option key={u} value={u}>{u || "Not set"}</option>)}</select></label></div>
    <div className="form-row"><label>Order value<input type="number" min="0" step="0.01" value={form.total_amount ?? ""} onChange={(e) => set("total_amount", e.target.value)}/></label><label>Currency<select value={form.currency ?? "USD"} onChange={(e) => set("currency", e.target.value)}>{CURRENCIES.map((c) => <option key={c}>{c}</option>)}</select></label></div>
    <div className="form-row"><label>Incoterms<select value={form.incoterms ?? ""} onChange={(e) => set("incoterms", e.target.value)}>{INCOTERMS.map((t) => <option key={t} value={t}>{t || "Not set"}</option>)}</select></label><label>Payment terms<input value={form.payment_terms ?? ""} onChange={(e) => set("payment_terms", e.target.value)} placeholder="e.g. LC at sight" maxLength={200}/></label></div>
    <div className="form-row"><label>Port of loading<input value={form.port_of_loading ?? ""} onChange={(e) => set("port_of_loading", e.target.value)} placeholder="If known"/></label><label>Destination port<select value={form.port_of_discharge ?? ""} onChange={(e) => set("port_of_discharge", e.target.value)}>{[...new Set([...(form.port_of_discharge ? [form.port_of_discharge] : []), ...PORTS])].map((p) => <option key={p}>{p}</option>)}</select></label></div>
    <div className="form-row"><label>Order date<input type="date" value={form.order_date ?? ""} onChange={(e) => set("order_date", e.target.value)}/></label><label>HS code<input value={form.hs_code ?? ""} onChange={(e) => set("hs_code", e.target.value)}/></label></div>
    <label>Notes<textarea rows={2} value={form.notes ?? ""} onChange={(e) => set("notes", e.target.value)} maxLength={4000}/></label>
    {error && <p className="auth-error" role="alert">{error}</p>}
    <div className="modal-actions"><button type="button" className="secondary" onClick={onClose}>Cancel</button><button className="primary" type="submit" disabled={saving}>{saving ? "Saving..." : existing ? "Save changes" : "Save draft order"}</button></div>
  </form></div>;
}
