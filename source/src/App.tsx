import { useCallback, useEffect, useState } from "react";
import { CfWorkspace } from "./CfWorkspace";
import { DocumentVerification } from "./DocumentVerification";
import { AssignAgentModal, ImporterClearanceProgress } from "./ImporterClearance";
import { AdminAI, AdminAudit, AdminConfig, AdminOverview, AdminReports, AdminTrades, AdminUsers, AdminVerification } from "./admin";
import { errorText, formatDate, notificationsApi, startPolling, tradeApi, type Agent, type ExporterRequest, type Notification, type NotificationPreference } from "./tradeApi";
import { BusinessDashboard, ChangePassword, MockOTPVerification, RegistrationFlow, RenewalPage, VerificationStatus, type BusinessRole } from "./TradexaBusiness";
import { emailError, personNameError } from "./validation";
import { applicationsApi, authApi, isOtpRequired, usersApi, type ApplicationStatus, type Role, type TokenResponse } from "./api";
import { useAuth, type RegistrationDraft } from "./auth";
type Page = "Overview" | "Marketplace" | "Agents" | "Orders" | "Documents" | "Clearance" | "Shipments" | "Messages" | "Notifications" | "Compliance" | "Settings" | "Business Verification" | "Renewal" | "Verification Status" | "BuyerRequests"
  | "AdminOverview" | "AdminUsers" | "AdminVerification" | "AdminTrades" | "AdminReports" | "AdminAI" | "AdminAudit" | "AdminConfig";
/** Optional record to open on the page being navigated to (from notifications and cross-links). */
type Focus = { id?: string; requestId?: string; action?: string };
const PAGES: Page[] = ["Overview", "Marketplace", "Agents", "Orders", "Documents", "Clearance", "Shipments", "Messages", "Notifications", "Compliance", "Settings", "Business Verification", "Renewal", "Verification Status", "BuyerRequests", "AdminOverview", "AdminUsers", "AdminVerification", "AdminTrades", "AdminReports", "AdminAI", "AdminAudit", "AdminConfig"];
function pageFromLink(page: string | undefined): Page {
  if (page === "Dashboard") return "Overview";
  if (page === "Registration") return "Business Verification";
  return PAGES.includes(page as Page) ? page as Page : "Notifications";
}

type GoogleIdentityResponse = { credential?: string };
type GoogleIdentityClient = {
  initialize: (options: { client_id: string; callback: (response: GoogleIdentityResponse) => void }) => void;
  prompt: () => void;
};

declare global {
  interface Window {
    google?: { accounts: { id: GoogleIdentityClient } };
  }
}

let googleIdentityScript: Promise<void> | undefined;

function loadGoogleIdentityScript(): Promise<void> {
  if (window.google) return Promise.resolve();
  if (!googleIdentityScript) {
    googleIdentityScript = new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src = "https://accounts.google.com/gsi/client";
      script.async = true;
      script.onload = () => resolve();
      script.onerror = () => {
        googleIdentityScript = undefined;
        reject(new Error("Google sign-in could not be loaded."));
      };
      document.head.appendChild(script);
    });
  }
  return googleIdentityScript.then(() => {
    if (!window.google) {
      googleIdentityScript = undefined;
      throw new Error("Google sign-in did not initialize. Please try again.");
    }
  });
}

function isGoogleAuthUser(value: unknown): value is { name: string; email: string; role: Role } {
  if (!value || typeof value !== "object") return false;
  const user = value as Record<string, unknown>;
  return typeof user.name === "string" &&
    typeof user.email === "string" &&
    typeof user.role === "string" &&
    Object.prototype.hasOwnProperty.call(roleNavigation, user.role);
}

const icons: Record<string, React.ReactNode> = {
  grid: <><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/></>,
  search: <><circle cx="11" cy="11" r="7"/><path d="m20 20-4-4"/></>,
  file: <><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8Z"/><path d="M14 2v6h6M8 13h8M8 17h5"/></>,
  box: <><path d="m21 8-9-5-9 5 9 5 9-5Z"/><path d="m3 8 9 5 9-5M3 8v8l9 5 9-5V8M12 13v8"/></>,
  truck: <><path d="M10 17h4V5H2v12h3M14 9h4l4 4v4h-3"/><circle cx="7.5" cy="17.5" r="2.5"/><circle cx="16.5" cy="17.5" r="2.5"/></>,
  ship: <><path d="M12 2v6M8 5h8"/><path d="M4 12 6 8h12l2 4-2 7H6l-2-7Z"/><path d="m2 20 2 1 4-1 4 1 4-1 4 1 2-1M7 12h10"/></>,
  users: <><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75"/></>,
  chat: <><path d="M21 15a4 4 0 0 1-4 4H8l-5 3V7a4 4 0 0 1 4-4h10a4 4 0 0 1 4 4Z"/><path d="M8 9h8M8 13h5"/></>,
  shield: <><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10Z"/><path d="m9 12 2 2 4-4"/></>,
  bell: <><path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9M10 21h4"/></>,
  settings: <><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .34 1.88l.06.06-2.83 2.83-.06-.06A1.7 1.7 0 0 0 15 19.4a1.7 1.7 0 0 0-1 .6 1.7 1.7 0 0 0-.4 1.1V21H9.6v-.09A1.7 1.7 0 0 0 8.55 19.4a1.7 1.7 0 0 0-1.88.34l-.06.06-2.83-2.83.06-.06A1.7 1.7 0 0 0 4.6 15a1.7 1.7 0 0 0-1.6-1H3v-4h.09A1.7 1.7 0 0 0 4.6 8.55a1.7 1.7 0 0 0-.34-1.88l-.06-.06 2.83-2.83.06.06A1.7 1.7 0 0 0 9 4.6a1.7 1.7 0 0 0 1-1.6V3h4v.09A1.7 1.7 0 0 0 15.45 4.6a1.7 1.7 0 0 0 1.88-.34l.06-.06 2.83 2.83-.06.06A1.7 1.7 0 0 0 19.4 9c.15.6.6 1.06 1.2 1.3H21v4h-.09A1.7 1.7 0 0 0 19.4 15Z"/></>,
  logout: <><path d="M10 17l5-5-5-5"/><path d="M15 12H3"/><path d="M14 3h5a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-5"/></>,
  plus: <path d="M12 5v14M5 12h14"/>,
  arrow: <path d="m9 18 6-6-6-6"/>,
  more: <><circle cx="5" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/></>,
  upload: <><path d="M12 16V4M7 9l5-5 5 5"/><path d="M20 15v5H4v-5"/></>,
  sparkle: <><path d="m12 3 1.4 4.1L17.5 8.5l-4.1 1.4L12 14l-1.4-4.1-4.1-1.4 4.1-1.4L12 3Z"/><path d="m19 15 .7 2.3L22 18l-2.3.7L19 21l-.7-2.3L16 18l2.3-.7L19 15Z"/></>,
  check: <path d="m5 12 4 4L19 6"/>,
  alert: <><path d="M12 9v4M12 17h.01"/><path d="M10.3 3.4 2.5 17a2 2 0 0 0 1.7 3h15.6a2 2 0 0 0 1.7-3L13.7 3.4a2 2 0 0 0-3.4 0Z"/></>,
  map: <><path d="M20 10c0 5-8 12-8 12S4 15 4 10a8 8 0 1 1 16 0Z"/><circle cx="12" cy="10" r="2.5"/></>,
};

function Icon({ name, size = 18 }: { name: string; size?: number }) {
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">{icons[name]}</svg>;
}

function PasswordField({ label, value, onChange, placeholder, autoComplete, minLength }: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  autoComplete?: string;
  minLength?: number;
}) {
  const [visible, setVisible] = useState(false);
  return <label>{label}<div className="password-input">
    <input type={visible ? "text" : "password"} value={value} onChange={(event) => onChange(event.target.value)} placeholder={placeholder} autoComplete={autoComplete} minLength={minLength} required/>
    <button type="button" onClick={() => setVisible(!visible)} aria-label={visible ? "Hide password" : "Show password"} aria-pressed={visible}>{visible ? "Hide" : "Show"}</button>
  </div></label>;
}

const roleNavigation: Record<Role, { label: string; page: Page; icon: string }[]> = {
  Importer: [
    { label: "Overview", page: "Overview", icon: "grid" }, { label: "Find Exporters", page: "Marketplace", icon: "search" },
    { label: "Import Requests", page: "Orders", icon: "file" }, { label: "Orders", page: "Orders", icon: "box" },
    { label: "Document Center", page: "Documents", icon: "file" }, { label: "Find C&F Agents", page: "Agents", icon: "users" },
    { label: "Shipment Tracking", page: "Shipments", icon: "truck" }, { label: "Messages", page: "Messages", icon: "chat" },
    { label: "Compliance AI", page: "Compliance", icon: "shield" },
    { label: "Business Verification", page: "Business Verification", icon: "shield" },
    { label: "Annual Renewal", page: "Renewal", icon: "file" },
  ],
  Exporter: [
    { label: "Overview", page: "Overview", icon: "grid" }, { label: "My Products", page: "Orders", icon: "box" },
    { label: "Find Importers", page: "Marketplace", icon: "search" }, { label: "Buyer Requests", page: "BuyerRequests", icon: "file" },
    { label: "Quotations", page: "Orders", icon: "file" }, { label: "Document Center", page: "Documents", icon: "file" },
    { label: "Find C&F Agents", page: "Agents", icon: "users" }, { label: "C&F Coordination", page: "Clearance", icon: "shield" },
    { label: "Shipment Tracking", page: "Shipments", icon: "truck" },
    { label: "Messages", page: "Messages", icon: "chat" },
    { label: "Business Verification", page: "Business Verification", icon: "shield" },
    { label: "Annual Renewal", page: "Renewal", icon: "file" },
  ],
  "C&F Agent": [
    { label: "Overview", page: "Overview", icon: "grid" },
    { label: "Clearance Management", page: "Clearance", icon: "shield" }, { label: "Document Review", page: "Documents", icon: "file" },
    { label: "Client Management", page: "Marketplace", icon: "users" }, { label: "Shipment Tracking", page: "Shipments", icon: "truck" },
    { label: "Messages", page: "Messages", icon: "chat" },
    { label: "Business Verification", page: "Business Verification", icon: "shield" },
    { label: "Annual Renewal", page: "Renewal", icon: "file" },
  ],
  Administrator: [
    { label: "Overview", page: "AdminOverview", icon: "grid" }, { label: "User Management", page: "AdminUsers", icon: "users" },
    { label: "Business Verification", page: "AdminVerification", icon: "shield" }, { label: "Trade Monitoring", page: "AdminTrades", icon: "box" },
    { label: "Reports & Analytics", page: "AdminReports", icon: "file" }, { label: "AI System Monitoring", page: "AdminAI", icon: "sparkle" },
    { label: "Audit Logs", page: "AdminAudit", icon: "file" }, { label: "Configuration", page: "AdminConfig", icon: "settings" },
  ],
  Developer: [
    { label: "Overview", page: "Overview", icon: "grid" }, { label: "Marketplace", page: "Marketplace", icon: "search" },
    { label: "C&F Agents", page: "Agents", icon: "users" }, { label: "Orders", page: "Orders", icon: "box" },
    { label: "Documents", page: "Documents", icon: "file" }, { label: "Clearance", page: "Clearance", icon: "shield" },
    { label: "Shipments", page: "Shipments", icon: "truck" }, { label: "Messages", page: "Messages", icon: "chat" },
    { label: "Compliance", page: "Compliance", icon: "shield" }, { label: "Business Verification", page: "Business Verification", icon: "shield" },
    { label: "Verification Status", page: "Verification Status", icon: "shield" }, { label: "Renewal", page: "Renewal", icon: "file" },
    { label: "Application Admin", page: "AdminVerification", icon: "shield" },
  ],
};

const journey = [
  ["Request created", "12 Jun"], ["Exporter matched", "13 Jun"], ["Order confirmed", "18 Jun"],
  ["Documents review", "Today"], ["C&F clearance", "Next"], ["Shipment delivery", "Pending"],
];

const statsByRole: Record<Role, [string, string, string, string][]> = {
  Importer: [["Active imports", "12", "+2 this month", "box"], ["In transit", "5", "3 arriving soon", "truck"], ["Document health", "87%", "4 need attention", "file"], ["Open requests", "8", "21 new matches", "search"]],
  Exporter: [["Active quotations", "18", "6 awaiting reply", "file"], ["Confirmed orders", "9", "+12% this quarter", "box"], ["In transit", "7", "2 arriving soon", "truck"], ["Buyer matches", "34", "11 high compatibility", "users"]],
  "C&F Agent": [["Active assignments", "24", "6 due this week", "box"], ["At customs", "8", "2 need attention", "shield"], ["Documents to review", "13", "5 received today", "file"], ["Clients", "17", "3 new this month", "users"]],
  Administrator: [["Platform users", "2,486", "+8.4% this month", "users"], ["Pending verification", "38", "12 high priority", "shield"], ["Active trades", "624", "$18.2M declared value", "box"], ["AI reviews", "1,204", "96.8% processed", "sparkle"]],
  Developer: [["Platform users", "2,486", "+8.4% this month", "users"], ["Pending verification", "38", "12 high priority", "shield"], ["Active trades", "624", "$18.2M declared value", "box"], ["AI reviews", "1,204", "96.8% processed", "sparkle"]],
};

function Badge({ tone = "blue", children }: { tone?: string; children: React.ReactNode }) {
  return <span className={`badge ${tone}`}><span className="badge-dot"/>{children}</span>;
}

function Header({ role, userName, photo, unread, onMenu, onNavigate }: { role: Role; userName: string; photo: string; unread: number; onMenu: () => void; onNavigate: (page: Page) => void }) {
  const initials = userName.split(" ").filter(Boolean).slice(0, 2).map((part) => part[0]).join("").toUpperCase() || "TX";
  return <header className="topbar">
    <button className="mobile-menu" onClick={onMenu}><Icon name="grid"/></button>
    <div className="searchbox"><Icon name="search" size={17}/><input placeholder="Search shipments, orders, documents..."/><kbd>⌘ K</kbd></div>
    <div className="top-actions">
      <button className="icon-button" title="Messages" aria-label="Open messages" onClick={() => onNavigate("Messages")}><Icon name="chat"/></button>
      <button className="icon-button" title="Notifications" aria-label={unread ? `Open notifications (${unread} unread)` : "Open notifications"} onClick={() => onNavigate("Notifications")}><Icon name="bell"/>{unread > 0 && <span className="tiny-dot"/>}</button>
      <div className="profile-wrap">
        <div className="profile">
          {photo ? <img className="avatar profile-photo" src={photo} alt="Profile"/> : <div className="avatar">{initials}</div>}<div><strong>{userName}</strong><span>{role}</span></div>
        </div>
      </div>
    </div>
  </header>;
}

const developerViewRoles: Role[] = ["Developer", "Importer", "Exporter", "C&F Agent"];

function Sidebar({ role, page, setPage, open, close, onLogout, onViewAs, unread }: { role: Role; page: Page; setPage: (p: Page) => void; open: boolean; close: () => void; onLogout: () => void; onViewAs?: (role: Role) => void; unread: number }) {
  return <aside className={`sidebar ${open ? "open" : ""}`}>
    <button className="logo" onClick={() => setPage("Overview")}><span className="logo-mark"><span/><span/><span/></span><span>Trade<strong>xa</strong></span></button>
    {onViewAs
      ? <label className="workspace-label workspace-switch"><span>VIEW DASHBOARD AS</span><select value={role} onChange={(event) => { onViewAs(event.target.value as Role); close(); }}>{developerViewRoles.map((option) => <option key={option} value={option}>{option}</option>)}</select></label>
      : <div className="workspace-label"><span>WORKSPACE</span><strong>{role}</strong></div>}
    <nav>
      {roleNavigation[role].map((item, i) => <button key={i} className={page === item.page ? "active" : ""} onClick={() => { setPage(item.page); close(); }}><Icon name={item.icon}/><span>{item.label}</span></button>)}
    </nav>
    <div className="sidebar-bottom">
      <button className={page === "Notifications" ? "active" : ""} onClick={() => { setPage("Notifications"); close(); }}><Icon name="bell"/><span>Notifications</span>{unread > 0 && <em>{unread > 99 ? "99+" : unread}</em>}</button>
      <button className={page === "Settings" ? "active" : ""} onClick={() => { setPage("Settings"); close(); }}><Icon name="settings"/><span>Settings</span></button>
      <button className="sidebar-logout" onClick={onLogout}><Icon name="logout"/><span>Log out</span></button>
      <div className="help-card"><span><Icon name="sparkle" size={15}/></span><strong>Need assistance?</strong><p>Our trade experts are here to help.</p><button>Visit Help Center</button></div>
    </div>
  </aside>;
}

function PageTitle({ eyebrow, title, sub, action }: { eyebrow?: string; title: string; sub: string; action?: React.ReactNode }) {
  return <div className="page-title"><div>{eyebrow && <div className="eyebrow">{eyebrow}</div>}<h1>{title}</h1><p>{sub}</p></div>{action}</div>;
}

function Overview({ role, userName, go, verificationPending }: { role: Role; userName: string; go: (p: Page) => void; verificationPending?: boolean }) {
  const [showRequest, setShowRequest] = useState(false);
  return <>
    <PageTitle title="Greetings!" sub={role === "Importer" ? "Here’s what’s happening with your international trade operations." : `Here’s a summary of your ${role.toLowerCase()} workspace today.`} action={<button className="primary" onClick={() => setShowRequest(true)}><Icon name="plus" size={17}/>{role === "Importer" ? "New import request" : role === "Exporter" ? "Add product" : role === "C&F Agent" ? "New assignment" : "Invite user"}</button>}/>
    {verificationPending && <section className="dashboard-verification-notice" role="status"><div><strong>Your business application is under verification</strong><p>Registration and payment are complete. Our team is reviewing your application and may take up to 24 hours.</p></div><span>24-hour review</span></section>}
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

const exporters = [
  { initials: "NT", name: "Ningbo Textile Materials Co.", place: "Zhejiang, China", score: 94, products: "Raw cotton · Cotton yarn", reason: "Matches your HS code, target volume, and preferred delivery window.", years: "11 years trading", orders: "Profile documents submitted" },
  { initials: "AT", name: "Anatolia Textile Exports", place: "Izmir, Türkiye", score: 89, products: "Organic cotton · Combed yarn", reason: "Strong product fit and holds requested organic certification.", years: "8 years trading", orders: "Profile documents submitted" },
  { initials: "GI", name: "Gujarat Industrial Fibres", place: "Ahmedabad, India", score: 86, products: "Raw cotton · Recycled fibre", reason: "Nearby origin, competitive lead time, and matching order quantity.", years: "14 years trading", orders: "Verification review pending" },
];

function Marketplace({ role, go }: { role: Role; go: (p: Page) => void }) {
  const [saved, setSaved] = useState<number[]>([]);
  return <>
    <PageTitle eyebrow="AI MATCHING MARKETPLACE" title={role === "Exporter" ? "Discover qualified importers" : role === "C&F Agent" ? "Client directory" : role === "Administrator" ? "Business directory" : "Find the right export partner"} sub="AI-ranked recommendations based on your trade request, product needs, and delivery preferences." action={<button className="primary"><Icon name="plus" size={17}/>Create trade request</button>}/>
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

const docs = [
  ["Commercial Invoice", "CI-24018-v2.pdf", "Mismatch Detected", "red", "Required"],
  ["Detailed Packing List", "packing-list-final.pdf", "Verified", "green", "Required"],
  ["Letter of Credit (LC)", "LC-0098734.pdf", "Verified", "green", "Required"],
  ["Insurance Cover Note", "insurance-cover.pdf", "Processing", "blue", "Conditional"],
  ["Certificate of Origin", "—", "Not Uploaded", "slate", "Required"],
  ["Phytosanitary Certificate", "—", "Not Applicable", "grey", "Not applicable"],
];

function Documents() {
  const [selected, setSelected] = useState(0);
  const [resolved, setResolved] = useState(false);
  const [showPayment, setShowPayment] = useState(false);
  const [reviewPaid, setReviewPaid] = useState(false);
  const [paymentMethod, setPaymentMethod] = useState("card");
  return <>
    <PageTitle eyebrow="ORDER TRX-24018" title="Document Center" sub="Every uploaded document is checked by AI within minutes. Human expert review is available as a paid, per-document service." action={<button className="primary"><Icon name="upload" size={17}/>Upload documents</button>}/>
    <div className="doc-progress"><div><span>Document readiness</span><strong>4 of 6 required documents ready</strong></div><div className="ai-speed"><Icon name="sparkle" size={14}/><span><strong>AI check: typically 2–5 minutes</strong> after upload</span></div><div className="progress"><i style={{width: "67%"}}/></div><span>67%</span></div>
    {reviewPaid && <div className="review-ordered"><span><Icon name="check" size={16}/></span><div><strong>Human review ordered</strong><p>A trade-document specialist will review Commercial Invoice v2. Estimated completion: within 4 business hours.</p></div><Badge tone="green">Payment received</Badge></div>}
    <div className="document-layout">
      <aside className="doc-categories"><h3>Categories</h3>{["Import documents", "Export documents", "Shipment documents", "Product certificates", "Verification reports"].map((x, i) => <button className={i === 0 ? "active" : ""} key={x}><Icon name={i === 4 ? "shield" : "file"}/>{x}<span>{[6,4,3,2,1][i]}</span></button>)}<div className="upload-zone"><Icon name="upload"/><strong>Drop files to upload</strong><span>PDF, JPG or PNG · 20MB max</span></div></aside>
      <section className="doc-list panel"><div className="doc-list-head"><div><h2>Import documents</h2><p>Documents are tailored to this transaction.</p></div><div className="small-search"><Icon name="search"/><input placeholder="Search documents"/></div></div>
        {docs.map((d, i) => <button className={`doc-row ${selected === i ? "selected" : ""}`} onClick={() => setSelected(i)} key={d[0]}><span className={`file-tile ${d[3]}`}><Icon name="file"/></span><div><strong>{d[0]}</strong><p>{d[1]}</p></div><span className={`requirement ${d[4].replace(" ", "-").toLowerCase()}`}>{d[4]}</span><Badge tone={resolved && i === 0 ? "green" : d[3]}>{resolved && i === 0 ? "Verified" : d[2]}</Badge><Icon name="arrow" size={15}/></button>)}
      </section>
      <aside className="verification-panel">
        <div className="verify-head"><span className={resolved ? "success-symbol" : "warning-symbol"}><Icon name={resolved ? "check" : "alert"}/></span><div><span>AI VERIFICATION</span><h2>{resolved ? "Mismatch resolved" : "Quantity mismatch"}</h2></div></div>
        {!resolved ? <><p className="verify-summary">The declared quantity is inconsistent across two documents.</p><div className="compare"><div><span>Commercial Invoice</span><strong>98,500 kg</strong><small>Page 1 · Total quantity</small></div><span className="not-equal">≠</span><div><span>Packing List</span><strong>100,000 kg</strong><small>Page 2 · Net weight</small></div></div><div className="confidence"><span>AI confidence</span><strong>98.4%</strong></div><div className="ai-note"><Icon name="sparkle" size={15}/><p>A difference of <strong>1,500 kg</strong> may cause customs valuation delays. Confirm the intended quantity with the exporter.</p></div><button className="primary full" onClick={() => setResolved(true)}>Upload corrected invoice</button><button className="secondary full human-review-button" disabled={reviewPaid} onClick={() => setShowPayment(true)}><span><Icon name={reviewPaid ? "check" : "users"} size={15}/>{reviewPaid ? "Human review ordered" : "Request human review"}</span>{!reviewPaid && <strong>৳200 / check</strong>}</button></> : <><p className="verify-summary">The corrected invoice now matches the detailed packing list.</p><div className="resolution-card"><Icon name="check"/><div><strong>100,000 kg confirmed</strong><p>Cross-document comparison completed across 4 documents.</p></div></div><div className="confidence"><span>AI confidence</span><strong>99.1%</strong></div><button className="primary full">Download verification report</button></>}
        <p className="fineprint">AI verification assists review and does not replace customs or legal assessment.</p>
      </aside>
    </div>
    {showPayment && <div className="modal-backdrop" onClick={() => setShowPayment(false)}><div className="modal payment-modal" onClick={(event) => event.stopPropagation()}>
      <div className="modal-top"><div><span className="kicker">HUMAN DOCUMENT REVIEW</span><h2>Confirm and pay</h2><p>One-time expert review for the selected document.</p></div><button onClick={() => setShowPayment(false)}>×</button></div>
      <div className="review-order"><span className="file-tile red"><Icon name="file"/></span><div><strong>Commercial Invoice</strong><p>CI-24018-v2.pdf · Order TRX-24018</p></div><strong>৳200</strong></div>
      <div className="review-includes"><strong>Service includes</strong><div><span><Icon name="check" size={13}/>Manual document and data review</span><span><Icon name="check" size={13}/>Written findings and correction notes</span><span><Icon name="check" size={13}/>Estimated within 4 business hours</span></div></div>
      <label className="payment-label">Payment method</label>
      <div className="payment-methods">
        <button className={paymentMethod === "card" ? "active" : ""} onClick={() => setPaymentMethod("card")}><span>▰</span><strong>Card</strong><small>Visa or Mastercard</small></button>
        <button className={paymentMethod === "mobile" ? "active" : ""} onClick={() => setPaymentMethod("mobile")}><span>৳</span><strong>Mobile payment</strong><small>bKash or Nagad</small></button>
      </div>
      {paymentMethod === "card" ? <><label>Card number<input placeholder="0000 0000 0000 0000"/></label><div className="form-row"><label>Expiry<input placeholder="MM / YY"/></label><label>CVV<input placeholder="•••"/></label></div></> : <label>Mobile account number<input placeholder="01XXXXXXXXX"/></label>}
      <div className="payment-total"><span>Total due</span><strong>৳200 BDT</strong></div>
      <button className="primary full pay-button" onClick={() => { setReviewPaid(true); setShowPayment(false); }}><Icon name="shield" size={16}/>Pay ৳200 and request review</button>
      <p className="payment-fineprint">This prototype simulates payment. In production, payment details are securely processed by the selected payment provider.</p>
    </div></div>}
  </>;
}

function Shipments() {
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

function Clearance() {
  const [tasks, setTasks] = useState([true, true, true, false, false, false]);
  const labels = ["Review complete document set", "Submit Bill of Entry", "Customs assessment received", "Duty & tax payment", "Physical inspection", "Release order issued"];
  return <>
    <PageTitle eyebrow="CLEARANCE CF-1048" title="Customs clearance management" sub="Coordinate tasks, documents, and updates with Eastern C&F Associates." action={<Badge tone="amber">In preparation</Badge>}/>
    <div className="clearance-grid"><section className="panel task-panel"><div className="panel-title"><div><h2>Clearance checklist</h2><p>3 of 6 tasks completed</p></div><strong>50%</strong></div><div className="progress"><i style={{width:`${tasks.filter(Boolean).length / 6 * 100}%`}}/></div>{labels.map((x,i)=><label className={`task ${tasks[i] ? "checked" : ""}`} key={x}><input type="checkbox" checked={tasks[i]} onChange={() => setTasks(tasks.map((v,n)=> n===i ? !v : v))}/><span>{tasks[i] && <Icon name="check" size={14}/>}</span><div><strong>{x}</strong><p>{i < 3 ? `Completed ${i + 18} Jul · Eastern C&F` : i === 3 ? "Waiting for client authorization" : "Blocked by previous task"}</p></div>{i === 3 && <Badge tone="amber">Action needed</Badge>}</label>)}</section>
    <aside className="panel clearance-side"><h2>Transaction details</h2><dl><div><dt>Order</dt><dd>TRX-24018</dd></div><div><dt>Importer</dt><dd>Rahman Garments Ltd.</dd></div><div><dt>Product</dt><dd>Raw cotton · HS 5201.00</dd></div><div><dt>Declared value</dt><dd>USD 182,400</dd></div><div><dt>Port</dt><dd>Chattogram</dd></div></dl><div className="document-health"><Icon name="shield"/><div><span>Document health</span><strong>Ready for submission</strong></div><Badge tone="green">Verified</Badge></div><button className="primary full"><Icon name="chat" size={16}/>Open client conversation</button></aside></div>
  </>;
}

function Agents({ go, isImporter, requestId }: { go: (p: Page, focus?: Focus) => void; isImporter: boolean; requestId?: string }) {
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState<{ q?: string; station?: string }>({});
  const [station, setStation] = useState("");
  const [page, setPage] = useState(1);
  const [result, setResult] = useState<{ items: Agent[]; total: number; size: number }>();
  const [error, setError] = useState("");
  const [assigning, setAssigning] = useState<Agent>();
  const [ports, setPorts] = useState<string[]>([]);
  useEffect(() => { tradeApi.requirements().then((value) => setPorts(value.ports)).catch(() => undefined); }, []);
  useEffect(() => {
    let active = true;
    tradeApi.agents({ ...query, page, size: 12 })
      .then((value) => { if (active) { setResult(value); setError(""); } })
      .catch((loadError: unknown) => { if (active) setError(errorText(loadError, "C&F agents could not be loaded.")); });
    return () => { active = false; };
  }, [query, page]);
  const pages = result ? Math.max(1, Math.ceil(result.total / result.size)) : 1;
  return <>
    <PageTitle eyebrow="C&F AGENTS" title="Find a clearing & forwarding agent" sub="Verified C&F agencies on Tradexa, with their customs station, licence validity and client ratings."/>
    <form className="agent-search" onSubmit={(event) => { event.preventDefault(); setPage(1); setQuery({ q: search.trim() || undefined, station: station || undefined }); }}>
      <div><Icon name="search"/><input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search agency, city or district"/></div>
      <select value={station} onChange={(event) => setStation(event.target.value)} aria-label="Customs station"><option value="">All customs stations</option>{ports.map((port) => <option key={port}>{port}</option>)}</select>
      <button className="primary">Find agents</button>
    </form>
    {error && <div className="verification-alert" role="alert">{error}</div>}
    <div className="agent-market-head"><div><h2>Verified C&amp;F agents</h2><p>{result ? `${result.total} agenc${result.total === 1 ? "y" : "ies"} found` : "Loading…"}</p></div><div className="verified-note"><Icon name="shield" size={16}/><span>Licence status is shown separately from client ratings.</span></div></div>
    <div className="agent-market-list">
      {result?.items.length === 0 && <p className="verification-empty">No verified C&amp;F agents match. Try another station or search.</p>}
      {result?.items.map((agent) => {
        const initials = agent.company.split(/\s+/).filter(Boolean).slice(0, 2).map((part) => part[0]).join("").toUpperCase();
        return <article className="agent-market-card" key={agent.id}>
          <div className="agent-identity"><div className="company-mark">{initials}</div><div><div className="agent-name"><h3>{agent.company}</h3><Badge tone={agent.licence_valid === false ? "red" : agent.licence_valid ? "green" : "slate"}>{agent.licence_valid === false ? "Licence expired" : agent.licence_valid ? `Licence valid until ${formatDate(agent.licence_expiry_date).split(",")[0]}` : "Licence date not provided"}</Badge></div><p><Icon name="map" size={13}/>{[agent.customs_station, agent.city, agent.district].filter(Boolean).join(" · ") || "Location not provided"}</p></div></div>
          <div className="agent-metrics"><div className="rating-block"><strong><span>★</span> {agent.average_rating !== null ? agent.average_rating.toFixed(1) : "—"}</strong><span>{agent.review_count} client review{agent.review_count === 1 ? "" : "s"}</span></div><div><span>Completed on Tradexa</span><strong>{agent.completed_assignments}</strong><small>customs clearances</small></div></div>
          <div className="agent-market-actions">{isImporter && <button className="primary" onClick={() => setAssigning(agent)}><Icon name="shield" size={15}/>Assign &amp; authorize</button>}</div>
        </article>;
      })}
    </div>
    {result && pages > 1 && <div className="admin-pager"><button className="secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</button><span>Page {page} of {pages}</span><button className="secondary" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next</button></div>}
    {assigning && <AssignAgentModal agent={assigning} initialRequestId={requestId} onClose={() => setAssigning(undefined)} onOpenAssignment={(assignmentId) => { setAssigning(undefined); go("Clearance", { id: assignmentId }); }}/>}
    <div className="price-disclaimer"><Icon name="alert" size={17}/><p><strong>About ratings:</strong> Ratings come from importers who completed a clearance with the agent on Tradexa and are not a guarantee of future performance. Agree fees directly with the agent.</p></div>
  </>;
}

const NOTIFICATION_TONES: Record<string, [string, string]> = {
  application_approved: ["green", "check"], application_rejected: ["red", "alert"], changes_requested: ["amber", "alert"],
  assignment_requested: ["purple", "users"], assignment_accepted: ["green", "users"], assignment_declined: ["red", "users"], assignment_cancelled: ["red", "users"],
  agent_suspended: ["red", "alert"], verification_completed: ["blue", "file"], verification_failed: ["red", "alert"], human_review_update: ["blue", "file"],
  boe_finalized: ["green", "file"], clearance_update: ["blue", "shield"], assignment_completed: ["green", "check"], exporter_link_requested: ["purple", "file"],
  exporter_link_answered: ["blue", "file"], complaint_update: ["amber", "alert"], trade_flag: ["amber", "alert"], licence_expiring: ["amber", "alert"],
};

function Notifications({ go, onUnread }: { go: (p: Page, focus?: Focus) => void; onUnread: (count: number) => void }) {
  const [items, setItems] = useState<Notification[]>([]);
  const [total, setTotal] = useState(0);
  const [unread, setUnread] = useState(0);
  const [page, setPage] = useState(1);
  const [onlyUnread, setOnlyUnread] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [preferences, setPreferences] = useState<NotificationPreference[]>();
  const [showPreferences, setShowPreferences] = useState(false);
  const load = useCallback(async () => {
    try {
      const result = await notificationsApi.list({ unread: onlyUnread || undefined, page, size: 20 });
      setItems(result.items);
      setTotal(result.total);
      setUnread(result.unread);
      onUnread(result.unread);
      setError("");
    } catch (loadError) {
      setError(errorText(loadError, "Notifications could not be loaded."));
    } finally {
      setLoading(false);
    }
  }, [onlyUnread, page, onUnread]);
  useEffect(() => { void load(); return startPolling(() => void load(), 60_000); }, [load]);
  const open = async (item: Notification) => {
    if (!item.read_at) {
      try { await notificationsApi.read(item.id); } catch { /* still navigate */ }
      setItems((current) => current.map((entry) => entry.id === item.id ? { ...entry, read_at: new Date().toISOString() } : entry));
      onUnread(Math.max(0, unread - 1));
      setUnread((count) => Math.max(0, count - 1));
    }
    if (item.link?.page) go(pageFromLink(item.link.page), { id: item.link.id, action: item.link.action });
  };
  const readAll = async () => {
    try { const result = await notificationsApi.readAll(); onUnread(result.unread); await load(); } catch (readError) { setError(errorText(readError)); }
  };
  const togglePreferences = async () => {
    setShowPreferences(!showPreferences);
    if (!preferences) { try { setPreferences(await notificationsApi.preferences()); } catch (loadError) { setError(errorText(loadError)); } }
  };
  const setPreference = async (kind: string, email: boolean) => {
    if (!preferences) return;
    const next = Object.fromEntries(preferences.map((item) => [item.kind, item.kind === kind ? email : item.email]));
    try { setPreferences(await notificationsApi.setPreferences(next)); } catch (saveError) { setError(errorText(saveError)); }
  };
  const pages = Math.max(1, Math.ceil(total / 20));
  return <>
    <PageTitle eyebrow="ACTIVITY" title="Notifications" sub={`${unread} unread notification${unread === 1 ? "" : "s"}`} action={<div className="admin-actions"><button className="secondary" onClick={() => void togglePreferences()}>Email preferences</button><button className="secondary" disabled={unread === 0} onClick={() => void readAll()}>Mark all as read</button></div>}/>
    {error && <div className="verification-alert" role="alert">{error}</div>}
    {showPreferences && <section className="panel notification-preferences"><h2>Email me about</h2><p className="cf-muted">In-app notifications are always on. Security emails (sign-in codes, password resets) are always sent.</p>
      {!preferences ? <p className="cf-muted">Loading…</p> : preferences.map((item) => <label className="cf-confirm" key={item.kind}><input type="checkbox" checked={item.email} onChange={(event) => void setPreference(item.kind, event.target.checked)}/>{item.label}</label>)}</section>}
    <label className="cf-confirm"><input type="checkbox" checked={onlyUnread} onChange={(event) => { setOnlyUnread(event.target.checked); setPage(1); }}/>Show unread only</label>
    <section className="panel notifications-panel">
      {loading ? <p className="verification-empty" role="status">Loading notifications…</p> : items.length === 0 ? <p className="verification-empty">{onlyUnread ? "No unread notifications." : "No notifications yet."}</p>
        : items.map((item) => {
          const [tone, icon] = NOTIFICATION_TONES[item.kind] ?? ["blue", "bell"];
          return <button className={`notification-row ${item.read_at ? "read" : ""}`} key={item.id} onClick={() => void open(item)}>
            <span className={`activity-icon ${tone}`}><Icon name={icon}/></span><div><strong>{item.title}</strong><p>{item.body}</p></div><time>{formatDate(item.created_at)}</time>{!item.read_at && <i/>}
          </button>;
        })}
    </section>
    {pages > 1 && <div className="admin-pager"><button className="secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</button><span>Page {page} of {pages}</span><button className="secondary" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next</button></div>}
  </>;
}

/** Exporters confirm or decline import requests that importers linked to them. */
function BuyerRequests() {
  const [items, setItems] = useState<ExporterRequest[]>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState<string>();
  const load = useCallback(async () => {
    try { setItems(await tradeApi.exporterRequests()); setError(""); } catch (loadError) { setError(errorText(loadError, "Buyer requests could not be loaded.")); setItems([]); }
  }, []);
  useEffect(() => { void load(); return startPolling(() => void load()); }, [load]);
  const answer = async (item: ExporterRequest, confirm: boolean) => {
    if (!confirm && !window.confirm(`Decline ${item.reference} from ${item.importer_company}?`)) return;
    setBusy(item.id);
    try { await tradeApi.answerLink(item.id, confirm); await load(); } catch (answerError) { setError(errorText(answerError)); } finally { setBusy(undefined); }
  };
  return <>
    <PageTitle eyebrow="BUYER REQUESTS" title="Import requests from buyers" sub="Importers on Tradexa name you as the exporter on their import requests. Confirm the ones you are supplying."/>
    {error && <div className="verification-alert" role="alert">{error}</div>}
    <section className="panel">
      {!items ? <p className="verification-empty" role="status">Loading…</p> : items.length === 0 ? <p className="verification-empty">No importer has linked an import request to your business yet.</p>
        : <div className="verification-table-wrap"><table className="verification-table">
          <thead><tr><th>Request</th><th>Importer</th><th>Goods</th><th>Port</th><th>Status</th><th/></tr></thead>
          <tbody>{items.map((item) => <tr key={item.id}>
            <td><strong>{item.reference}</strong><p className="cf-muted">Requested {formatDate(item.requested_at)}</p></td>
            <td>{item.importer_company}</td>
            <td>{item.title}{item.hs_code ? ` · HS ${item.hs_code}` : ""}<p className="cf-muted">From {item.origin_country}</p></td>
            <td>{item.port_of_entry}</td>
            <td><Badge tone={item.link_status === "CONFIRMED" ? "green" : item.link_status === "DECLINED" ? "red" : "amber"}>{item.link_status === "CONFIRMED" ? "Confirmed" : item.link_status === "DECLINED" ? "Declined" : "Awaiting your answer"}</Badge></td>
            <td>{item.link_status === "PENDING_CONFIRMATION" && item.status !== "CANCELLED" && <div className="verification-row-actions"><button className="primary" disabled={busy === item.id} onClick={() => void answer(item, true)}>Confirm</button><button className="text-button" disabled={busy === item.id} onClick={() => void answer(item, false)}>Decline</button></div>}</td>
          </tr>)}</tbody>
        </table></div>}
    </section>
  </>;
}

function Messages() {
  const [draft,setDraft]=useState("");
  const [sent,setSent]=useState<{text:string;time:string}[]>([]);
  const send=()=>{const text=draft.trim();if(!text)return;setSent(v=>[...v,{text,time:"Just now"}]);setDraft("");};
  return <>
    <PageTitle title="Messages" sub="Trade conversations connected to your requests and orders."/>
    <div className="messenger">
      <aside className="conversation-list"><div className="small-search"><Icon name="search"/><input placeholder="Search conversations"/></div>{[["NT","Ningbo Textile Materials","Commercial invoice updated","10:42","2"],["EC","Eastern C&F Associates","We received the corrected file.","09:18",""],["AT","Anatolia Textile Exports","Quotation QT-1044","Yesterday",""],["MS","Maersk Support","Shipment status update","Mon",""]].map((c,i)=><button className={i===0?"active":""} key={c[1]}><div className="avatar">{c[0]}</div><div><strong>{c[1]}</strong><p>{c[2]}</p></div><span>{c[3]}{c[4]&&<em>{c[4]}</em>}</span></button>)}</aside>
      <section className="chat-window"><div className="chat-head"><div className="avatar">NT</div><div><strong>Ningbo Textile Materials Co.</strong><span><i/> Online · Order TRX-24018</span></div><button><Icon name="more"/></button></div><div className="ai-summary"><Icon name="sparkle" size={16}/><p><strong>AI summary:</strong> The packing list discrepancy was confirmed. Ningbo has shared a corrected Commercial Invoice for review.</p><button>Hide</button></div><div className="messages"><div className="date-line"><span>Today</span></div><div className="bubble theirs"><p>We reviewed the quantity discrepancy with our shipping team. The Commercial Invoice should show 100,000 kg.</p><span>10:31</span></div><div className="bubble mine"><p>Thanks for confirming. Please upload the corrected invoice so our verification can be completed.</p><span>10:35 · Read</span></div><div className="bubble theirs attachment"><span className="file-tile red"><Icon name="file"/></span><div><strong>Commercial-Invoice-v3.pdf</strong><small>PDF · 1.8 MB</small></div><button>↓</button><time>10:42</time></div>{sent.map((m,i)=><div className="bubble mine" key={`${m.time}-${i}`}><p>{m.text}</p><span>{m.time}</span></div>)}</div><div className="suggestions"><span><Icon name="sparkle" size={14}/>Suggested replies</span><button onClick={()=>setDraft("Thank you, we’ll review this now.")}>Thank you, we’ll review this now.</button><button onClick={()=>setDraft("I’ve shared this with our C&F agent.")}>I’ve shared this with our C&F agent.</button></div><div className="message-box"><button>＋</button><input value={draft} onChange={e=>setDraft(e.target.value)} onKeyDown={e=>{if(e.key==="Enter")send();}} placeholder="Write a message..."/><button className="send" onClick={send}>Send</button></div></section>
      <aside className="business-panel"><div className="company-mark">NT</div><h3>Ningbo Textile Materials Co.</h3><p>Zhejiang, China</p><Badge tone="slate">Profile documents available</Badge><hr/><span className="kicker">RELATED ORDER</span><strong>TRX-24018</strong><p>Raw cotton · USD 182,400</p><button className="secondary full">View order</button><hr/><span className="kicker">SHARED FILES</span><p>8 documents · 2 quotations</p><button className="text-button">View all files <Icon name="arrow" size={13}/></button></aside>
    </div>
  </>;
}

function Compliance() {
  return <><PageTitle eyebrow="AI TRADE ASSISTANT" title="Understand trade requirements" sub="Ask about documents, tariffs, HS codes, and Bangladesh import-export procedures."/>
    <div className="compliance-layout"><section className="assistant-chat panel"><div className="assistant-welcome"><span><Icon name="sparkle" size={24}/></span><h2>How can I help with your trade?</h2><p>Ask a question or start with one of the common topics below.</p><div><button>Documents for raw cotton import</button><button>Find an HS code</button><button>Estimate import duties</button></div></div><div className="assistant-answer"><div className="ai-avatar"><Icon name="sparkle" size={17}/></div><div><p>For importing raw cotton under HS 5201.00 into Bangladesh, requirements depend on origin, treatment, and current plant quarantine rules.</p><h4>Commonly required documents</h4><ul><li><Icon name="check" size={14}/>Commercial Invoice and Packing List</li><li><Icon name="check" size={14}/>Bill of Lading</li><li><Icon name="check" size={14}/>Phytosanitary Certificate from country of origin</li></ul><div className="source-box"><Icon name="shield" size={16}/><div><strong>Official sources referenced</strong><p>Bangladesh Customs · Plant Quarantine Wing</p><span>Regulatory information last reviewed: 14 June 2025</span></div></div></div></div><div className="ask-box"><input placeholder="Ask about a product, HS code, or requirement..."/><button className="primary">Ask AI</button></div></section><aside className="panel compliance-side"><h2>Build a requirement check</h2><label>Trade direction<select><option>Import into Bangladesh</option><option>Export from Bangladesh</option></select></label><label>Product<input defaultValue="Raw cotton"/></label><label>HS code<input defaultValue="5201.00"/></label><label>Country of origin<select><option>China</option><option>India</option><option>Türkiye</option></select></label><button className="primary full">Generate checklist</button><div className="legal-note"><Icon name="alert" size={16}/><p>AI guidance is informational and is not a legally binding customs decision. Confirm critical requirements with the relevant authority or a licensed professional.</p></div></aside></div>
  </>;
}

function Orders({ role }: { role: Role }) {
  return <><PageTitle title={role === "Exporter" ? "Trade orders & quotations" : role === "C&F Agent" ? "My assignments" : role === "Administrator" ? "Trade monitoring" : "Import requests & orders"} sub="Track every transaction from request through delivery." action={<button className="primary"><Icon name="plus" size={16}/>New record</button>}/><section className="panel orders-panel"><div className="table-tools"><div className="small-search"><Icon name="search"/><input placeholder="Search by order, product, business"/></div><button>All statuses⌄</button><button>Last 90 days⌄</button></div><div className="trade-table"><div className="tr th"><span>REFERENCE</span><span>PRODUCT / PARTNER</span><span>VALUE</span><span>STATUS</span><span>UPDATED</span><span/></div>{[["TRX-24018","Raw cotton · Ningbo Textile","$182,400","Action required","amber","Today"],["TRX-23988","Cotton yarn · Anatolia Textile","$94,850","In clearance","blue","Yesterday"],["IR-1039","Recycled fibre · Open request","—","Matching","purple","18 Jun"],["TRX-23974","Textile machinery · Hanwa Corp.","$243,100","In transit","blue","16 Jun"],["TRX-23891","Organic dyes · ChemSolutions","$38,600","Completed","green","8 Jun"]].map(r=><div className="tr" key={r[0]}><strong>{r[0]}</strong><span>{r[1]}</span><strong>{r[2]}</strong><Badge tone={r[4]}>{r[3]}</Badge><span>{r[5]}</span><button><Icon name="more"/></button></div>)}</div></section></>;
}

function ForgotPasswordFlow({ onBack }: { onBack: () => void }) {
  const [step, setStep] = useState<"email" | "password" | "done">("email");
  const [email, setEmail] = useState("");
  const [code, setCode] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  const checkEmail = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const problem = emailError(email);
    if (problem) { setError(problem); return; }
    setBusy(true);
    try {
      const response = await authApi.forgotPassword(email.trim());
      setNotice(response.message);
      setError("");
      setStep("password");
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : "Something went wrong. Please try again.");
    } finally {
      setBusy(false);
    }
  };

  const resetPassword = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!/^\d{6}$/.test(code)) {
      setError("Enter the 6-digit code from your email.");
      return;
    }
    if (password.length < 8) {
      setError("Your password must be at least 8 characters.");
      return;
    }
    if (password !== confirmPassword) {
      setError("The passwords don't match.");
      return;
    }
    setBusy(true);
    try {
      await authApi.resetPassword(email.trim(), code, password);
      setError("");
      setStep("done");
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : "Your password could not be reset.");
    } finally {
      setBusy(false);
    }
  };

  return <div className="auth-heading reset-flow">
    <span>ACCOUNT RECOVERY</span>
    <h2>{step === "done" ? "Password reset complete" : "Reset your password"}</h2>
    {step === "email" && <>
      <p>Enter the email address you used to create your account.</p>
      <form onSubmit={checkEmail} noValidate>
        <label>Business email<input type="email" autoComplete="email" placeholder="name@company.com" value={email} onChange={(event) => { setEmail(event.target.value); setError(""); }} required/></label>
        {error && <p className="auth-error" role="alert">{error}</p>}
        <button className="primary auth-submit" type="submit" disabled={busy}>Continue <span>→</span></button>
      </form>
    </>}
    {step === "password" && <>
      <p>{notice} Enter the code and choose a new password.</p>
      <form onSubmit={resetPassword}>
        <label>Reset code<input inputMode="numeric" autoComplete="one-time-code" maxLength={6} value={code} onChange={(event) => setCode(event.target.value.replace(/\D/g, ""))} placeholder="6-digit code" required/></label>
        <PasswordField label="New password" autoComplete="new-password" value={password} onChange={setPassword} minLength={8}/>
        <PasswordField label="Confirm new password" autoComplete="new-password" value={confirmPassword} onChange={setConfirmPassword}/>
        {error && <p className="auth-error" role="alert">{error}</p>}
        <button className="primary auth-submit" type="submit" disabled={busy}>Reset password <span>→</span></button>
      </form>
    </>}
    {step === "done" && <>
      <p>Your password has been reset and you've been signed out of other devices. Log in with your new password.</p>
      <button className="primary auth-submit" onClick={onBack}>Return to log in <span>→</span></button>
    </>}
    {step !== "done" && <button className="auth-back" onClick={onBack}>← Back to log in</button>}
  </div>;
}

function PublicInfoPage({ page }: { page: "about" | "contact" }) {
  const isAbout = page === "about";
  return <div className="auth-page public-info-page">
    <header className="auth-nav">
      <a className="logo auth-logo" href="/" aria-label="Tradexa home"><span className="logo-mark"><span/><span/><span/></span><span>Trade<strong>xa</strong></span></a>
      <div><a href="/about">About Us</a><a href="/contact">Contact</a></div>
      <a className="auth-nav-action" href="/">Sign in</a>
    </header>
    <main className="public-info-content">
      <section>
        <div className="public-info-kicker">{isAbout ? "ABOUT TRADexa" : "CONTACT TRADexa"}</div>
        <h1>{isAbout ? "Trade with more clarity." : "Let’s move trade forward."}</h1>
        <p>{isAbout
          ? "Tradexa brings importers, exporters, C&F agents, documents, compliance, and shipment tracking into one connected workspace built for Bangladesh trade."
          : "Have a question about Tradexa, account access, or a trade workflow? Our team is ready to help."}</p>
        {isAbout ? <div className="public-info-grid">
          <article><strong>Connected operations</strong><p>Manage partners, documents, customs clearance, and shipments from one platform.</p></article>
          <article><strong>AI-assisted checks</strong><p>Get faster document reviews and clearer visibility across trade processes.</p></article>
          <article><strong>Built for Bangladesh</strong><p>Purpose-built workflows for importers, exporters, and C&F professionals.</p></article>
        </div> : <div className="contact-details">
          <div><span>General enquiries</span><a href="mailto:support@tradexa.com">support@tradexa.com</a></div>
          <div><span>Business support</span><a href="mailto:business@tradexa.com">business@tradexa.com</a></div>
        </div>}
        <a className="public-info-back" href="/">← Back to Tradexa</a>
      </section>
    </main>
  </div>;
}

function AuthPage({ onRegister }: { onRegister: (draft: RegistrationDraft) => void }) {
  const auth = useAuth();
  const [mode, setMode] = useState<"login" | "register" | "otp">("login");
  const [showIntro, setShowIntro] = useState(true);
  const [firstName, setFirstName] = useState("");
  const [lastName, setLastName] = useState("");
  const [loginEmail, setLoginEmail] = useState("");
  const [registerEmail, setRegisterEmail] = useState("");
  const [loginPassword, setLoginPassword] = useState("");
  const [registerPassword, setRegisterPassword] = useState("");
  const [accountRole, setAccountRole] = useState<Role>("Importer");
  const [rememberMe, setRememberMe] = useState(false);
  const [otpEmail, setOtpEmail] = useState("");
  const [forgotPassword, setForgotPassword] = useState(false);
  const [googleError, setGoogleError] = useState("");
  const [googleLoading, setGoogleLoading] = useState(false);
  const [loginError,setLoginError]=useState("");
  const [loginBusy,setLoginBusy]=useState(false);
  const [registerError, setRegisterError] = useState("");
  const [acceptedTerms, setAcceptedTerms] = useState(false);
  useEffect(() => {
    const duration = window.matchMedia("(prefers-reduced-motion: reduce)").matches ? 100 : 2200;
    const timer = window.setTimeout(() => setShowIntro(false), duration);
    return () => window.clearTimeout(timer);
  }, []);
  const submitLogin = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const problem = emailError(loginEmail) || (loginPassword ? "" : "Enter your password.");
    if (problem) { setLoginError(problem); return; }
    setLoginError("");
    setLoginBusy(true);
    try {
      const otp = await auth.login(loginEmail.trim(), loginPassword, rememberMe);
      if (otp) {
        // Approved accounts confirm their first sign-in with an emailed code.
        setOtpEmail(otp.email);
        setMode("otp");
      }
    } catch (loginFailure) {
      setLoginError(loginFailure instanceof Error ? loginFailure.message : "Login failed. Please try again.");
    } finally {
      setLoginBusy(false);
    }
  };
  const authenticateGoogleCredential = async (credential?: string) => {
    if (!credential) {
      setGoogleError("Google did not return an identity credential. Please try again.");
      setGoogleLoading(false);
      return;
    }
    setGoogleLoading(true);
    setGoogleError("");
    try {
      const response = await authApi.google(credential, rememberMe, import.meta.env.VITE_GOOGLE_AUTH_ENDPOINT || "/api/auth/google");
      if (isOtpRequired(response)) {
        setOtpEmail(response.email);
        setMode("otp");
        return;
      }
      if (!isGoogleAuthUser(response)) {
        throw new Error("The authentication API returned an invalid user profile.");
      }
      auth.acceptSession(response as unknown as TokenResponse);
    } catch (signInError) {
      setGoogleError(signInError instanceof Error ? signInError.message : "Google sign-in failed.");
    } finally {
      setGoogleLoading(false);
    }
  };
  const startGoogleSignIn = async () => {
    const clientId = import.meta.env.VITE_GOOGLE_CLIENT_ID;
    if (!clientId) {
      setGoogleError("Google sign-in needs VITE_GOOGLE_CLIENT_ID and a connected authentication API.");
      return;
    }
    setGoogleError("");
    setGoogleLoading(true);
    try {
      await loadGoogleIdentityScript();
      if (!window.google) throw new Error("Google sign-in did not initialize. Please try again.");
      window.google.accounts.id.initialize({
        client_id: clientId,
        callback: (response) => { void authenticateGoogleCredential(response.credential); },
      });
      window.google.accounts.id.prompt();
      setGoogleLoading(false);
    } catch (signInError) {
      setGoogleError(signInError instanceof Error ? signInError.message : "Google sign-in could not be started.");
      setGoogleLoading(false);
    }
  };
  return <div className="auth-page">
    {showIntro && <div className="intro-overlay" role="status" aria-label="Tradexa. Move trade forward with clarity.">
      <div className="intro-content">
        <div className="intro-wordmark"><span className="intro-mark"><i/><i/><i/></span><span>Trade<strong>xa</strong></span></div>
        <div className="intro-rule"/>
        <p>Move trade forward.<br/><em>With clarity.</em></p>
      </div>
    </div>}
    <header className="auth-nav">
      <button className="logo auth-logo"><span className="logo-mark"><span/><span/><span/></span><span>Trade<strong>xa</strong></span></button>
      <div><a href="/about">About Us</a><a href="/contact">Contact</a></div>
      <button className="auth-nav-action" onClick={() => setMode(mode === "login" ? "register" : "login")}>{mode === "login" ? "Create account" : "Sign in"}</button>
    </header>
    <main className="auth-content">
      <section className="auth-story">
        <div className="auth-kicker"><span/><strong>AI-POWERED INTERNATIONAL TRADE</strong></div>
        <h1>Move trade forward.<br/><em>With clarity.</em></h1>
        <p>One intelligent platform for importers, exporters, and C&F agents to manage documents, customs clearance, partners, and shipments.</p>
        <div className="auth-proof">
          <div><Icon name="sparkle"/><span><strong>AI document checks</strong><small>Completed within minutes</small></span></div>
          <div><Icon name="ship"/><span><strong>Connected shipment tracking</strong><small>From origin to Chattogram</small></span></div>
          <div><Icon name="shield"/><span><strong>Built for Bangladesh trade</strong><small>Clear, structured workflows</small></span></div>
        </div>
        <div className="port-caption"><Icon name="map" size={15}/><span>Chattogram Port, Bangladesh</span></div>
      </section>
      <section className="auth-card">
        {!forgotPassword && <div className="auth-tabs"><button className={mode === "login" ? "active" : ""} onClick={() => setMode("login")}>Log in</button><button className={mode === "register" ? "active" : ""} onClick={() => setMode("register")}>Register</button></div>}
        {forgotPassword ? <ForgotPasswordFlow onBack={() => setForgotPassword(false)}/> : mode === "otp" ? <MockOTPVerification email={otpEmail} rememberMe={rememberMe} onVerified={() => setMode("login")} onBack={()=>setMode("login")}/> : mode === "login" ? <>
          <div className="auth-heading"><span>WELCOME BACK</span><h2>Log in to Tradexa</h2><p>Continue managing your global trade operations.</p></div>
          <form onSubmit={submitLogin} noValidate>
            <label>Business email<input type="email" placeholder="name@company.com" autoComplete="email" value={loginEmail} onChange={(event) => { setLoginEmail(event.target.value); setLoginError(""); }} aria-invalid={loginError ? true : undefined} required/></label>
            <PasswordField label="Password" placeholder="Enter your password" autoComplete="current-password" value={loginPassword} onChange={setLoginPassword}/>
            <div className="auth-options"><label><input type="checkbox" checked={rememberMe} onChange={(event) => setRememberMe(event.target.checked)}/>Keep me signed in</label><button type="button" onClick={() => setForgotPassword(true)}>Forgot password?</button></div>
            {loginError && <p className="auth-error" role="alert">{loginError}</p>}
            <button className="primary auth-submit" type="submit" disabled={loginBusy}>Log in to workspace <span>→</span></button>
          </form>
          <p className="auth-switch">New to Tradexa? <button onClick={() => setMode("register")}>Create an account</button></p>
        </> : <>
          <div className="auth-heading"><span>GET STARTED</span><h2>Create your Tradexa account</h2><p>Set up your business workspace in a few steps.</p></div>
          <form noValidate onSubmit={(event) => {
            event.preventDefault();
            const problem = personNameError(firstName, "your first name") || personNameError(lastName, "your last name") || emailError(registerEmail)
              || (registerPassword.length < 8 ? "Your password must be at least 8 characters." : "") || (acceptedTerms ? "" : "Accept the Terms of Service and Privacy Policy to continue.");
            if (problem) { setRegisterError(problem); return; }
            setRegisterError("");
            onRegister({ firstName: firstName.trim(), lastName: lastName.trim(), email: registerEmail.trim(), password: registerPassword, role: accountRole });
          }}>
            <div className="form-row"><label>First name<input placeholder="First name" autoComplete="given-name" value={firstName} onChange={(event) => { setFirstName(event.target.value); setRegisterError(""); }} required/></label><label>Last name<input placeholder="Last name" autoComplete="family-name" value={lastName} onChange={(event) => { setLastName(event.target.value); setRegisterError(""); }} required/></label></div>
            <label>Business email<input type="email" placeholder="name@company.com" autoComplete="email" value={registerEmail} onChange={(event) => { setRegisterEmail(event.target.value); setRegisterError(""); }} required/></label>
            <fieldset className="tx-register-role"><legend>Account type</legend>{(["Importer","Exporter","C&F Agent"] as Role[]).filter(role => role !== "Administrator").map(option => <button type="button" className={accountRole === option ? "selected" : ""} onClick={() => setAccountRole(option)} key={option}>{option}</button>)}</fieldset>
            <PasswordField label="Password" placeholder="Minimum 8 characters" autoComplete="new-password" value={registerPassword} onChange={(value) => { setRegisterPassword(value); setRegisterError(""); }} minLength={8}/>
            <label className="terms"><input type="checkbox" checked={acceptedTerms} onChange={(event) => { setAcceptedTerms(event.target.checked); setRegisterError(""); }} required/><span>I agree to the Terms of Service and Privacy Policy.</span></label>
            {registerError && <p className="auth-error" role="alert">{registerError}</p>}
            <button className="primary auth-submit" type="submit">Create account <span>→</span></button>
          </form>
          <p className="auth-switch">Already have an account? <button onClick={() => setMode("login")}>Log in</button></p>
        </>}
        {!forgotPassword && <>
          <div className="auth-divider"><span>OR CONTINUE WITH</span></div>
          <button className="business-login" type="button" onClick={() => { void startGoogleSignIn(); }} disabled={googleLoading}><span>G</span>{googleLoading ? "Connecting to Google..." : "Continue with Google"}</button>
          {googleError && <p className="auth-error google-auth-error" role="alert">{googleError}</p>}
        </>}
        <div className="auth-secure"><Icon name="shield" size={14}/>Secure access · Your data is encrypted</div>
      </section>
    </main>
  </div>;
}

const PHOTO_TYPES = ["image/jpeg", "image/png", "image/webp"];

function ProfileSettings() {
  const auth = useAuth();
  const user = auth.user!;
  const [name, setName] = useState(user.name);
  const [phone, setPhone] = useState(user.phone ?? "");
  const [company, setCompany] = useState(user.company ?? "");
  const [photo, setPhoto] = useState(auth.photo);
  const [photoFile, setPhotoFile] = useState<File | null>(null);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);
  const initials = name.split(" ").filter(Boolean).slice(0, 2).map((part) => part[0]).join("").toUpperCase() || "TX";
  useEffect(() => { if (!photoFile) setPhoto(auth.photo); }, [auth.photo, photoFile]);

  const uploadPhoto = (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    if (!PHOTO_TYPES.includes(file.type)) {
      setError("Choose a JPG, PNG or WebP image.");
      return;
    }
    if (file.size > 1024 * 1024) {
      setError("The profile photo must be smaller than 1 MB.");
      return;
    }
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result !== "string") {
        setError("The selected photo could not be loaded.");
        return;
      }
      setPhoto(reader.result);
      setPhotoFile(file);
      setError("");
      setSaved(false);
    };
    reader.onerror = () => setError("The selected photo could not be loaded.");
    reader.readAsDataURL(file);
  };

  const saveProfile = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setBusy(true);
    try {
      let updated = await usersApi.update({ name: name.trim(), phone: phone.trim(), company: company.trim() });
      if (photoFile) {
        const { photo_url } = await usersApi.uploadPhoto(photoFile);
        updated = { ...updated, photo_url };
        setPhotoFile(null);
      }
      auth.setUser(updated);
      setPhone(updated.phone ?? "");
      setError("");
      setSaved(true);
    } catch (saveError) {
      setError(saveError instanceof Error ? saveError.message : "Profile could not be saved.");
      setSaved(false);
    } finally {
      setBusy(false);
    }
  };

  return <>
    <PageTitle eyebrow="ACCOUNT" title="Profile settings" sub="Edit your account information and profile photo."/>
    <form className="profile-settings panel" onSubmit={saveProfile}>
      <div className="profile-settings-photo">
        {photo ? <img className="profile-photo-preview" src={photo} alt="Your profile"/> : <div className="profile-photo-preview profile-photo-placeholder">{initials}</div>}
        <div><strong>Profile photo</strong><p>JPG, PNG or WebP · up to 1 MB</p><label className="secondary photo-upload">Choose photo<input type="file" accept="image/jpeg,image/png,image/webp" onChange={uploadPhoto}/></label></div>
      </div>
      <div className="profile-settings-fields">
        <label>Full name<input value={name} onChange={(event) => { setName(event.target.value); setSaved(false); }} required/></label>
        <label>Business email<input type="email" value={user.email} readOnly/></label>
        <label>Phone number<input type="tel" value={phone} onChange={(event) => { setPhone(event.target.value); setSaved(false); }}/></label>
        <label>Business name<input value={company} onChange={(event) => { setCompany(event.target.value); setSaved(false); }}/></label>
        <label>Account type<select value={user.role} disabled><option>Importer</option><option>Exporter</option><option>C&F Agent</option><option>Administrator</option>{user.role === "Developer" && <option>Developer</option>}</select></label>
      </div>
      {error && <p className="auth-error" role="alert">{error}</p>}
      {saved && <p className="profile-saved" role="status">Profile updated.</p>}
      <div className="profile-settings-actions"><button className="primary" type="submit" disabled={busy}>Save changes</button></div>
    </form>
  </>;
}

function isBusinessRole(role: Role): role is BusinessRole {
  return role === "Importer" || role === "Exporter" || role === "C&F Agent";
}

export default function App() {
  const auth = useAuth();
  const [registration, setRegistration] = useState<RegistrationDraft | null>(null);
  const [page, setPageState] = useState<Page>("Overview");
  const [focus, setFocus] = useState<Focus>({});
  const [unread, setUnread] = useState(0);
  const setPage = useCallback((next: Page, nextFocus: Focus = {}) => { setPageState(next); setFocus(nextFocus); }, []);
  const [menu, setMenu] = useState(false);
  const [viewAs, setViewAs] = useState<Role>("Developer");
  // For a business account awaiting review: is its registration still a draft? (null = checking)
  const [applicationStatus, setApplicationStatus] = useState<{ userId: string; status: ApplicationStatus | "UNAVAILABLE" } | null>(null);
  const signedInId = auth.user && !auth.user.must_change_password ? auth.user.id : null;
  useEffect(() => {
    if (!signedInId) { setUnread(0); return; }
    const load = () => { notificationsApi.unreadCount().then((result) => setUnread(result.unread)).catch(() => undefined); };
    load();
    return startPolling(load, 60_000);
  }, [signedInId]);
  const reviewUser = auth.user && auth.user.verification_status === "PENDING_VERIFICATION" && isBusinessRole(auth.user.role) ? auth.user : null;
  useEffect(() => {
    if (!reviewUser || registration) return;
    let cancelled = false;
    applicationsApi.me()
      .then((application) => { if (!cancelled) setApplicationStatus({ userId: reviewUser.id, status: application.status }); })
      .catch(() => { if (!cancelled) setApplicationStatus({ userId: reviewUser.id, status: "UNAVAILABLE" }); });
    return () => { cancelled = true; };
  }, [reviewUser?.id, registration]); // eslint-disable-line react-hooks/exhaustive-deps
  const finishRegistration = (userId?: string) => {
    setRegistration(null);
    if (userId) setApplicationStatus({ userId, status: "SUBMITTED" });
    setPage("Overview");
  };
  const publicPage = window.location.pathname === "/about" ? "about" : window.location.pathname === "/contact" ? "contact" : null;
  if (publicPage) return <PublicInfoPage page={publicPage}/>;
  if (registration) return <RegistrationFlow initialRole={registration.role as BusinessRole} draft={registration} onComplete={() => finishRegistration(auth.user?.id)}/>;
  if (auth.restoring) return null;
  const user = auth.user;
  if (!user) return <AuthPage onRegister={(draft) => setRegistration(draft)}/>;
  if (user.must_change_password) return <ChangePassword onComplete={()=>{setPage("Overview");}}/>;
  if (reviewUser) {
    const known = applicationStatus?.userId === user.id ? applicationStatus.status : null;
    if (known === null) return null;
    // Registration not finished yet: resume it instead of showing the review lock.
    if (known === "DRAFT" || known === "CHANGES_REQUESTED") return <RegistrationFlow resume initialRole={user.role as BusinessRole} draft={{ firstName: user.first_name, lastName: user.last_name, email: user.email, password: "", role: user.role }} onComplete={() => finishRegistration(user.id)}/>;
  }
  // Developers can preview the other workspaces; this only changes what the UI shows, not API permissions.
  const isDeveloper = user.role === "Developer";
  const role = isDeveloper ? viewAs : user.role;
  const userName = user.name || "Tradexa User";
  const photo = auth.photo;
  const pendingVerification = user.verification_status === "PENDING_VERIFICATION";
  const verificationLocked = pendingVerification && !isDeveloper && role !== "Administrator";
  return <div className={`app-shell${verificationLocked ? " verification-lock-active" : ""}`}>
    {verificationLocked && <div className="verification-lock-overlay" role="dialog" aria-modal="true" aria-labelledby="verification-lock-title">
      <div className="verification-lock-dialog">
        <span className="verification-lock-icon"><Icon name="shield" size={28}/></span>
        <span className="verification-lock-kicker">ACCOUNT UNDER REVIEW</span>
        <h2 id="verification-lock-title">Verification in progress</h2>
        <p>Your account and submitted business documents are currently under verification. This process may take up to 24 hours.</p>
        <div className="verification-lock-note">Dashboard access is temporarily locked until verification is completed.</div>
        <button className="primary full verification-lock-home" type="button" onClick={async () => {
          setPage("Overview");
          setMenu(false);
          await auth.logout();
        }}>Return to home page</button>
      </div>
    </div>}
    <Sidebar unread={unread} role={role} page={page} setPage={(next) => setPage(next)} open={menu} close={() => setMenu(false)} onViewAs={isDeveloper ? (next) => { setViewAs(next); setPage("Overview"); } : undefined} onLogout={async () => {
      setPage("Overview");
      setMenu(false);
      setViewAs("Developer");
      await auth.logout();
    }}/>
    {menu && <div className="mobile-overlay" onClick={() => setMenu(false)}/>}
    <div className="main-shell"><Header unread={unread} role={role} userName={userName} photo={photo} onMenu={() => setMenu(true)} onNavigate={(next) => setPage(next)}/><main>
      {page === "Overview" && role !== "Administrator" && <Overview role={role} userName={userName} go={setPage} verificationPending={pendingVerification && !isDeveloper}/>}
      {page === "Marketplace" && <Marketplace role={role} go={setPage}/>}
      {page === "Agents" && <Agents go={setPage} isImporter={role === "Importer"} requestId={focus.requestId}/>}
      {page === "Documents" && (role === "Importer"
        ? <DocumentVerification onFindAgent={(importRequestId, hasAgent) => setPage(hasAgent ? "Clearance" : "Agents", { requestId: importRequestId })}/>
        : role === "C&F Agent" ? <CfWorkspace key={focus.id ?? "documents"} initialStep={1} initialAssignmentId={focus.id}/>
        : <Documents/>)}
      {page === "Shipments" && <Shipments/>}
      {page === "Clearance" && (role === "C&F Agent"
        ? <CfWorkspace key={focus.id ?? "clearance"} initialAssignmentId={focus.id}/>
        : role === "Importer"
          ? <><PageTitle eyebrow="ASSIGNED C&F AGENT" title="Your C&F agent" sub="Agent details and customs clearance progress for each import request."/><ImporterClearanceProgress focusAssignmentId={focus.id} onFindAgent={() => setPage("Agents")}/></>
          : <Clearance/>)}
      {page === "Messages" && <Messages/>}
      {page === "Notifications" && <Notifications go={setPage} onUnread={setUnread}/>}
      {page === "BuyerRequests" && <BuyerRequests/>}
      {page === "Compliance" && <Compliance/>}
      {page === "Orders" && <Orders role={role}/>}
      {page === "Settings" && <ProfileSettings/>}
      {page === "Business Verification" && <BusinessDashboard/>}
      {page === "Renewal" && <RenewalPage/>}
      {(page === "AdminOverview" || (page === "Overview" && role === "Administrator")) && <AdminOverview go={(next, id) => setPage(next as Page, { id })}/>}
      {page === "AdminUsers" && <AdminUsers key={focus.id ?? "users"} go={(next, id) => setPage(next as Page, { id })} currentUserId={user.id} initialUserId={focus.id}/>}
      {page === "AdminVerification" && <AdminVerification key={focus.id ?? "queue"} initialApplicationId={focus.id}/>}
      {page === "AdminTrades" && <AdminTrades key={focus.id ?? "trades"} initialTradeId={focus.id}/>}
      {page === "AdminReports" && <AdminReports/>}
      {page === "AdminAI" && <AdminAI/>}
      {page === "AdminAudit" && <AdminAudit key={focus.id ?? "audit"} initialTargetUserId={focus.id}/>}
      {page === "AdminConfig" && <AdminConfig/>}
      {page === "Verification Status" && <VerificationStatus role={role as BusinessRole}/>}
    </main></div>
  </div>;
}
