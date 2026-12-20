// Exporter workspace pages: Overview, My Products, Find Importers (with Request Trade),
// trade requests on both sides (sent by the exporter; received by the importer), and the
// importer's product browser. Every number comes from the API; empty states say so.

import { useCallback, useEffect, useState } from "react";
import { Badge, Icon, PageTitle } from "../ui";
import { Tabs } from "../admin/shared";
import { messagesApi } from "../messagesApi";
import { errorText, formatDate, startPolling, tradeApi } from "../tradeApi";
import { timeAgo } from "../importerData";
import {
  CURRENCIES, exporterApi, formatAmount, MAX_PRODUCT_IMAGE_BYTES,
  type Activity, type BuyerMatch, type Category, type ExporterOverview, type Importer, type ImporterPage, type Product, type ProductInput,
  type ProductPage, type PublicProduct, type TradeRequest,
} from "./exporterApi";

type Focus = { id?: string; requestId?: string; action?: string };
type Go = (page: string, focus?: Focus) => void;

function initials(name: string): string {
  return name.split(/\s+/).filter(Boolean).slice(0, 2).map((part) => part[0]).join("").toUpperCase() || "TX";
}

const TRADE_TONES: Record<string, string> = { PENDING: "amber", ACCEPTED: "green", REJECTED: "red", CANCELLED: "slate" };
const PRODUCT_TONES: Record<string, string> = { ACTIVE: "green", INACTIVE: "slate", ARCHIVED: "slate" };

/** Authenticated product image as an object URL (null while loading or when there is none). */
function useProductImage(id: string, hasImage: boolean, version: string): string | null {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    if (!hasImage) { setUrl(null); return; }
    let objectUrl: string | null = null;
    let active = true;
    exporterApi.productImageUrl(id).then((value) => { objectUrl = value; if (active) setUrl(value); else URL.revokeObjectURL(value); }).catch(() => undefined);
    return () => { active = false; if (objectUrl) URL.revokeObjectURL(objectUrl); };
  }, [id, hasImage, version]);
  return url;
}

function ProductMark({ product }: { product: { id: string; name: string; has_image: boolean; updated_at?: string } }) {
  const url = useProductImage(product.id, product.has_image, product.updated_at ?? "");
  return url ? <img className="company-mark" src={url} alt="" style={{ objectFit: "cover" }}/> : <div className="company-mark">{initials(product.name)}</div>;
}

// ---- Overview -----------------------------------------------------------------------------------

export function ExporterOverviewPage({ go, verificationPending }: { go: Go; verificationPending?: boolean }) {
  const [data, setData] = useState<ExporterOverview>();
  const [activities, setActivities] = useState<Activity[]>();
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try {
      const [overview, recent] = await Promise.all([exporterApi.overview(), exporterApi.activities(8)]);
      setData(overview); setActivities(recent); setError("");
    } catch (loadError) {
      setError(errorText(loadError, "Your overview could not be loaded."));
      setActivities((current) => current ?? []);
    }
  }, []);
  useEffect(() => { void load(); return startPolling(() => void load(), 60_000); }, [load]);
  const stats = data?.stats;
  const cards: [string, string, string, string][] = [
    ["Confirmed orders", String(stats?.confirmed_orders ?? 0), stats?.confirmed_orders ? `${stats.completed_orders} completed` : "No confirmed orders yet.", "box"],
    ["In transit", String(stats?.orders_in_transit ?? 0), stats?.orders_in_transit ? "Departed, not yet arrived" : "No shipments currently in transit.", "truck"],
    ["Pending trade requests", String(stats?.pending_trade_requests ?? 0), stats?.pending_trade_requests ? "Awaiting importer decision" : "No pending trade requests.", "file"],
    ["Buyer matches", String(stats?.buyer_matches ?? 0), `${stats?.total_products ?? 0} product${stats?.total_products === 1 ? "" : "s"} listed`, "users"],
  ];
  const attention = data?.attention ?? [];
  return <>
    <PageTitle title="Greetings!" sub="Here’s a summary of your exporter workspace today." action={<button className="primary" onClick={() => go("Products", { action: "new" })}><Icon name="plus" size={17}/>Add product</button>}/>
    {verificationPending && <section className="dashboard-verification-notice" role="status"><div><strong>Your business application is under verification</strong><p>Registration and payment are complete. Our team is reviewing your application and may take up to 24 hours.</p></div><span>24-hour review</span></section>}
    {error && <div className="verification-alert" role="alert">{error}</div>}
    <section className="stats-grid">
      {cards.map(([label, value, note, icon], i) => <article className="stat-card" key={label}><div className={`stat-icon c${i}`}><Icon name={icon}/></div><div><span>{label}</span><strong>{data ? value : "…"}</strong><small>{data ? note : "Loading"}</small></div></article>)}
    </section>
    {data && stats?.total_products === 0 && <section className="verification-next-step"><div><span className="eyebrow">GET STARTED</span><h2>No products added yet.</h2><p>Add the products you export. Importers discover them, and Tradexa matches you with importers that buy them.</p></div><button className="primary" onClick={() => go("Products", { action: "new" })}>Add product</button></section>}
    <div className="content-grid">
      <section className="panel">
        <div className="panel-title"><div><h2>Recent trade activity</h2><p>Latest updates across your workspace</p></div><button className="text-button" onClick={() => go("Notifications")}>View all <Icon name="arrow" size={14}/></button></div>
        <div className="activity-list">
          {!activities ? <p className="verification-empty" role="status">Loading…</p> : activities.length === 0 ? <p className="verification-empty">No recent trade activities.</p>
            : activities.map((item) => <div className="activity" key={item.id}><span className={`activity-icon ${item.tone}`}><Icon name={item.kind.includes("shipment") ? "truck" : item.kind.includes("document") || item.kind.includes("ai") ? "file" : item.kind.includes("product") ? "box" : "users"}/></span><div><strong>{item.title}</strong><p>{item.description}</p></div><time dateTime={item.created_at}>{timeAgo(item.created_at)}</time><button aria-label={`Open ${item.title}`} disabled={!item.link?.page} onClick={() => item.link?.page && go(item.link.page, { id: item.link.id, action: item.link.action })}><Icon name="arrow"/></button></div>)}
        </div>
      </section>
      <aside className="panel attention">
        <div className="panel-title"><div><h2>Needs your attention</h2><p>{!data ? "Loading…" : attention.length ? `${attention.length} item${attention.length === 1 ? " requires" : "s require"} action` : "Nothing needs action right now"}</p></div></div>
        {attention.map((item, i) => <div className={`attention-item ${i === attention.length - 1 ? "last" : ""}`} key={`${item.title}-${i}`}><span className={`priority ${item.priority}`}>{item.priority === "high" ? "HIGH" : item.priority === "medium" ? "DUE SOON" : "UPDATE"}</span><strong>{item.title}</strong><p>{item.detail}</p><button onClick={() => go(item.page, { id: item.focus_id ?? undefined, requestId: item.focus_id ?? undefined })}>Open</button></div>)}
      </aside>
    </div>
    {data && <section className="panel">
      <div className="panel-title"><div><h2>Buyer matches</h2><p>Importers whose import history fits your products</p></div><button className="text-button" onClick={() => go("Marketplace")}>Find importers <Icon name="arrow" size={14}/></button></div>
      {data.matches.length === 0 ? <p className="verification-empty">No matching importers found.</p>
        : <div className="exporter-list">{data.matches.slice(0, 3).map((match) => <MatchCard key={match.importer.business.id} match={match} onRequest={() => go("Marketplace", { id: match.importer.business.id, action: "request" })}/>)}</div>}
    </section>}
  </>;
}

function MatchCard({ match, onRequest }: { match: BuyerMatch; onRequest: () => void }) {
  const business = match.importer.business;
  return <article className="exporter-card">
    <div className="company-mark">{initials(business.company)}</div>
    <div className="company-main"><div className="company-name"><h3>{business.company}</h3><Badge tone={business.verified ? "green" : "slate"}>{business.verification_label}</Badge></div>
      <p className="location"><Icon name="map" size={14}/>{[business.city, business.country].filter(Boolean).join(", ") || "Location not provided"}</p>
      <div className="product-tags">{match.importer.interests.slice(0, 3).map((interest) => <span key={interest}>{interest}</span>)}{match.importer.hs_headings.slice(0, 3).map((hs) => <span key={hs}>HS {hs}</span>)}</div>
      <div className="ai-reason"><Icon name="sparkle" size={16}/><div><strong>Why this match?</strong><p>{match.reasons.join(" ")}{match.matched_products.length ? ` Matches: ${match.matched_products.map((p) => p.name).join(", ")}.` : ""}</p></div></div>
    </div>
    <div className="match-score"><span>Match score</span><strong>{match.score}<small>%</small></strong><div><i style={{ width: `${Math.min(100, match.score)}%` }}/></div><button className="primary" onClick={onRequest} disabled={Boolean(match.importer.open_trade_request)}>{match.importer.open_trade_request ? "Request pending" : "Request trade"}</button></div>
  </article>;
}

// ---- My Products ------------------------------------------------------------------------------

const EMPTY_PRODUCT: ProductInput = {
  name: "", category: "", description: "", specifications: [], hs_code: "", unit: "MT", available_quantity: "", unit_price: "",
  currency: "USD", min_order_quantity: "", origin_country: "Bangladesh",
};

export function ExporterProducts({ startNew }: { startNew?: boolean }) {
  const [products, setProducts] = useState<Product[]>();
  const [categories, setCategories] = useState<Category[]>([]);
  const [filter, setFilter] = useState<"all" | "ACTIVE" | "INACTIVE">("all");
  const [search, setSearch] = useState("");
  const [editing, setEditing] = useState<Product | "new" | undefined>(startNew ? "new" : undefined);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState<string>();
  const load = useCallback(async () => {
    try { setProducts(await exporterApi.products()); setError(""); } catch (loadError) { setError(errorText(loadError, "Your products could not be loaded.")); setProducts((current) => current ?? []); }
  }, []);
  useEffect(() => { void load(); exporterApi.categories().then(setCategories).catch(() => undefined); }, [load]);
  const rows = (products ?? []).filter((p) => (filter === "all" || p.status === filter) && `${p.reference} ${p.name} ${p.category_label} ${p.hs_code ?? ""}`.toLowerCase().includes(search.trim().toLowerCase()));
  const act = async (product: Product, action: () => Promise<unknown>, done: string) => {
    setBusy(product.id);
    try { await action(); setNotice(done); await load(); } catch (actionError) { setError(errorText(actionError)); } finally { setBusy(undefined); }
  };
  return <>
    <PageTitle eyebrow="MY PRODUCTS" title="Products you export" sub="Active products are visible to verified importers on Tradexa and drive your buyer matches." action={<button className="primary" onClick={() => setEditing("new")}><Icon name="plus" size={16}/>Add product</button>}/>
    {error && <div className="verification-alert" role="alert">{error}</div>}
    {notice && <p className="profile-saved" role="status">{notice}</p>}
    <section className="panel orders-panel">
      <div className="table-tools"><label className="small-search"><Icon name="search"/><span className="sr-only">Search products</span><input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search by name, category or HS code"/></label>
        <select className="table-filter" aria-label="Status" value={filter} onChange={(e) => setFilter(e.target.value as typeof filter)}><option value="all">All statuses</option><option value="ACTIVE">Active</option><option value="INACTIVE">Inactive</option></select></div>
      <div className="trade-table"><div className="tr th"><span>REFERENCE</span><span>PRODUCT</span><span>PRICE</span><span>STATUS</span><span>UPDATED</span><span/></div>
        {!products && <p className="verification-empty" role="status">Loading products…</p>}
        {products && rows.length === 0 && <p className="verification-empty">{products.length ? "No products match these filters." : "No products added yet."}</p>}
        {rows.map((p) => <div className="tr" key={p.id}>
          <strong>{p.reference}</strong>
          <span>{p.name} · {p.category_label}{p.hs_code ? ` · HS ${p.hs_code}` : ""}{p.available_quantity ? ` · ${formatAmount(p.available_quantity)} ${p.unit} available` : ""}</span>
          <strong>{p.unit_price ? `${formatAmount(p.unit_price, p.currency)} / ${p.unit}` : "On request"}</strong>
          <Badge tone={PRODUCT_TONES[p.status]}>{p.status_label}</Badge>
          <span>{formatDate(p.updated_at).split(",")[0]}</span>
          <div className="verification-row-actions">
            <button className="text-button" onClick={() => setEditing(p)}>Edit</button>
            <button className="text-button" disabled={busy === p.id} onClick={() => void act(p, () => exporterApi.setProductStatus(p.id, p.status === "ACTIVE" ? "INACTIVE" : "ACTIVE"), p.status === "ACTIVE" ? `${p.name} is now inactive.` : `${p.name} is active again.`)}>{p.status === "ACTIVE" ? "Deactivate" : "Activate"}</button>
            <button className="text-button" disabled={busy === p.id} onClick={() => {
              if (!window.confirm(p.trade_request_count ? `${p.name} appears in trade requests, so it will be archived instead of deleted. Continue?` : `Delete ${p.name}?`)) return;
              void act(p, async () => { const result = await exporterApi.deleteProduct(p.id); setNotice(result.archived ? `${p.name} was archived because trade requests reference it.` : `${p.name} deleted.`); }, "");
            }}>Delete</button>
          </div>
        </div>)}
      </div>
    </section>
    {editing && <ProductModal product={editing === "new" ? undefined : editing} categories={categories} onClose={() => setEditing(undefined)} onSaved={async (saved, created) => { setEditing(undefined); setNotice(created ? `${saved.name} added.` : `${saved.name} saved.`); await load(); }}/>}
  </>;
}

function ProductModal({ product, categories, onClose, onSaved }: { product?: Product; categories: Category[]; onClose: () => void; onSaved: (product: Product, created: boolean) => void | Promise<void> }) {
  const [form, setForm] = useState<ProductInput>(product ? {
    name: product.name, category: product.category, description: product.description, specifications: product.specifications,
    hs_code: product.hs_code ?? "", unit: product.unit, available_quantity: product.available_quantity ?? "", unit_price: product.unit_price ?? "",
    currency: product.currency, min_order_quantity: product.min_order_quantity ?? "", origin_country: product.origin_country,
  } : { ...EMPTY_PRODUCT, category: categories[0]?.code ?? "" });
  const [image, setImage] = useState<File | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const set = <K extends keyof ProductInput>(key: K, value: ProductInput[K]) => { setForm((current) => ({ ...current, [key]: value })); setErrors((current) => ({ ...current, [key]: "" })); };
  useEffect(() => { if (!form.category && categories[0]) set("category", categories[0].code); }, [categories]); // eslint-disable-line react-hooks/exhaustive-deps

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    const problems: Record<string, string> = {};
    if (form.name.trim().length < 2) problems.name = "Enter the product name.";
    if (!form.category) problems.category = "Choose a category.";
    if (!form.unit.trim()) problems.unit = "Enter the unit, for example MT or pcs.";
    if (form.hs_code && !/^\d{4,10}$/.test(form.hs_code.replace(/[\s.]/g, ""))) problems.hs_code = "Enter an HS code of 4 to 10 digits.";
    for (const key of ["available_quantity", "unit_price", "min_order_quantity"] as const) {
      const value = form[key];
      if (value && !(Number(value) >= 0)) problems[key] = "Enter a number.";
    }
    if (image && (!/\.(jpe?g|png)$/i.test(image.name) || image.size > MAX_PRODUCT_IMAGE_BYTES)) problems.image = "Choose a JPG or PNG image of 5 MB or less.";
    if (Object.values(problems).some(Boolean)) { setErrors(problems); return; }
    setBusy(true);
    const body: ProductInput = {
      ...form, name: form.name.trim(), hs_code: form.hs_code?.trim() || null, available_quantity: form.available_quantity || null,
      unit_price: form.unit_price || null, min_order_quantity: form.min_order_quantity || null,
      specifications: form.specifications.filter((s) => s.name.trim() && s.value.trim()),
    };
    try {
      let saved = product ? await exporterApi.updateProduct(product.id, body) : await exporterApi.createProduct(body);
      if (image) saved = await exporterApi.uploadProductImage(saved.id, image);
      await onSaved(saved, !product);
    } catch (saveError) {
      const fields = (saveError as { fields?: Record<string, string> }).fields ?? {};
      setErrors(fields);
      setError(errorText(saveError, "The product could not be saved."));
      setBusy(false);
    }
  };

  const field = (key: string) => errors[key] ? <small className="auth-error" role="alert">{errors[key]}</small> : null;
  return <div className="modal-backdrop" onClick={onClose}><form className="modal" role="dialog" aria-modal="true" aria-labelledby="product-modal-title" onClick={(event) => event.stopPropagation()} onSubmit={(event) => void submit(event)} noValidate>
    <div className="modal-top"><div><span className="kicker">{product ? product.reference : "NEW PRODUCT"}</span><h2 id="product-modal-title">{product ? "Edit product" : "Add a product"}</h2></div><button type="button" aria-label="Close" onClick={onClose}>×</button></div>
    <label>Product name<input value={form.name} onChange={(e) => set("name", e.target.value)} placeholder="e.g. Combed cotton yarn 30s" required/>{field("name")}</label>
    <div className="form-row">
      <label>Category<select value={form.category} onChange={(e) => set("category", e.target.value)}>{categories.map((c) => <option key={c.code} value={c.code}>{c.label}</option>)}</select>{field("category")}</label>
      <label>HS code (optional)<input value={form.hs_code ?? ""} onChange={(e) => set("hs_code", e.target.value)} placeholder="e.g. 5205.11"/>{field("hs_code")}</label>
    </div>
    <label>Description<textarea rows={3} value={form.description} maxLength={4000} onChange={(e) => set("description", e.target.value)}/>{field("description")}</label>
    <div className="form-row">
      <label>Unit<input value={form.unit} onChange={(e) => set("unit", e.target.value)} placeholder="MT, pcs, kg"/>{field("unit")}</label>
      <label>Available quantity<input inputMode="decimal" value={form.available_quantity ?? ""} onChange={(e) => set("available_quantity", e.target.value)}/>{field("available_quantity")}</label>
      <label>Minimum order<input inputMode="decimal" value={form.min_order_quantity ?? ""} onChange={(e) => set("min_order_quantity", e.target.value)}/>{field("min_order_quantity")}</label>
    </div>
    <div className="form-row">
      <label>Unit price<input inputMode="decimal" value={form.unit_price ?? ""} onChange={(e) => set("unit_price", e.target.value)} placeholder="Leave empty for on request"/>{field("unit_price")}</label>
      <label>Currency<select value={form.currency} onChange={(e) => set("currency", e.target.value)}>{CURRENCIES.map((c) => <option key={c}>{c}</option>)}</select></label>
      <label>Country of origin<input value={form.origin_country} onChange={(e) => set("origin_country", e.target.value)}/>{field("origin_country")}</label>
    </div>
    <fieldset className="cf-confirm" style={{ display: "block", border: 0, padding: 0 }}><legend>Specifications</legend>
      {form.specifications.map((spec, index) => <div className="form-row" key={index}>
        <label>Name<input value={spec.name} onChange={(e) => set("specifications", form.specifications.map((s, i) => i === index ? { ...s, name: e.target.value } : s))}/></label>
        <label>Value<input value={spec.value} onChange={(e) => set("specifications", form.specifications.map((s, i) => i === index ? { ...s, value: e.target.value } : s))}/></label>
        <button type="button" className="text-button" onClick={() => set("specifications", form.specifications.filter((_, i) => i !== index))}>Remove</button>
      </div>)}
      {field("specifications")}
      <button type="button" className="text-button" disabled={form.specifications.length >= 30} onClick={() => set("specifications", [...form.specifications, { name: "", value: "" }])}>+ Add specification</button>
    </fieldset>
    <label>Product image (optional)<input type="file" accept="image/jpeg,image/png" onChange={(e) => { setImage(e.currentTarget.files?.[0] ?? null); setErrors((c) => ({ ...c, image: "" })); }}/>{product?.has_image && !image && <small className="cf-muted">An image is already uploaded; choose a file to replace it.</small>}{field("image")}</label>
    {error && <p className="auth-error" role="alert">{error}</p>}
    <div className="modal-actions"><button type="button" className="secondary" onClick={onClose}>Cancel</button><button className="primary" disabled={busy}>{busy ? "Saving…" : product ? "Save changes" : "Add product"}</button></div>
  </form></div>;
}

// ---- Find Importers --------------------------------------------------------------------------

export function FindImporters({ go, focusId, focusAction }: { go: Go; focusId?: string; focusAction?: string }) {
  const [search, setSearch] = useState("");
  const [country, setCountry] = useState("");
  const [category, setCategory] = useState("");
  const [query, setQuery] = useState<{ q?: string; country?: string; category?: string }>({});
  const [page, setPage] = useState(1);
  const [result, setResult] = useState<ImporterPage>();
  const [matches, setMatches] = useState<BuyerMatch[]>();
  const [categories, setCategories] = useState<Category[]>([]);
  const [requesting, setRequesting] = useState<Importer>();
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [contacting, setContacting] = useState<string>();
  const [view, setView] = useState<"matches" | "directory">("matches");

  useEffect(() => { exporterApi.categories().then(setCategories).catch(() => undefined); }, []);
  const loadMatches = useCallback(() => { exporterApi.buyerMatches().then(setMatches).catch((loadError: unknown) => { setError(errorText(loadError, "Buyer matches could not be loaded.")); setMatches([]); }); }, []);
  useEffect(() => { loadMatches(); }, [loadMatches]);
  useEffect(() => {
    let active = true;
    exporterApi.importers({ ...query, page, size: 10 })
      .then((value) => { if (active) { setResult(value); setError(""); } })
      .catch((loadError: unknown) => { if (active) setError(errorText(loadError, "Importers could not be loaded.")); });
    return () => { active = false; };
  }, [query, page]);
  useEffect(() => {
    if (focusId && focusAction === "request") exporterApi.importer(focusId).then(setRequesting).catch(() => undefined);
  }, [focusId, focusAction]);

  const contact = async (importer: Importer) => {
    setContacting(importer.business.id);
    try { go("Messages", { id: (await messagesApi.open({ kind: "DIRECT", user_id: importer.business.id })).id }); } catch (openError) { setError(errorText(openError, "The conversation could not be opened.")); setContacting(undefined); }
  };
  const pages = result ? Math.max(1, Math.ceil(result.total / result.size)) : 1;
  const card = (importer: Importer, match?: BuyerMatch) => {
    const business = importer.business;
    return <article className="exporter-card" key={business.id}>
      <div className="company-mark">{initials(business.company)}</div>
      <div className="company-main"><div className="company-name"><h3>{business.company}</h3><Badge tone={business.verified ? "green" : "slate"}>{business.verification_label}</Badge></div>
        <p className="location"><Icon name="map" size={14}/>{[business.city, business.country].filter(Boolean).join(", ") || "Location not provided"}</p>
        <div className="product-tags">{importer.interests.length === 0 && importer.hs_headings.length === 0 ? <span>No import history yet</span> : null}{importer.interests.slice(0, 4).map((interest) => <span key={interest}>{interest}</span>)}{importer.hs_headings.slice(0, 4).map((hs) => <span key={hs}>HS {hs}</span>)}</div>
        <div className="company-meta">{business.business_type && <span>{business.business_type}</span>}{business.business_type && business.member_since && <i/>}{business.member_since && <span>On Tradexa since {new Date(business.member_since).getFullYear()}</span>}</div>
        {match && <div className="ai-reason"><Icon name="sparkle" size={16}/><div><strong>Why this match?</strong><p>{match.reasons.join(" ")}</p></div></div>}
      </div>
      <div className="match-score">{match ? <><span>Match score</span><strong>{match.score}<small>%</small></strong><div><i style={{ width: `${Math.min(100, match.score)}%` }}/></div></> : <span>Importer</span>}
        <button className="primary" disabled={Boolean(importer.open_trade_request)} onClick={() => setRequesting(importer)}>{importer.open_trade_request ? `Pending · ${importer.open_trade_request}` : "Request trade"}</button>
        <button className="secondary" disabled={contacting === business.id} onClick={() => void contact(importer)}>Message</button>
      </div>
    </article>;
  };

  return <>
    <PageTitle eyebrow="FIND IMPORTERS" title="Discover qualified importers" sub="Verified importers on Tradexa, ranked by how well their import history fits your products."/>
    <form className="market-search" onSubmit={(event) => { event.preventDefault(); setPage(1); setView("directory"); setQuery({ q: search.trim() || undefined, country: country.trim() || undefined, category: category || undefined }); }}>
      <div><Icon name="search"/><input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search company, product or HS code"/></div>
      <div style={{ flex: "0 0 160px" }}><input value={country} onChange={(e) => setCountry(e.target.value)} placeholder="Country" aria-label="Country"/></div>
      <select className="table-filter" value={category} onChange={(e) => setCategory(e.target.value)} aria-label="Category"><option value="">All categories</option>{categories.map((c) => <option key={c.code} value={c.code}>{c.label}</option>)}</select>
      <button className="primary">Search</button>
    </form>
    {error && <div className="verification-alert" role="alert">{error}</div>}
    {notice && <p className="profile-saved" role="status">{notice}</p>}
    <Tabs value={view} onChange={setView} options={[{ value: "matches", label: "Buyer matches" }, { value: "directory", label: "All importers" }]} counts={{ matches: matches?.length ?? 0, directory: result?.total ?? 0 }}/>
    {view === "matches" ? <>
      <div className="result-head"><div><h2>Recommended importers</h2><p>{matches ? `${matches.length} importer${matches.length === 1 ? "" : "s"} match your active products` : "Loading…"}</p></div></div>
      <div className="exporter-list">{matches?.length === 0 && <p className="verification-empty">No matching importers found.</p>}{matches?.map((match) => card(match.importer, match))}</div>
    </> : <>
      <div className="result-head"><div><h2>Importer directory</h2><p>{result ? `${result.total} importer${result.total === 1 ? "" : "s"} found` : "Loading…"}</p></div></div>
      <div className="exporter-list">{result?.items.length === 0 && <p className="verification-empty">No matching importers found.</p>}{result?.items.map((importer) => card(importer))}</div>
      {result && pages > 1 && <div className="admin-pager"><button className="secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</button><span>Page {page} of {pages}</span><button className="secondary" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next</button></div>}
    </>}
    <div className="disclaimer"><Icon name="shield" size={17}/><p><strong>About importer information:</strong> Interests come from the categories and HS headings of each importer’s own requests on Tradexa; their titles, quantities and references stay private. Match scores are recommendations, not guarantees.</p></div>
    {requesting && <TradeRequestModal importer={requesting} onClose={() => setRequesting(undefined)} onSent={(sent) => {
      setRequesting(undefined);
      setNotice(`Trade request ${sent.reference} sent to ${sent.importer.company}.`);
      loadMatches();
      setQuery((current) => ({ ...current }));
    }}/>}
  </>;
}

function TradeRequestModal({ importer, onClose, onSent }: { importer: Importer; onClose: () => void; onSent: (request: TradeRequest) => void }) {
  const [products, setProducts] = useState<Product[]>();
  const [lines, setLines] = useState<Record<string, { quantity: string; unit_price: string }>>({});
  const [currency, setCurrency] = useState("USD");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => { exporterApi.products({ status: "ACTIVE" }).then(setProducts).catch((loadError: unknown) => { setError(errorText(loadError)); setProducts([]); }); }, []);
  const toggle = (product: Product) => setLines((current) => {
    const next = { ...current };
    if (next[product.id]) delete next[product.id];
    else { next[product.id] = { quantity: product.min_order_quantity ?? "", unit_price: product.unit_price ?? "" }; if (product.currency) setCurrency(product.currency); }
    return next;
  });
  const chosen = Object.entries(lines);
  const total = chosen.reduce((sum, [, line]) => sum + (Number(line.quantity) || 0) * (Number(line.unit_price) || 0), 0);
  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (chosen.length === 0) { setError("Choose at least one product."); return; }
    for (const [id, line] of chosen) {
      const product = products?.find((p) => p.id === id);
      if (!(Number(line.quantity) > 0) || !(Number(line.unit_price) > 0)) { setError(`Enter a quantity and unit price for ${product?.name ?? "each product"}.`); return; }
      if (product?.min_order_quantity && Number(line.quantity) < Number(product.min_order_quantity)) { setError(`${product.name}: the minimum order is ${product.min_order_quantity} ${product.unit}.`); return; }
    }
    setBusy(true);
    try {
      onSent(await exporterApi.sendTradeRequest({ importer_id: importer.business.id, currency, message: message.trim(), items: chosen.map(([product_id, line]) => ({ product_id, quantity: line.quantity, unit_price: line.unit_price })) }));
    } catch (sendError) {
      setError(errorText(sendError, "The trade request could not be sent."));
      setBusy(false);
    }
  };
  return <div className="modal-backdrop" onClick={onClose}><form className="modal" role="dialog" aria-modal="true" aria-labelledby="trade-request-title" onClick={(event) => event.stopPropagation()} onSubmit={(event) => void submit(event)} noValidate>
    <div className="modal-top"><div><span className="kicker">REQUEST TRADE</span><h2 id="trade-request-title">Propose a trade to {importer.business.company}</h2><p>The importer reviews it and can accept or reject. You can negotiate in Messages before they decide.</p></div><button type="button" aria-label="Close" onClick={onClose}>×</button></div>
    {!products ? <p className="cf-muted">Loading your products…</p> : products.length === 0 ? <p className="verification-empty">No products added yet. Add an active product first.</p>
      : <div className="verification-table-wrap"><table className="verification-table"><thead><tr><th/><th>Product</th><th>Quantity</th><th>Unit price</th></tr></thead>
        <tbody>{products.map((p) => { const line = lines[p.id]; return <tr key={p.id}>
          <td><input type="checkbox" checked={Boolean(line)} onChange={() => toggle(p)} aria-label={`Include ${p.name}`}/></td>
          <td><strong>{p.name}</strong><p className="cf-muted">{p.category_label}{p.min_order_quantity ? ` · min ${formatAmount(p.min_order_quantity)} ${p.unit}` : ""}</p></td>
          <td><input inputMode="decimal" disabled={!line} value={line?.quantity ?? ""} onChange={(e) => setLines((c) => ({ ...c, [p.id]: { ...c[p.id], quantity: e.target.value } }))} aria-label={`Quantity of ${p.name} in ${p.unit}`}/> {p.unit}</td>
          <td><input inputMode="decimal" disabled={!line} value={line?.unit_price ?? ""} onChange={(e) => setLines((c) => ({ ...c, [p.id]: { ...c[p.id], unit_price: e.target.value } }))} aria-label={`Unit price of ${p.name}`}/></td>
        </tr>; })}</tbody></table></div>}
    <div className="form-row">
      <label>Currency<select value={currency} onChange={(e) => setCurrency(e.target.value)}>{CURRENCIES.map((c) => <option key={c}>{c}</option>)}</select></label>
      <label>Estimated total<input readOnly value={chosen.length ? `${currency} ${total.toLocaleString(undefined, { maximumFractionDigits: 2 })}` : "—"}/></label>
    </div>
    <label>Message to the importer (optional)<textarea rows={3} maxLength={2000} value={message} onChange={(e) => setMessage(e.target.value)} placeholder="Payment terms, delivery window, certifications…"/></label>
    {error && <p className="auth-error" role="alert">{error}</p>}
    <div className="modal-actions"><button type="button" className="secondary" onClick={onClose}>Cancel</button><button className="primary" disabled={busy || !products?.length}>{busy ? "Sending…" : "Send trade request"}</button></div>
  </form></div>;
}

// ---- trade requests (both sides) ----------------------------------------------------------------

export function TradeRequests({ side, go, focusId }: { side: "exporter" | "importer"; go: Go; focusId?: string }) {
  const [items, setItems] = useState<TradeRequest[]>();
  const [filter, setFilter] = useState<"all" | "PENDING" | "ACCEPTED" | "REJECTED" | "CANCELLED">("all");
  const [open, setOpen] = useState<string | undefined>(focusId);
  const [accepting, setAccepting] = useState<TradeRequest>();
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState<string>();
  const load = useCallback(async () => {
    try { setItems(side === "exporter" ? await exporterApi.sentTradeRequests() : await exporterApi.receivedTradeRequests()); setError(""); }
    catch (loadError) { setError(errorText(loadError, "Trade requests could not be loaded.")); setItems((current) => current ?? []); }
  }, [side]);
  useEffect(() => { void load(); return startPolling(() => void load()); }, [load]);
  const rows = (items ?? []).filter((item) => filter === "all" || item.status === filter);
  const counts = { all: items?.length ?? 0, PENDING: 0, ACCEPTED: 0, REJECTED: 0, CANCELLED: 0 } as Record<string, number>;
  (items ?? []).forEach((item) => { counts[item.status] = (counts[item.status] ?? 0) + 1; });

  const act = async (item: TradeRequest, action: () => Promise<TradeRequest>, done: (next: TradeRequest) => string) => {
    setBusy(item.id);
    try { const next = await action(); setNotice(done(next)); await load(); } catch (actionError) { setError(errorText(actionError)); } finally { setBusy(undefined); }
  };
  const message = async (item: TradeRequest) => {
    setBusy(item.id);
    try {
      const conversation = item.conversation_id ? { id: item.conversation_id } : await messagesApi.open({ kind: "TRADE_REQUEST", trade_request_id: item.id });
      go("Messages", { id: conversation.id });
    } catch (openError) { setError(errorText(openError, "The conversation could not be opened.")); setBusy(undefined); }
  };
  const counterpart = (item: TradeRequest) => side === "exporter" ? item.importer : item.exporter;
  return <>
    <PageTitle eyebrow={side === "exporter" ? "QUOTATIONS" : "TRADE REQUESTS"} title={side === "exporter" ? "Trade requests you sent" : "Trade requests from exporters"} sub={side === "exporter" ? "Proposals you sent to importers. Negotiate in Messages; an accepted request becomes a confirmed order." : "Exporters propose trades to you. Negotiate in Messages, then accept to create a confirmed order or reject it."} action={side === "exporter" ? <button className="primary" onClick={() => go("Marketplace")}><Icon name="plus" size={16}/>New trade request</button> : undefined}/>
    {error && <div className="verification-alert" role="alert">{error}</div>}
    {notice && <p className="profile-saved" role="status">{notice}</p>}
    <Tabs value={filter} onChange={setFilter} counts={counts} options={[{ value: "all", label: "All" }, { value: "PENDING", label: "Pending" }, { value: "ACCEPTED", label: "Accepted" }, { value: "REJECTED", label: "Rejected" }, { value: "CANCELLED", label: "Cancelled" }]}/>
    <section className="panel">
      {!items ? <p className="verification-empty" role="status">Loading…</p> : rows.length === 0
        ? <p className="verification-empty">{filter === "PENDING" || items.length === 0 ? "No pending trade requests." : "No trade requests match this filter."}</p>
        : <div className="verification-table-wrap"><table className="verification-table">
          <thead><tr><th>Request</th><th>{side === "exporter" ? "Importer" : "Exporter"}</th><th>Products</th><th>Value</th><th>Status</th><th/></tr></thead>
          <tbody>{rows.flatMap((item) => {
            const row = <tr key={item.id}>
              <td><strong>{item.reference}</strong><p className="cf-muted">Sent {formatDate(item.created_at)}</p></td>
              <td>{counterpart(item).company}{counterpart(item).country ? <p className="cf-muted">{counterpart(item).country}</p> : null}</td>
              <td>{item.items.map((line) => line.product_name).join(", ")}</td>
              <td>{formatAmount(item.total_value, item.currency)}</td>
              <td><Badge tone={TRADE_TONES[item.status]}>{item.status_label}</Badge>{item.order && <p className="cf-muted">Order {item.order.reference}</p>}</td>
              <td><div className="verification-row-actions">
                <button className="text-button" onClick={() => setOpen(open === item.id ? undefined : item.id)}>{open === item.id ? "Hide" : "Review"}</button>
                <button className="text-button" disabled={busy === item.id} onClick={() => void message(item)}>Message</button>
                {item.can_decide && <><button className="primary" disabled={busy === item.id} onClick={() => setAccepting(item)}>Accept</button>
                  <button className="text-button" disabled={busy === item.id} onClick={() => { const reason = window.prompt(`Reject ${item.reference}? Optionally tell ${item.exporter.company} why.`, ""); if (reason !== null) void act(item, () => exporterApi.rejectTradeRequest(item.id, reason), (next) => `${next.reference} rejected.`); }}>Reject</button></>}
                {item.can_cancel && <button className="text-button" disabled={busy === item.id} onClick={() => { if (window.confirm(`Cancel ${item.reference}?`)) void act(item, () => exporterApi.cancelTradeRequest(item.id), (next) => `${next.reference} cancelled.`); }}>Cancel</button>}
                {item.order && <button className="text-button" onClick={() => go("Documents", { requestId: item.order!.id, id: item.order!.id })}>Documents</button>}
                {item.order && <button className="text-button" onClick={() => go("Shipments", { id: item.order!.id })}>Shipment</button>}
              </div></td>
            </tr>;
            if (open !== item.id) return [row];
            return [row, <tr className="verification-history-row" key={`${item.id}-detail`}><td colSpan={6}>
              <table className="verification-table"><thead><tr><th>Product</th><th>HS</th><th>Quantity</th><th>Unit price</th><th>Line total</th></tr></thead>
                <tbody>{item.items.map((line) => <tr key={line.product_id}><td>{line.product_name}<p className="cf-muted">{line.category_label}</p></td><td>{line.hs_code ?? "—"}</td><td>{formatAmount(line.quantity)} {line.unit}</td><td>{formatAmount(line.unit_price, item.currency)}</td><td>{formatAmount(line.line_total, item.currency)}</td></tr>)}</tbody></table>
              {item.message && <p className="verification-issue-explanation">“{item.message}”</p>}
              {item.rejection_reason && <p className="verification-row-error">Reason given: {item.rejection_reason}</p>}
              {item.decided_at && <p className="cf-muted">Decided {formatDate(item.decided_at)}</p>}
            </td></tr>];
          })}</tbody>
        </table></div>}
    </section>
    {accepting && <AcceptModal item={accepting} onClose={() => setAccepting(undefined)} onAccepted={async (next) => { setAccepting(undefined); setNotice(`${next.reference} accepted. Order ${next.order?.reference ?? ""} is confirmed; your conversation with ${next.exporter.company} continues on the order.`); await load(); }}/>}
  </>;
}

function AcceptModal({ item, onClose, onAccepted }: { item: TradeRequest; onClose: () => void; onAccepted: (next: TradeRequest) => void | Promise<void> }) {
  const [ports, setPorts] = useState<string[]>([]);
  const [port, setPort] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => { tradeApi.requirements().then((value) => { setPorts(value.ports); setPort(value.ports[0] ?? ""); }).catch(() => undefined); }, []);
  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!port) { setError("Choose the port of entry."); return; }
    setBusy(true);
    try { await onAccepted(await exporterApi.acceptTradeRequest(item.id, port)); } catch (acceptError) { setError(errorText(acceptError, "The trade request could not be accepted.")); setBusy(false); }
  };
  return <div className="modal-backdrop" onClick={onClose}><form className="modal" role="dialog" aria-modal="true" aria-labelledby="accept-title" onClick={(event) => event.stopPropagation()} onSubmit={(event) => void submit(event)}>
    <div className="modal-top"><div><span className="kicker">{item.reference}</span><h2 id="accept-title">Accept and confirm the order</h2><p>{item.exporter.company} · {formatAmount(item.total_value, item.currency)}. Accepting creates a confirmed import request; documents, shipment tracking and C&amp;F assignment open on it.</p></div><button type="button" aria-label="Close" onClick={onClose}>×</button></div>
    <label>Port of entry<select value={port} onChange={(event) => setPort(event.target.value)}>{ports.map((p) => <option key={p}>{p}</option>)}</select></label>
    {error && <p className="auth-error" role="alert">{error}</p>}
    <div className="modal-actions"><button type="button" className="secondary" onClick={onClose}>Cancel</button><button className="primary" disabled={busy}>{busy ? "Confirming…" : "Accept trade request"}</button></div>
  </form></div>;
}

// ---- importer: browse exporters' products --------------------------------------------------------

export function ProductBrowser({ go }: { go: Go }) {
  const [search, setSearch] = useState("");
  const [category, setCategory] = useState("");
  const [country, setCountry] = useState("");
  const [query, setQuery] = useState<{ q?: string; category?: string; country?: string }>({});
  const [page, setPage] = useState(1);
  const [result, setResult] = useState<ProductPage>();
  const [categories, setCategories] = useState<Category[]>([]);
  const [error, setError] = useState("");
  const [contacting, setContacting] = useState<string>();
  useEffect(() => { exporterApi.categories().then(setCategories).catch(() => undefined); }, []);
  useEffect(() => {
    let active = true;
    exporterApi.browseProducts({ ...query, page, size: 12 })
      .then((value) => { if (active) { setResult(value); setError(""); } })
      .catch((loadError: unknown) => { if (active) setError(errorText(loadError, "Products could not be loaded.")); });
    return () => { active = false; };
  }, [query, page]);
  const contact = async (product: PublicProduct) => {
    setContacting(product.id);
    try { go("Messages", { id: (await messagesApi.open({ kind: "DIRECT", user_id: product.exporter.id })).id }); } catch (openError) { setError(errorText(openError, "The conversation could not be opened.")); setContacting(undefined); }
  };
  const pages = result ? Math.max(1, Math.ceil(result.total / result.size)) : 1;
  return <>
    <PageTitle eyebrow="FIND EXPORTERS" title="Find the right export partner" sub="Products listed by verified exporters on Tradexa. Message an exporter to discuss; they send you a trade request you can accept."/>
    <form className="market-search" onSubmit={(event) => { event.preventDefault(); setPage(1); setQuery({ q: search.trim() || undefined, category: category || undefined, country: country.trim() || undefined }); }}>
      <div><Icon name="search"/><input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search product, HS code, or business"/></div>
      <div style={{ flex: "0 0 160px" }}><input value={country} onChange={(e) => setCountry(e.target.value)} placeholder="Origin country" aria-label="Origin country"/></div>
      <select className="table-filter" value={category} onChange={(e) => setCategory(e.target.value)} aria-label="Category"><option value="">All categories</option>{categories.map((c) => <option key={c.code} value={c.code}>{c.label}</option>)}</select>
      <button className="primary">Search</button>
    </form>
    {error && <div className="verification-alert" role="alert">{error}</div>}
    <div className="result-head"><div><h2>Products from verified exporters</h2><p>{result ? `${result.total} product${result.total === 1 ? "" : "s"} found` : "Loading…"}</p></div></div>
    <div className="exporter-list">
      {result?.items.length === 0 && <p className="verification-empty">No products match your search yet.</p>}
      {result?.items.map((product) => <article className="exporter-card" key={product.id}>
        <ProductMark product={product}/>
        <div className="company-main"><div className="company-name"><h3>{product.name}</h3><Badge tone={product.exporter.verified ? "green" : "slate"}>{product.exporter.verification_label}</Badge></div>
          <p className="location"><Icon name="map" size={14}/>{product.exporter.company} · {product.origin_country}</p>
          <div className="product-tags"><span>{product.category_label}</span>{product.hs_code && <span>HS {product.hs_code}</span>}{product.min_order_quantity && <span>MOQ {formatAmount(product.min_order_quantity)} {product.unit}</span>}</div>
          {product.description && <div className="company-meta"><span>{product.description.slice(0, 180)}{product.description.length > 180 ? "…" : ""}</span></div>}
          {product.specifications.length > 0 && <div className="company-meta">{product.specifications.slice(0, 4).map((s) => <span key={s.name}>{s.name}: {s.value}</span>)}</div>}
        </div>
        <div className="match-score"><span>Unit price</span><strong style={{ fontSize: 17 }}>{product.unit_price ? formatAmount(product.unit_price, product.currency) : "On request"}</strong><span>{product.available_quantity ? `${formatAmount(product.available_quantity)} ${product.unit} available` : `per ${product.unit}`}</span>
          <button className="primary" disabled={contacting === product.id} onClick={() => void contact(product)}>Contact exporter</button></div>
      </article>)}
    </div>
    {result && pages > 1 && <div className="admin-pager"><button className="secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</button><span>Page {page} of {pages}</span><button className="secondary" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next</button></div>}
    <div className="disclaimer"><Icon name="shield" size={17}/><p><strong>About marketplace information:</strong> Listings are provided by exporters. Review business documents and complete your own due diligence before trading.</p></div>
  </>;
}
