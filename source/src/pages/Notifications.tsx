import { useCallback, useEffect, useState } from "react";
import { Icon } from "../components/Icon";
import { PageTitle } from "../components/ui";
import { errorMessage } from "../lib/api";
import { notificationsApi, timeAgo, type Notification } from "../lib/notifications";

/** The signed-in person's notifications. Opening one marks it read and goes to its page. */
export function Notifications({ open, onChanged }: { open: (n: Notification) => void; onChanged: () => void }) {
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [items, setItems] = useState<Notification[] | null>(null);
  const [cursor, setCursor] = useState<string | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(() => {
    notificationsApi.list(unreadOnly).then((page) => { setItems(page.items); setCursor(page.next_cursor); })
      .catch((e) => { setError(errorMessage(e, "Notifications could not be loaded.")); setItems([]); });
  }, [unreadOnly]);
  useEffect(() => { load(); }, [load]);

  const more = async () => {
    if (!cursor) return;
    const page = await notificationsApi.list(unreadOnly, cursor);
    setItems((current) => [...(current ?? []), ...page.items]);
    setCursor(page.next_cursor);
  };
  const readAll = async () => {
    await notificationsApi.readAll();
    onChanged();
    load();
  };
  const go = async (n: Notification) => {
    if (!n.read) { await notificationsApi.read(n.id).catch(() => undefined); onChanged(); }
    open(n);
  };

  const unread = items?.filter((n) => !n.read).length ?? 0;
  return <>
    <PageTitle eyebrow="NOTIFICATIONS" title="Notifications" sub="Things that need your attention, from document checks, human reviews and customs clearance." action={<button className="secondary" onClick={() => { void readAll(); }} disabled={!items?.length}>Mark all as read</button>}/>
    <section className="panel notification-panel">
      <div className="filter-tabs" role="tablist">
        <button role="tab" aria-selected={!unreadOnly} className={!unreadOnly ? "active" : ""} onClick={() => setUnreadOnly(false)}>All</button>
        <button role="tab" aria-selected={unreadOnly} className={unreadOnly ? "active" : ""} onClick={() => setUnreadOnly(true)}>Unread{unreadOnly && unread ? ` (${unread})` : ""}</button>
      </div>
      {error && <p className="auth-error" role="alert">{error}</p>}
      {items === null ? <p className="panel-empty">Loading…</p>
        : items.length === 0 ? <p className="panel-empty">{unreadOnly ? "You're all caught up." : "No notifications yet. You'll be told here when a document check finds a mismatch, a file can't be read, a human review moves on, or customs clearance is blocked or released."}</p>
          : items.map((n) => <button key={n.id} className={`notification-row ${n.read ? "" : "unread"}`} onClick={() => { void go(n); }}>
            <span className={`activity-icon ${n.level === "HIGH" ? "amber" : "blue"}`}><Icon name={n.level === "HIGH" ? "alert" : "bell"} size={16}/></span>
            <div><strong>{n.title}</strong><p>{n.body}</p></div>
            <time dateTime={n.created_at}>{timeAgo(n.created_at)}</time>
            {!n.read && <i className="unread-dot" aria-label="Unread"/>}
          </button>)}
      {cursor && <button className="text-button" onClick={() => { void more(); }}>Show older</button>}
    </section>
  </>;
}
