import { useCallback, useEffect, useState } from "react";
import { Icon } from "../components/Icon";
import { OrderModal } from "../components/TradeForms";
import { Badge, PageTitle } from "../components/ui";
import { errorMessage } from "../lib/api";
import { formatAmount, formatQuantity, ORDER_STATUS, ordersApi, type Order, type OrderStatus } from "../lib/orders";
import { formatDate } from "../lib/shipments";
import type { Page } from "../types";

const FILTERS: ("ALL" | OrderStatus)[] = ["ALL", "DRAFT", "CONFIRMED", "COMPLETED", "CANCELLED"];

export function ImporterOrders({ go }: { go: (p: Page) => void }) {
  const [items, setItems] = useState<Order[] | null>(null);
  const [filter, setFilter] = useState<(typeof FILTERS)[number]>("ALL");
  const [search, setSearch] = useState("");
  const [openId, setOpenId] = useState("");
  const [editing, setEditing] = useState<Order | null | "new">(null);
  const [confirming, setConfirming] = useState("");
  const [withShipment, setWithShipment] = useState(true);
  const [eta, setEta] = useState("");
  const [cancelling, setCancelling] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(() => {
    ordersApi.list().then(setItems).catch((e) => { setError(errorMessage(e, "Orders could not be loaded.")); setItems([]); });
  }, []);
  useEffect(() => { load(); }, [load]);

  const run = async (action: () => Promise<unknown>) => {
    setBusy(true);
    setError("");
    try {
      await action();
      setConfirming("");
      setCancelling("");
      load();
    } catch (actionError) {
      setError(errorMessage(actionError, "That could not be saved."));
    } finally {
      setBusy(false);
    }
  };

  const term = search.trim().toLowerCase();
  const visible = (items ?? []).filter((o) => (filter === "ALL" || o.status === filter) && (!term || [o.reference, o.title, o.exporter_name, o.proforma_number].some((v) => v?.toLowerCase().includes(term))));
  return <>
    <PageTitle eyebrow="IMPORTER" title="Orders" sub="Orders you have agreed with exporters. Confirming an order creates the shipment that tracks it." action={<button className="primary" onClick={() => setEditing("new")}><Icon name="plus" size={16}/>New order</button>}/>
    {error && <p className="auth-error page-error" role="alert">{error}</p>}
    <section className="panel orders-panel">
      <div className="table-tools"><div className="small-search"><Icon name="search"/><input placeholder="Search by order, product, exporter" value={search} onChange={(e) => setSearch(e.target.value)}/></div>
        <select aria-label="Filter by status" value={filter} onChange={(e) => setFilter(e.target.value as typeof filter)}>{FILTERS.map((f) => <option key={f} value={f}>{f === "ALL" ? "All statuses" : ORDER_STATUS[f][0]}</option>)}</select></div>
      <div className="trade-table">
        <div className="tr th"><span>REFERENCE</span><span>PRODUCT / EXPORTER</span><span>VALUE</span><span>STATUS</span><span>UPDATED</span><span/></div>
        {items === null && <p className="panel-empty table-empty">Loading…</p>}
        {items !== null && !visible.length && <div className="empty-state"><Icon name="box" size={24}/><h2>{items.length ? "No orders match" : "No orders yet"}</h2><p>{items.length ? "Try another filter." : "Draft an order when you have agreed terms with an exporter, or create one from an import request."}</p></div>}
        {visible.map((o) => {
          const [label, tone] = ORDER_STATUS[o.status];
          const expanded = openId === o.id;
          const active = o.status === "DRAFT" || o.status === "CONFIRMED";
          return <div key={o.id} className={`tr-group ${expanded ? "open" : ""}`}>
            <button className="tr" onClick={() => setOpenId(expanded ? "" : o.id)} aria-expanded={expanded}><strong>{o.reference}</strong><span>{o.title}{o.exporter_name ? ` · ${o.exporter_name}` : ""}</span><strong>{formatAmount(o.total_amount, o.currency)}</strong><Badge tone={tone}>{label}</Badge><span>{formatDate(o.updated_at)}</span><Icon name="arrow" size={13}/></button>
            {expanded && <div className="row-detail">
              <dl className="review-fields">
                {o.import_request_reference && <div><dt>From request</dt><dd>{o.import_request_reference}</dd></div>}
                {o.quantity && <div><dt>Quantity</dt><dd>{formatQuantity(o.quantity, o.quantity_unit)}</dd></div>}
                {o.exporter_country && <div><dt>Exporter country</dt><dd>{o.exporter_country}</dd></div>}
                {o.exporter_contact_email && <div><dt>Exporter email</dt><dd>{o.exporter_contact_email}</dd></div>}
                {o.proforma_number && <div><dt>Proforma invoice</dt><dd>{o.proforma_number}</dd></div>}
                {o.incoterms && <div><dt>Incoterms</dt><dd>{o.incoterms}</dd></div>}
                {o.payment_terms && <div><dt>Payment terms</dt><dd>{o.payment_terms}</dd></div>}
                {(o.port_of_loading || o.port_of_discharge) && <div><dt>Route</dt><dd>{[o.port_of_loading, o.port_of_discharge].filter(Boolean).join(" → ")}</dd></div>}
                {o.order_date && <div><dt>Order date</dt><dd>{formatDate(o.order_date)}</dd></div>}
                {o.hs_code && <div><dt>HS code</dt><dd>{o.hs_code}</dd></div>}
                {o.notes && <div><dt>Notes</dt><dd>{o.notes}</dd></div>}
                {o.cancel_reason && <div><dt>Cancelled because</dt><dd>{o.cancel_reason}</dd></div>}
              </dl>
              {confirming === o.id
                ? <form className="remove-confirm" onSubmit={(e) => { e.preventDefault(); void run(() => ordersApi.confirm(o.id, withShipment, eta)); }}>
                  <p>Confirm this order with {o.exporter_name || "the exporter"}?</p>
                  <label className="consent-check"><input type="checkbox" checked={withShipment} onChange={(e) => setWithShipment(e.target.checked)}/><span>Also create the shipment to track it (request, exporter and order stages are marked done)</span></label>
                  {withShipment && <label>Estimated arrival (optional)<input type="date" value={eta} onChange={(e) => setEta(e.target.value)}/></label>}
                  <div><button type="button" className="secondary" onClick={() => setConfirming("")}>Not yet</button><button className="primary" disabled={busy}>Confirm order</button></div></form>
                : cancelling === o.id
                  ? <form className="remove-confirm" onSubmit={(e) => { e.preventDefault(); void run(() => ordersApi.cancel(o.id, reason)); }}><p>Cancel this order?{o.shipment_reference ? ` Its shipment ${o.shipment_reference} is not changed; cancel it on the Shipments page if needed.` : ""}</p><input value={reason} onChange={(e) => setReason(e.target.value)} maxLength={300} placeholder="Reason (optional)"/><div><button type="button" className="secondary" onClick={() => setCancelling("")}>Keep order</button><button className="danger" disabled={busy}>Cancel order</button></div></form>
                  : <div className="row-actions">
                    {o.status === "DRAFT" && <button className="primary" onClick={() => { setConfirming(o.id); setWithShipment(true); setEta(""); }}>Confirm order</button>}
                    {o.status === "CONFIRMED" && !o.shipment_id && <button className="primary" disabled={busy} onClick={() => { void run(() => ordersApi.createShipment(o.id, "")); }}>Create shipment</button>}
                    {o.shipment_reference && <button className="secondary" onClick={() => go("Shipments")}>Shipment {o.shipment_reference} <Icon name="arrow" size={13}/></button>}
                    {o.status === "CONFIRMED" && <button className="secondary" disabled={busy} onClick={() => { void run(() => ordersApi.complete(o.id)); }}>Mark completed</button>}
                    {active && <button className="secondary" onClick={() => setEditing(o)}>Edit</button>}
                    {active && <button className="text-button" onClick={() => { setCancelling(o.id); setReason(""); }}>Cancel order</button>}
                  </div>}
            </div>}
          </div>;
        })}
      </div>
    </section>
    {editing && <OrderModal existing={editing === "new" ? undefined : editing} onClose={() => setEditing(null)} onSaved={(saved) => { setEditing(null); setOpenId(saved.id); load(); }}/>}
  </>;
}
