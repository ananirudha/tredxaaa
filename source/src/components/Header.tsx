import { useEffect, useRef, useState } from "react";
import { Icon } from "./Icon";
import { GlobalSearch } from "./GlobalSearch";
import type { SearchResult } from "../lib/notifications";
import type { Role } from "../types";

export function Header({ role, userName, photo, onMenu, onOpenSettings, onSignOut, unread, onOpenNotifications, onOpenResult, onOpenMessages, unreadMessages }: {
  onOpenMessages: () => void;
  unreadMessages: number | null;
  role: Role;
  unread: number | null;
  onOpenNotifications: () => void;
  onOpenResult: (result: SearchResult) => void;
  userName: string;
  photo: string;
  onMenu: () => void;
  onOpenSettings: () => void;
  onSignOut: () => void;
}) {
  const [open, setOpen] = useState(false);
  const importer = role === "Importer";
  const menuRef = useRef<HTMLDivElement>(null);
  const initials = userName.split(" ").filter(Boolean).slice(0, 2).map((part) => part[0]).join("").toUpperCase() || "TX";

  useEffect(() => {
    if (!open) return;
    const close = (event: MouseEvent | KeyboardEvent) => {
      if (event instanceof KeyboardEvent ? event.key === "Escape" : !menuRef.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", close);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", close);
    };
  }, [open]);

  return <header className="topbar">
    <button className="mobile-menu" onClick={onMenu}><Icon name="grid"/></button>
    {importer ? <GlobalSearch onOpen={onOpenResult}/> : <div className="searchbox"><Icon name="search" size={17}/><input placeholder="Search shipments, orders, documents..."/><kbd>⌘ K</kbd></div>}
    <div className="top-actions">
      <button className="icon-button" aria-label={unreadMessages ? `Messages, ${unreadMessages} unread` : "Messages"} onClick={() => { if (unreadMessages !== null) onOpenMessages(); }}><Icon name="chat"/>{(unreadMessages === null ? !importer : unreadMessages > 0) && <span className="tiny-dot"/>}</button>
      <button className="icon-button" aria-label={importer && unread ? `Notifications, ${unread} unread` : "Notifications"} onClick={() => { if (importer) onOpenNotifications(); }}><Icon name="bell"/>{(!importer || Boolean(unread)) && <span className="tiny-dot"/>}</button>
      <div className="profile-wrap" ref={menuRef}>
        <button className="profile profile-trigger" type="button" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen(!open)}>
          {photo ? <img className="avatar profile-photo" src={photo} alt="Profile"/> : <div className="avatar">{initials}</div>}<div><strong>{userName}</strong><span>{role}</span></div>
          <span className="profile-chevron" aria-hidden="true">⌄</span>
        </button>
        {open && <div className="profile-menu" role="menu">
          <button role="menuitem" type="button" onClick={() => { setOpen(false); onOpenSettings(); }}><Icon name="settings" size={15}/>Profile settings</button>
          <button role="menuitem" type="button" onClick={() => { setOpen(false); onSignOut(); }}><Icon name="arrow" size={15}/>Sign out</button>
        </div>}
      </div>
    </div>
  </header>;
}
