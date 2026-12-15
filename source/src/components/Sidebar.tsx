import { Icon } from "./Icon";
import { roleNavigation } from "../navigation";
import type { Page, Role } from "../types";

export function Sidebar({ role, page, setPage, open, close }: { role: Role; page: Page; setPage: (p: Page) => void; open: boolean; close: () => void }) {
  return <aside className={`sidebar ${open ? "open" : ""}`}>
    <button className="logo" onClick={() => setPage("Overview")}><span className="logo-mark"><span/><span/><span/></span><span>Trade<strong>xa</strong></span></button>
    <div className="workspace-label"><span>WORKSPACE</span><strong>{role}</strong></div>
    <nav>
      {roleNavigation[role].map((item, i) => <button key={i} className={page === item.page ? "active" : ""} onClick={() => { setPage(item.page); close(); }}><Icon name={item.icon}/><span>{item.label}</span>{item.label === "Messages" && <em>3</em>}</button>)}
    </nav>
    <div className="sidebar-bottom">
      <button><Icon name="bell"/><span>Notifications</span><em>5</em></button>
      <button className={page === "Settings" ? "active" : ""} onClick={() => { setPage("Settings"); close(); }}><Icon name="settings"/><span>Settings</span></button>
      <div className="help-card"><span><Icon name="sparkle" size={15}/></span><strong>Need assistance?</strong><p>Our trade experts are here to help.</p><button>Visit Help Center</button></div>
    </div>
  </aside>;
}
