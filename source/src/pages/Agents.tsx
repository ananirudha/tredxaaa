import { useState } from "react";
import { Icon } from "../components/Icon";
import { PartnerDirectory } from "../components/Partners";
import { Badge, PageTitle } from "../components/ui";
import type { Page, Role } from "../types";

const agents = [
  { initials: "EC", name: "Eastern C&F Associates", location: "Chattogram Port", rating: "4.8", reviews: 126, price: "৳25,000–৳45,000", basis: "per standard consignment", specialties: ["Textiles", "Machinery", "Sea freight"], response: "Usually responds in 35 min", review: "Clear communication and careful document review throughout our last clearance." },
  { initials: "BC", name: "Bay Clearing Solutions", location: "Chattogram & Mongla", rating: "4.6", reviews: 84, price: "৳18,000–৳38,000", basis: "per consignment", specialties: ["Raw materials", "Food products", "Customs"], response: "Usually responds in 1 hour", review: "The team identified a missing certificate before submission and kept us updated." },
  { initials: "GL", name: "Greenline Logistics & C&F", location: "Dhaka ICD & Airport", rating: "4.5", reviews: 61, price: "৳15,000–৳32,000", basis: "per air or ICD shipment", specialties: ["Air freight", "Electronics", "Express clearance"], response: "Usually responds in 2 hours", review: "Responsive service and transparent updates during an urgent air shipment." },
];

export function Agents({ role, go }: { role: Role; go: (p: Page) => void }) {
  const [shortlisted, setShortlisted] = useState<number[]>([]);
  return <>
    <PageTitle eyebrow="C&F AGENT MARKETPLACE" title="Find a clearing & forwarding agent" sub="Compare service areas, client feedback, and indicative working price ranges before requesting a proposal." action={role === "Importer" ? <button className="primary" onClick={() => go("Clearance")}><Icon name="file" size={16}/>Start a clearance</button> : <button className="primary"><Icon name="file" size={16}/>Post clearance request</button>}/>
    {role === "Importer" && <>
      <PartnerDirectory kind="CNF_AGENT" go={go}/>
      <p className="sample-note">Sample marketplace listings. Licensed C&F agents can be compared here once they join Tradexa.</p>
    </>}
    <div className="agent-search"><div><Icon name="search"/><input placeholder="Search agent, port, or specialization"/></div><button>Chattogram Port⌄</button><button>All specializations⌄</button><button>Price range⌄</button><button className="primary">Find agents</button></div>
    <div className="agent-market-head"><div><h2>Recommended C&F agents</h2><p>12 agents match your port, shipment type, and service needs.</p></div><div className="verified-note"><Icon name="shield" size={16}/><span>License status is shown separately from client ratings.</span></div></div>
    <div className="agent-market-list">
      {agents.map((agent, index) => <article className="agent-market-card" key={agent.name}>
        <div className="agent-identity"><div className="company-mark">{agent.initials}</div><div><div className="agent-name"><h3>{agent.name}</h3><Badge tone={index === 2 ? "amber" : "green"}>{index === 2 ? "License renewal review" : "License documents reviewed"}</Badge></div><p><Icon name="map" size={13}/>{agent.location}</p></div></div>
        <button className={`shortlist ${shortlisted.includes(index) ? "selected" : ""}`} onClick={() => setShortlisted(shortlisted.includes(index) ? shortlisted.filter((item) => item !== index) : [...shortlisted, index])}>{shortlisted.includes(index) ? "♥ Shortlisted" : "♡ Shortlist"}</button>
        <div className="agent-metrics"><div className="rating-block"><strong><span>★</span> {agent.rating}</strong><button>{agent.reviews} client reviews</button></div><div><span>Indicative price range</span><strong>{agent.price}</strong><small>{agent.basis}</small></div><div><span>Response time</span><strong>{agent.response}</strong><small>Based on recent platform activity</small></div></div>
        <div className="agent-specialties">{agent.specialties.map((item) => <span key={item}>{item}</span>)}</div>
        <div className="review-preview"><div className="review-stars">★★★★★</div><p>“{agent.review}”</p><span>Verified platform client · service completed</span></div>
        <div className="agent-market-actions"><button className="secondary">View profile & reviews</button><button className="primary" onClick={() => go("Messages")}><Icon name="chat" size={15}/>Request a proposal</button></div>
      </article>)}
    </div>
    <div className="price-disclaimer"><Icon name="alert" size={17}/><p><strong>About pricing and reviews:</strong> Price ranges are indicative estimates submitted by agents and may change based on cargo, port charges, duties, inspections, storage, and service scope. Ratings reflect platform client feedback and are not a guarantee of future performance.</p></div>
  </>;
}
