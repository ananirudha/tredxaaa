import { useCallback, useEffect, useState } from "react";
import { Icon } from "../components/Icon";
import { Badge, PageTitle } from "../components/ui";
import { activityLook, dashboardApi, greeting, timeAgo, type ActivityEvent, type DashboardSummary } from "../lib/dashboard";
import { ReviewQueue } from "./ReviewQueue";
import { RequestModal } from "../components/TradeForms";
import { STAGE_LABELS, STATUS_LABELS, STATUS_TONES, type Milestone } from "../lib/shipments";
import type { Page, Role } from "../types";

// The other workspaces are not built yet. Their cards keep the design's sample figures and say so.
const sampleStatsByRole: Record<Exclude<Role, "Importer" | "C&F Agent">, [string, string, string, string][]> = {
  Exporter: [["Active quotations", "18", "6 awaiting reply", "file"], ["Confirmed orders", "9", "+12% this quarter", "box"], ["In transit", "7", "2 arriving soon", "truck"], ["Buyer matches", "34", "11 high compatibility", "users"]],
  Administrator: [["Platform users", "2,486", "+8.4% this month", "users"], ["Pending verification", "38", "12 high priority", "shield"], ["Active trades", "624", "$18.2M declared value", "box"], ["AI reviews", "1,204", "96.8% processed", "sparkle"]],
};

const LEVEL_CLASS = { HIGH: ["high", "HIGH"], DUE_SOON: ["medium", "DUE SOON"], UPDATE: ["low", "UPDATE"] } as const;
const ISSUE_BUTTON = { MISMATCH: "Review mismatch", NEEDS_REVIEW: "Check values", UNREADABLE: "Upload a clearer copy" } as const;
const ACTION_BUTTON = { mismatch: "Review now", unreadable: "Re-upload", needs_review: "Check now", missing_documents: "Upload", unconfirmed_conditions: "Confirm", review_payment: "View", clearance_blocked: "Open" } as const;

function stepDate(stage: Milestone): string {
  if (stage.status === "COMPLETED" && stage.completed_at) return new Date(stage.completed_at).toLocaleDateString(undefined, { day: "numeric", month: "short" });
  return { PENDING: "Pending", IN_PROGRESS: "In progress", COMPLETED: "Done", BLOCKED: "Blocked", NOT_APPLICABLE: "Not needed" }[stage.status];
}

function plural(n: number, word: string) {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

export function Overview({ role, userName, go, openDocuments, openClearance }: { role: Role; userName: string; go: (p: Page) => void; openDocuments: (shipmentId: string) => void; openClearance: (shipmentId: string) => void }) {
  const [showRequest, setShowRequest] = useState(false);
  const firstName = userName.split(" ")[0] || "there";
  const importer = role === "Importer";
  return <>
    <PageTitle title={`${greeting()}, ${firstName}`} sub={importer ? "Here’s what’s happening with your international trade operations." : `Here’s a summary of your ${role.toLowerCase()} workspace today.`} action={role === "C&F Agent" ? undefined : <button className="primary" onClick={() => setShowRequest(true)}><Icon name="plus" size={17}/>{importer ? "New import request" : role === "Exporter" ? "Add product" : "Invite user"}</button>}/>
    {importer ? <ImporterOverview go={go} openDocuments={openDocuments} openClearance={openClearance}/> : role === "C&F Agent" ? <ReviewQueue/> : <SampleOverview role={role}/>}
    {showRequest && importer && <RequestModal onClose={() => setShowRequest(false)} onSaved={() => { setShowRequest(false); go("Requests"); }}/>}
    {showRequest && !importer && <div className="modal-backdrop" onClick={() => setShowRequest(false)}><div className="modal" role="dialog" aria-labelledby="new-request-title" onClick={(e) => e.stopPropagation()}>
      <div className="modal-top"><div><span className="kicker">COMING SOON</span><h2 id="new-request-title">Not available yet</h2></div><button onClick={() => setShowRequest(false)} aria-label="Close">×</button></div>
      <p className="modal-note">This workspace is not built yet.</p>
      <div className="modal-actions"><button className="secondary" onClick={() => setShowRequest(false)}>Close</button></div>
    </div></div>}
  </>;
}

function ImporterOverview({ go, openDocuments, openClearance }: { go: (p: Page) => void; openDocuments: (shipmentId: string) => void; openClearance: (shipmentId: string) => void }) {
  const [data, setData] = useState<DashboardSummary | null>(null);
  const [activity, setActivity] = useState<ActivityEvent[] | null>(null);
  const [activityLimit, setActivityLimit] = useState(5);
  const [moreActivity, setMoreActivity] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(() => {
    setError("");
    dashboardApi.summary().then(setData).catch((e: Error) => setError(e.message || "Could not load your dashboard."));
  }, []);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    dashboardApi.activity(activityLimit).then((page) => { setActivity(page.items); setMoreActivity(Boolean(page.next_cursor)); }).catch(() => setActivity([]));
  }, [activityLimit]);

  if (error) return <div className="panel empty-state" role="alert"><Icon name="alert"/><h2>Could not load your dashboard</h2><p>{error}</p><button className="secondary" onClick={load}>Try again</button></div>;

  const s = data?.stats;
  const health = s?.document_health;
  const stats: [string, string, string, string][] = s && health ? [
    ["Active imports", String(s.active_imports.count), s.active_imports.added_this_month ? `${s.active_imports.added_this_month} added this month` : "None added this month", "box"],
    ["In transit", String(s.in_transit.count), s.in_transit.arriving_soon ? `${s.in_transit.arriving_soon} arriving in ${s.in_transit.arriving_soon_days} days` : "None arriving this week", "truck"],
    ["Document health", health.percent === null ? "—" : `${health.percent}%`, health.percent === null ? "No documents needed yet" : health.needs_attention ? `${plural(health.needs_attention, "document")} need attention` : `${health.ready} of ${health.needed} ready`, "file"],
    ["Open requests", s.open_requests.available ? String(s.open_requests.count ?? 0) : "—", [s.open_requests.drafts ? `${s.open_requests.drafts} draft${s.open_requests.drafts === 1 ? "" : "s"}` : "", s.open_requests.active_orders ? `${s.open_requests.active_orders} active order${s.open_requests.active_orders === 1 ? "" : "s"}` : ""].filter(Boolean).join(" · ") || "No drafts or active orders", "search"],
  ] : [["Active imports", "…", "Loading", "box"], ["In transit", "…", "Loading", "truck"], ["Document health", "…", "Loading", "file"], ["Open requests", "…", "Loading", "search"]];

  const priority = data?.priority;
  const issue = priority?.issue;
  const stages = priority?.shipment.timeline.stages ?? [];
  const current = priority?.shipment.timeline.current_stage;

  return <>
    <section className="stats-grid" aria-busy={!data}>
      {stats.map(([label, value, note, icon], i) => <article className="stat-card" key={label}><div className={`stat-icon c${i}`}><Icon name={icon}/></div><div><span>{label}</span><strong>{value}</strong><small>{note}</small></div>{i === 2 && <div className="mini-ring" aria-hidden="true">{health?.percent ?? "—"}</div>}</article>)}
    </section>

    {data && (priority ? <section className="journey-card">
      <div className="card-heading"><div><span className="kicker">PRIORITY TRADE</span><h2>{priority.shipment.title}</h2><p>{[priority.shipment.reference, priority.shipment.port_of_discharge || priority.shipment.destination].filter(Boolean).join(" · ")}</p></div>
        {issue ? <Badge tone="amber">Action required</Badge> : <Badge tone={STATUS_TONES[priority.shipment.status]}>{STATUS_LABELS[priority.shipment.status]}</Badge>}</div>
      <div className="journey">
        {stages.map((stage, i) => {
          const done = stage.status === "COMPLETED" || stage.status === "NOT_APPLICABLE";
          return <div className={`journey-step ${done ? "done" : stage.stage === current ? "current" : ""}`} key={stage.stage}><div className="step-line"/><div className="step-dot">{done ? <Icon name="check" size={13}/> : i + 1}</div><strong>{STAGE_LABELS[stage.stage]}</strong><span>{stepDate(stage)}</span></div>;
        })}
      </div>
      {issue ? <div className="mismatch-banner"><span className="alert-icon"><Icon name="alert"/></span><div><strong>{issue.severity === "MISMATCH" ? `Document mismatch: ${issue.title}` : issue.title}</strong><p>{issue.message}{issue.count > 1 ? ` ${issue.count - 1} more to look at.` : ""}{issue.severity === "MISMATCH" ? " Fix this before C&F clearance." : ""}</p></div><button onClick={() => openDocuments(priority.shipment.id)}>{ISSUE_BUTTON[issue.severity]} <Icon name="arrow" size={15}/></button></div>
        : <p className="journey-note">Documents {priority.readiness_percent}% ready. <button className="text-button" onClick={() => openDocuments(priority.shipment.id)}>Open documents <Icon name="arrow" size={14}/></button></p>}
    </section> : <section className="journey-card journey-empty">
      <div className="card-heading"><div><span className="kicker">PRIORITY TRADE</span><h2>No priority shipment yet</h2><p>Mark one shipment as priority to follow its progress here.</p></div><button className="secondary" onClick={() => go("Shipments")}>Go to shipments</button></div>
    </section>)}

    <div className="content-grid">
      <section className="panel">
        <div className="panel-title"><div><h2>Recent trade activity</h2><p>Latest updates across your workspace</p></div>{moreActivity && activityLimit < 20 && <button className="text-button" onClick={() => setActivityLimit(20)}>View more <Icon name="arrow" size={14}/></button>}</div>
        <div className="activity-list">
          {activity === null && <p className="panel-empty">Loading activity…</p>}
          {activity?.length === 0 && <p className="panel-empty">Nothing yet. Activity appears here when you create shipments and upload documents.</p>}
          {activity?.map((event) => {
            const [icon, tone] = activityLook(event.event_type);
            const toDocuments = event.event_type.startsWith("document") || event.event_type.startsWith("verification");
            return <div className="activity" key={event.id}><span className={`activity-icon ${tone}`}><Icon name={icon}/></span><div><strong>{event.description}</strong><p>{[event.shipment_reference, event.actor_label].filter(Boolean).join(" · ")}</p></div><time dateTime={event.occurred_at} title={new Date(event.occurred_at).toLocaleString()}>{timeAgo(event.occurred_at)}</time>
              {event.shipment_id ? <button aria-label={toDocuments ? "Open documents" : "Open shipments"} onClick={() => toDocuments ? openDocuments(event.shipment_id!) : go("Shipments")}><Icon name="arrow" size={14}/></button> : <span/>}</div>;
          })}
        </div>
      </section>
      <aside className="panel attention">
        <div className="panel-title"><div><h2>Needs your attention</h2><p>{!data ? "Checking…" : data.attention_total ? `${plural(data.attention_total, "item")} ${data.attention_total === 1 ? "requires" : "require"} action` : "Nothing needs action right now"}</p></div></div>
        {data?.attention.map((item, i) => {
          const [cls, label] = LEVEL_CLASS[item.level];
          return <div className={`attention-item ${i === data.attention.length - 1 ? "last" : ""}`} key={`${item.shipment_id}-${item.kind}`}><span className={`priority ${cls}`}>{label}</span><strong>{item.title}</strong><p>{item.detail}</p><button onClick={() => item.page === "Documents" ? openDocuments(item.shipment_id) : item.page === "Clearance" ? openClearance(item.shipment_id) : go(item.page)}>{ACTION_BUTTON[item.kind]}</button></div>;
        })}
        {data && data.attention_total > data.attention.length && <p className="panel-empty">{data.attention_total - data.attention.length} more on the Documents page.</p>}
      </aside>
    </div>
  </>;
}

function SampleOverview({ role }: { role: Exclude<Role, "Importer" | "C&F Agent"> }) {
  return <>
    <p className="sample-note">Sample figures. The {role} workspace is not built yet.</p>
    <section className="stats-grid">
      {sampleStatsByRole[role].map(([label, value, note, icon], i) => <article className="stat-card" key={label}><div className={`stat-icon c${i}`}><Icon name={icon}/></div><div><span>{label}</span><strong>{value}</strong><small>{note}</small></div></article>)}
    </section>
  </>;
}
