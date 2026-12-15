import { useState } from "react";
import { Icon } from "../components/Icon";
import { Badge, PageTitle } from "../components/ui";
import type { Page, Role } from "../types";

const journey = [
  ["Request created", "12 Jun"], ["Exporter matched", "13 Jun"], ["Order confirmed", "18 Jun"],
  ["Documents review", "Today"], ["C&F clearance", "Next"], ["Shipment delivery", "Pending"],
];

const statsByRole: Record<Role, [string, string, string, string][]> = {
  Importer: [["Active imports", "12", "+2 this month", "box"], ["In transit", "5", "3 arriving soon", "truck"], ["Document health", "87%", "4 need attention", "file"], ["Open requests", "8", "21 new matches", "search"]],
  Exporter: [["Active quotations", "18", "6 awaiting reply", "file"], ["Confirmed orders", "9", "+12% this quarter", "box"], ["In transit", "7", "2 arriving soon", "truck"], ["Buyer matches", "34", "11 high compatibility", "users"]],
  "C&F Agent": [["Active assignments", "24", "6 due this week", "box"], ["At customs", "8", "2 need attention", "shield"], ["Documents to review", "13", "5 received today", "file"], ["Clients", "17", "3 new this month", "users"]],
  Administrator: [["Platform users", "2,486", "+8.4% this month", "users"], ["Pending verification", "38", "12 high priority", "shield"], ["Active trades", "624", "$18.2M declared value", "box"], ["AI reviews", "1,204", "96.8% processed", "sparkle"]],
};

export function Overview({ role, userName, go }: { role: Role; userName: string; go: (p: Page) => void }) {
  const [showRequest, setShowRequest] = useState(false);
  const firstName = userName.split(" ")[0] || "there";
  return <>
    <PageTitle title={`Good morning, ${firstName}`} sub={role === "Importer" ? "Here’s what’s happening with your international trade operations." : `Here’s a summary of your ${role.toLowerCase()} workspace today.`} action={<button className="primary" onClick={() => setShowRequest(true)}><Icon name="plus" size={17}/>{role === "Importer" ? "New import request" : role === "Exporter" ? "Add product" : role === "C&F Agent" ? "New assignment" : "Invite user"}</button>}/>
    <section className="stats-grid">
      {statsByRole[role].map(([label, value, note, icon], i) => <article className="stat-card" key={label}><div className={`stat-icon c${i}`}><Icon name={icon}/></div><div><span>{label}</span><strong>{value}</strong><small>{note}</small></div>{i === 2 && role === "Importer" && <div className="mini-ring">87</div>}</article>)}
    </section>
    {role === "Importer" && <>
      <section className="journey-card">
        <div className="card-heading"><div><span className="kicker">PRIORITY TRADE</span><h2>Industrial raw cotton import</h2><p>Order TRX-24018 · Chattogram, Bangladesh</p></div><Badge tone="amber">Action required</Badge></div>
        <div className="journey">
          {journey.map(([name, date], i) => <div className={`journey-step ${i < 3 ? "done" : i === 3 ? "current" : ""}`} key={name}><div className="step-line"/><div className="step-dot">{i < 3 ? <Icon name="check" size={13}/> : i + 1}</div><strong>{name}</strong><span>{date}</span></div>)}
        </div>
        <div className="mismatch-banner"><span className="alert-icon"><Icon name="alert"/></span><div><strong>AI detected a document mismatch</strong><p>Quantity differs between the Commercial Invoice and Packing List. Review is required before C&F clearance.</p></div><button onClick={() => go("Documents")}>Review mismatch <Icon name="arrow" size={15}/></button></div>
      </section>
    </>}
    <div className="content-grid">
      <section className="panel">
        <div className="panel-title"><div><h2>{role === "C&F Agent" ? "Active clearance assignments" : role === "Administrator" ? "Verification queue" : "Recent trade activity"}</h2><p>Latest updates across your workspace</p></div><button className="text-button">View all <Icon name="arrow" size={14}/></button></div>
        <div className="activity-list">
          {[
            ["Commercial Invoice requires review", "Order TRX-24018 · AI Verification", "12 min ago", "alert", "amber"],
            ["Shipment departed Singapore", "TRK-MSLU-893442 · Ocean Network Express", "2 hours ago", "truck", "blue"],
            ["Quotation received from Ningbo Textiles", "Import Request IR-1039 · Raw cotton", "Yesterday", "file", "green"],
            ["Eastern C&F accepted your assignment", "Order TRX-23974 · Chattogram Port", "Yesterday", "users", "purple"],
          ].map(([title, sub, time, icon, tone]) => <div className="activity" key={title}><span className={`activity-icon ${tone}`}><Icon name={icon}/></span><div><strong>{title}</strong><p>{sub}</p></div><time>{time}</time><button><Icon name="more"/></button></div>)}
        </div>
      </section>
      <aside className="panel attention">
        <div className="panel-title"><div><h2>Needs your attention</h2><p>4 items require action</p></div></div>
        <div className="attention-item"><span className="priority high">HIGH</span><strong>Resolve document mismatch</strong><p>Order TRX-24018</p><button onClick={() => go("Documents")}>Review now</button></div>
        <div className="attention-item"><span className="priority medium">DUE SOON</span><strong>Approve C&F agent proposal</strong><p>Order TRX-23988 · Due tomorrow</p><button onClick={() => go("Clearance")}>View proposal</button></div>
        <div className="attention-item last"><span className="priority low">UPDATE</span><strong>2 new exporter matches</strong><p>Import Request IR-1039</p><button onClick={() => go("Marketplace")}>View matches</button></div>
      </aside>
    </div>
    {showRequest && <div className="modal-backdrop" onClick={() => setShowRequest(false)}><div className="modal" onClick={(e) => e.stopPropagation()}><div className="modal-top"><div><span className="kicker">NEW REQUEST</span><h2>Create an import request</h2></div><button onClick={() => setShowRequest(false)}>×</button></div><label>Product or HS code<input placeholder="e.g. Raw cotton · 5201.00"/></label><div className="form-row"><label>Quantity<input placeholder="100 metric tons"/></label><label>Target delivery<input type="date"/></label></div><label>Destination port<select><option>Chattogram Port, Bangladesh</option><option>Mongla Port, Bangladesh</option></select></label><div className="modal-actions"><button className="secondary" onClick={() => setShowRequest(false)}>Save draft</button><button className="primary" onClick={() => { setShowRequest(false); go("Marketplace"); }}>Find matching exporters</button></div></div></div>}
  </>;
}
