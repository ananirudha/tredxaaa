import { Icon } from "./Icon";
import { roleNavigation } from "../navigation";
import type { Page, Role } from "../types";

export function Sidebar({ role, page, setPage, open, close, unread, unreadMessages }: { role: Role; page: Page; setPage: (p: Page) => void; open: boolean; close: () => void; unread: number | null; unreadMessages: number | null }) {
  // Importer counts come from the server; other workspaces still show the design samples.
  const importer = role === "Importer";
  return <aside className={`sidebar ${open ? "open" : ""}`}>
    <button className="logo" onClick={() => setPage("Overview")}><span className="logo-mark"><span/><span/><span/></span><span>Trade<strong>xa</strong></span></button>
    <div className="workspace-label"><span>WORKSPACE</span><strong>{role}</strong></div>
    <nav>
      {roleNavigation[role].map((item, i) => <button key={i} className={page === item.page ? "active" : ""} onClick={() => { setPage(item.page); close(); }}><Icon name={item.icon}/><span>{item.label}</span>{item.label === "Messages" && (unreadMessages === null ? (!importer && role !== "C&F Agent" && <em>3</em>) : unreadMessages > 0 && <em aria-label={`${unreadMessages} unread conversations`}>{unreadMessages}</em>)}</button>)}
    </nav>
    <div className="sidebar-bottom">
      <button className={page === "Notifications" ? "active" : ""} onClick={() => { if (importer) { setPage("Notifications"); close(); } }}><Icon name="bell"/><span>Notifications</span>{importer ? (unread ? <em aria-label={`${unread} unread`}>{unread > 99 ? "99+" : unread}</em> : null) : <em>5</em>}</button>
      <button className={page === "Settings" ? "active" : ""} onClick={() => { setPage("Settings"); close(); }}><Icon name="settings"/><span>Settings</span></button>
      <div className="help-card"><span><Icon name="sparkle" size={15}/></span><strong>Need assistance?</strong><p>Our trade experts are here to help.</p><button>Visit Help Center</button></div>
    </div>
  </aside>;
}
