import { useCallback, useEffect, useState } from "react";
import { Icon } from "../components/Icon";
import { OrderModal, RequestModal } from "../components/TradeForms";
import { Badge, PageTitle } from "../components/ui";
import { errorMessage } from "../lib/api";
import { formatQuantity, REQUEST_STATUS, requestsApi, type ImportRequest, type ImportRequestStatus } from "../lib/orders";
import { formatDate } from "../lib/shipments";
import type { Page } from "../types";

const FILTERS: ("ALL" | ImportRequestStatus)[] = ["ALL", "OPEN", "DRAFT", "ORDERED", "CLOSED", "CANCELLED"];

export function ImportRequests({ go }: { go: (p: Page) => void }) {
  const [items, setItems] = useState<ImportRequest[] | null>(null);
  const [filter, setFilter] = useState<(typeof FILTERS)[number]>("ALL");
  const [search, setSearch] = useState("");
  const [openId, setOpenId] = useState("");
  const [editing, setEditing] = useState<ImportRequest | null | "new">(null);
  const [ordering, setOrdering] = useState<ImportRequest | null>(null);
  const [closing, setClosing] = useState<string>("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(() => {
    requestsApi.list().then(setItems).catch((e) => { setError(errorMessage(e, "Import requests could not be loaded.")); setItems([]); });
  }, []);
  useEffect(() => { load(); }, [load]);

  const run = async (action: () => Promise<unknown>) => {
    setBusy(true);
    setError("");
    try {
      await action();
      load();
    } catch (actionError) {
      setError(errorMessage(actionError, "That could not be saved."));
    } finally {
      setBusy(false);
    }
  };

  const term = search.trim().toLowerCase();
  const visible = (items ?? []).filter((r) => (filter === "ALL" || r.status === filter) && (!term || [r.reference, r.title, r.hs_code].some((v) => v?.toLowerCase().includes(term))));
  return <>
    <PageTitle eyebrow="IMPORTER" title="Import requests" sub="Record what you want to buy, then turn a request into an order once terms are agreed." action={<button className="primary" onClick={() => setEditing("new")}><Icon name="plus" size={16}/>New import request</button>}/>
    {error && <p className="auth-error page-error" role="alert">{error}</p>}
    <section className="panel orders-panel">
      <div className="table-tools"><div className="small-search"><Icon name="search"/><input placeholder="Search by reference, product or HS code" value={search} onChange={(e) => setSearch(e.target.value)}/></div>
        <select aria-label="Filter by status" value={filter} onChange={(e) => setFilter(e.target.value as typeof filter)}>{FILTERS.map((f) => <option key={f} value={f}>{f === "ALL" ? "All statuses" : REQUEST_STATUS[f][0]}</option>)}</select></div>
      <div className="trade-table">
        <div className="tr th"><span>REFERENCE</span><span>PRODUCT</span><span>QUANTITY</span><span>STATUS</span><span>UPDATED</span><span/></div>
        {items === null && <p className="panel-empty table-empty">Loading…</p>}
        {items !== null && !visible.length && <div className="empty-state"><Icon name="file" size={24}/><h2>{items.length ? "No requests match" : "No import requests yet"}</h2><p>{items.length ? "Try another filter." : "Create one for each product you want to import. It keeps HS code, quantity, port and timing in one place, ready to become an order."}</p></div>}
        {visible.map((r) => {
          const [label, tone] = REQUEST_STATUS[r.status];
          const expanded = openId === r.id;
          const editable = r.status === "DRAFT" || r.status === "OPEN";
          return <div key={r.id} className={`tr-group ${expanded ? "open" : ""}`}>
            <button className="tr" onClick={() => setOpenId(expanded ? "" : r.id)} aria-expanded={expanded}><strong>{r.reference}</strong><span>{r.title}{r.hs_code ? ` · HS ${r.hs_code}` : ""}</span><strong>{formatQuantity(r.quantity, r.quantity_unit) || "—"}</strong><Badge tone={tone}>{label}</Badge><span>{formatDate(r.updated_at)}</span><Icon name="arrow" size={13}/></button>
            {expanded && <div className="row-detail">
              <dl className="review-fields">
                {r.preferred_origin_country && <div><dt>Preferred origin</dt><dd>{r.preferred_origin_country}</dd></div>}
                {r.port_of_discharge && <div><dt>Destination port</dt><dd>{r.port_of_discharge}</dd></div>}
                {r.target_delivery_date && <div><dt>Target delivery</dt><dd>{formatDate(r.target_delivery_date)}</dd></div>}
                {r.incoterms && <div><dt>Incoterms</dt><dd>{r.incoterms}</dd></div>}
                {r.target_price_note && <div><dt>Target price</dt><dd>{r.target_price_note}</dd></div>}
                {r.notes && <div><dt>Notes</dt><dd>{r.notes}</dd></div>}
                {r.close_reason && <div><dt>Closed because</dt><dd>{r.close_reason}</dd></div>}
              </dl>
              {closing === r.id
                ? <form className="remove-confirm" onSubmit={(e) => { e.preventDefault(); void run(async () => { await requestsApi.close(r.id, "CLOSED", reason); setClosing(""); }); }}><p>Close this request? You can say why (optional).</p><input value={reason} onChange={(e) => setReason(e.target.value)} maxLength={300} placeholder="e.g. Bought locally instead"/><div><button type="button" className="secondary" onClick={() => setClosing("")}>Keep open</button><button className="danger" disabled={busy}>Close request</button></div></form>
                : <div className="row-actions">
                  {r.status === "DRAFT" && <button className="primary" disabled={busy} onClick={() => { void run(() => requestsApi.open(r.id)); }}>Open request</button>}
                  {editable && <button className="primary" onClick={() => setOrdering(r)}>Create order</button>}
                  {editable && <button className="secondary" onClick={() => setEditing(r)}>Edit</button>}
                  {editable && <button className="text-button" onClick={() => { setClosing(r.id); setReason(""); }}>Close</button>}
                  {r.order_ids.length > 0 && <button className="text-button" onClick={() => go("Orders")}>View order{r.order_ids.length > 1 ? "s" : ""} <Icon name="arrow" size={13}/></button>}
                </div>}
            </div>}
          </div>;
        })}
      </div>
    </section>
    {editing && <RequestModal existing={editing === "new" ? undefined : editing} onClose={() => setEditing(null)} onSaved={(saved) => { setEditing(null); setOpenId(saved.id); load(); }}/>}
    {ordering && <OrderModal fromRequest={ordering} onClose={() => setOrdering(null)} onSaved={() => { setOrdering(null); go("Orders"); }}/>}
  </>;
}
