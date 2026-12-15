import { Icon } from "../components/Icon";
import { Badge, PageTitle } from "../components/ui";

export function Shipments() {
  const steps = ["Order confirmed", "Cargo prepared", "Shipment booked", "Dispatched", "In transit", "Arrived at port", "Customs clearance", "Released", "Delivered"];
  return <>
    <PageTitle eyebrow="SHIPMENT TRACKING" title="Chattogram-bound shipment" sub="Live operational view for order TRX-24018." action={<button className="secondary">Download shipment report</button>}/>
    <div className="shipment-summary"><div><span>SHIPMENT ID</span><strong>SHP-24018-BD</strong></div><div><span>TRACKING NUMBER</span><strong>MSLU 8934421</strong></div><div><span>CARRIER</span><strong>Maersk Line</strong></div><div><span>ESTIMATED ARRIVAL</span><strong>24 Jul 2025</strong></div><Badge tone="blue">In transit</Badge></div>
    <div className="shipment-grid">
      <section className="map-card"><div className="map-top"><div><span>NINGBO</span><strong>CN NGB</strong></div><div className="route-line"><i/><span className="ship"><Icon name="ship" size={16}/></span><i/></div><div className="right"><span>CHATTOGRAM</span><strong>BD CGP</strong></div></div><div className="map-visual"><div className="continent c-one"/><div className="continent c-two"/><svg viewBox="0 0 600 220" preserveAspectRatio="none"><path d="M70 70 C190 30 300 190 510 130" fill="none" stroke="#176b87" strokeWidth="3" strokeDasharray="7 6"/><circle cx="70" cy="70" r="7" fill="#176b87"/><circle cx="510" cy="130" r="9" fill="#fff" stroke="#176b87" strokeWidth="4"/></svg><div className="vessel-label"><Icon name="ship" size={16}/><div><strong>Current vessel position</strong><span>Singapore Strait · updated 2h ago</span></div></div></div><div className="data-notice"><Icon name="alert" size={15}/><span>Carrier data · last sync 10:42 BST. Position is approximate.</span></div></section>
      <aside className="agent-card panel"><span className="kicker">ASSIGNED C&F AGENT</span><div className="agent-profile"><div className="avatar large">EC</div><div><strong>Eastern C&F Associates</strong><p>Chattogram, Bangladesh</p></div></div><div className="agent-status"><Badge tone="green">License documents reviewed</Badge></div><div className="agent-contact"><span>Primary contact</span><strong>Mahmud Hasan</strong><p>Assignment CF-1048</p></div><button className="secondary full"><Icon name="chat" size={16}/>Message agent</button></aside>
    </div>
    <section className="panel timeline-panel"><div className="panel-title"><div><h2>Shipment milestones</h2><p>End-to-end movement and clearance progress</p></div><span>5 of 9 completed</span></div><div className="shipment-timeline">{steps.map((x, i) => <div className={`${i < 5 ? "done" : i === 5 ? "next" : ""}`} key={x}><span>{i < 5 ? <Icon name="check" size={13}/> : i + 1}</span><strong>{x}</strong><small>{i < 5 ? ["18 Jun", "25 Jun", "28 Jun", "2 Jul", "Now"][i] : i === 5 ? "Est. 24 Jul" : "Pending"}</small></div>)}</div></section>
  </>;
}
