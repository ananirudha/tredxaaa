import { useState } from "react";
import { Icon } from "../components/Icon";
import { PartnerDirectory } from "../components/Partners";
import { Badge, PageTitle } from "../components/ui";
import type { Page, Role } from "../types";

const exporters = [
  { initials: "NT", name: "Ningbo Textile Materials Co.", place: "Zhejiang, China", score: 94, products: "Raw cotton · Cotton yarn", reason: "Matches your HS code, target volume, and preferred delivery window.", years: "11 years trading", orders: "Profile documents submitted" },
  { initials: "AT", name: "Anatolia Textile Exports", place: "Izmir, Türkiye", score: 89, products: "Organic cotton · Combed yarn", reason: "Strong product fit and holds requested organic certification.", years: "8 years trading", orders: "Profile documents submitted" },
  { initials: "GI", name: "Gujarat Industrial Fibres", place: "Ahmedabad, India", score: 86, products: "Raw cotton · Recycled fibre", reason: "Nearby origin, competitive lead time, and matching order quantity.", years: "14 years trading", orders: "Verification review pending" },
];

export function Marketplace({ role, go }: { role: Role; go: (p: Page) => void }) {
  const [saved, setSaved] = useState<number[]>([]);
  return <>
    <PageTitle eyebrow="AI MATCHING MARKETPLACE" title={role === "Exporter" ? "Discover qualified importers" : role === "C&F Agent" ? "Client directory" : role === "Administrator" ? "Business directory" : "Find the right export partner"} sub="AI-ranked recommendations based on your trade request, product needs, and delivery preferences." action={role === "Importer" ? <button className="primary" onClick={() => go("Requests")}><Icon name="plus" size={17}/>Create import request</button> : <button className="primary"><Icon name="plus" size={17}/>Create trade request</button>}/>
    {role === "Importer" && <>
      <PartnerDirectory kind="EXPORTER" go={go}/>
      <p className="sample-note">Sample marketplace listings. AI matching with exporters on Tradexa opens when the Exporter workspace is built.</p>
    </>}
    <div className="market-search"><div><Icon name="search"/><input defaultValue="Raw cotton" placeholder="Search product, HS code, or business"/><span>HS 5201.00</span></div><button>All countries⌄</button><button>Certifications⌄</button><button>More filters</button><button className="primary">Search</button></div>
    <div className="result-head"><div><h2>Recommended partners</h2><p>21 businesses match your request · Ranked by AI compatibility</p></div><select><option>Best match</option><option>Delivery time</option></select></div>
    <div className="exporter-list">{exporters.map((x, i) => <article className="exporter-card" key={x.name}>
      <button className={`save ${saved.includes(i) ? "saved" : ""}`} onClick={() => setSaved(saved.includes(i) ? saved.filter(n => n !== i) : [...saved, i])}>♡</button>
      <div className="company-mark">{x.initials}</div><div className="company-main"><div className="company-name"><h3>{x.name}</h3><Badge tone={i === 2 ? "amber" : "slate"}>{i === 2 ? "Review pending" : "Business profile available"}</Badge></div><p className="location"><Icon name="map" size={14}/>{x.place}</p><div className="product-tags"><span>{x.products.split(" · ")[0]}</span><span>{x.products.split(" · ")[1]}</span></div><div className="company-meta"><span>{x.years}</span><i/> <span>{x.orders}</span></div><div className="ai-reason"><Icon name="sparkle" size={16}/><div><strong>Why this match?</strong><p>{x.reason}</p></div></div></div>
      <div className="match-score"><span>AI compatibility</span><strong>{x.score}<small>%</small></strong><div><i style={{ width: `${x.score}%` }}/></div><button className="primary" onClick={() => go("Messages")}>Contact business</button><button className="secondary">View profile</button></div>
    </article>)}</div>
    <div className="disclaimer"><Icon name="shield" size={17}/><p><strong>About marketplace information:</strong> Compatibility scores are AI-generated recommendations, not guarantees of reliability. Review business documents and complete your own due diligence before trading.</p></div>
  </>;
}
