import { useState } from "react";
import { Icon } from "../components/Icon";
import { Badge, PageTitle } from "../components/ui";

export function Clearance() {
  const [tasks, setTasks] = useState([true, true, true, false, false, false]);
  const labels = ["Review complete document set", "Submit Bill of Entry", "Customs assessment received", "Duty & tax payment", "Physical inspection", "Release order issued"];
  return <>
    <PageTitle eyebrow="CLEARANCE CF-1048" title="Customs clearance management" sub="Coordinate tasks, documents, and updates with Eastern C&F Associates." action={<Badge tone="amber">In preparation</Badge>}/>
    <div className="clearance-grid"><section className="panel task-panel"><div className="panel-title"><div><h2>Clearance checklist</h2><p>3 of 6 tasks completed</p></div><strong>50%</strong></div><div className="progress"><i style={{width:`${tasks.filter(Boolean).length / 6 * 100}%`}}/></div>{labels.map((x,i)=><label className={`task ${tasks[i] ? "checked" : ""}`} key={x}><input type="checkbox" checked={tasks[i]} onChange={() => setTasks(tasks.map((v,n)=> n===i ? !v : v))}/><span>{tasks[i] && <Icon name="check" size={14}/>}</span><div><strong>{x}</strong><p>{i < 3 ? `Completed ${i + 18} Jul · Eastern C&F` : i === 3 ? "Waiting for client authorization" : "Blocked by previous task"}</p></div>{i === 3 && <Badge tone="amber">Action needed</Badge>}</label>)}</section>
    <aside className="panel clearance-side"><h2>Transaction details</h2><dl><div><dt>Order</dt><dd>TRX-24018</dd></div><div><dt>Importer</dt><dd>Rahman Garments Ltd.</dd></div><div><dt>Product</dt><dd>Raw cotton · HS 5201.00</dd></div><div><dt>Declared value</dt><dd>USD 182,400</dd></div><div><dt>Port</dt><dd>Chattogram</dd></div></dl><div className="document-health"><Icon name="shield"/><div><span>Document health</span><strong>Ready for submission</strong></div><Badge tone="green">Verified</Badge></div><button className="primary full"><Icon name="chat" size={16}/>Open client conversation</button></aside></div>
  </>;
}
