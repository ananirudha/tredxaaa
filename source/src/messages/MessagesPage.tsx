import { useCallback, useEffect, useRef, useState } from "react";
import { MAX_ATTACHMENT_BYTES, MAX_MESSAGE_LENGTH, messagesApi, type Attachment, type ChatMessage, type Conversation, type Participant, type SharableDocument } from "../messagesApi";
import { downloadBlob, errorText, formatSize } from "../tradeApi";
import { Badge, Icon, PageTitle } from "../ui";

type MessagesPageTarget = "Documents" | "Clearance" | "BuyerRequests" | "Shipments" | "TradeRequests";
type Go = (page: MessagesPageTarget, focus?: { id?: string; requestId?: string }) => void;

const LIST_POLL_MS = 60_000;
const CHAT_POLL_MS = 10_000;

function initials(name: string): string {
  return name.split(/\s+/).filter(Boolean).slice(0, 2).map((part) => part[0]).join("").toUpperCase() || "?";
}
function listTime(value: string | null | undefined): string {
  if (!value) return "";
  const date = new Date(value);
  const today = new Date();
  if (date.toDateString() === today.toDateString()) return date.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
  const yesterday = new Date(today.getTime() - 86_400_000);
  if (date.toDateString() === yesterday.toDateString()) return "Yesterday";
  return date.toLocaleDateString(undefined, { day: "numeric", month: "short" });
}
function dayLabel(value: string): string {
  const date = new Date(value);
  const today = new Date();
  if (date.toDateString() === today.toDateString()) return "Today";
  if (date.toDateString() === new Date(today.getTime() - 86_400_000).toDateString()) return "Yesterday";
  return date.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short", year: "numeric" });
}

/** Re-run `load` every `ms` while the tab is visible; never two at once. */
function usePolling(load: () => Promise<void>, ms: number, active: boolean): void {
  const busy = useRef(false);
  useEffect(() => {
    if (!active) return;
    const run = () => {
      if (busy.current || document.visibilityState !== "visible") return;
      busy.current = true;
      void load().finally(() => { busy.current = false; });
    };
    const timer = window.setInterval(run, ms);
    const onVisible = () => { if (document.visibilityState === "visible") run(); };
    document.addEventListener("visibilitychange", onVisible);
    return () => { window.clearInterval(timer); document.removeEventListener("visibilitychange", onVisible); };
  }, [load, ms, active]);
}

export function MessagesPage({ role, focusId, go }: { role: string; focusId?: string; go: Go }) {
  const [conversations, setConversations] = useState<Conversation[]>();
  const [selectedId, setSelectedId] = useState<string | undefined>(focusId);
  const [search, setSearch] = useState("");
  const [error, setError] = useState("");
  const loadList = useCallback(async () => {
    try {
      const list = await messagesApi.list();
      setConversations(list);
      setError("");
    } catch (loadError) {
      setError(errorText(loadError, "Conversations could not be loaded."));
      setConversations((current) => current ?? []);
    }
  }, []);
  useEffect(() => { void loadList(); }, [loadList]);
  usePolling(loadList, LIST_POLL_MS, true);
  useEffect(() => { if (focusId) setSelectedId(focusId); }, [focusId]);
  useEffect(() => {
    if (!selectedId && conversations && conversations.length > 0) setSelectedId(conversations[0].id);
  }, [conversations, selectedId]);

  const selected = conversations?.find((c) => c.id === selectedId);
  const visible = (conversations ?? []).filter((c) => {
    const q = search.trim().toLowerCase();
    return !q || c.title.toLowerCase().includes(q) || (c.import_request?.reference ?? "").toLowerCase().includes(q) || (c.trade_request?.reference ?? "").toLowerCase().includes(q) || (c.last_message?.preview ?? "").toLowerCase().includes(q);
  });
  const onChanged = useCallback((next: Conversation) => {
    setConversations((current) => {
      const list = current ?? [];
      return list.some((c) => c.id === next.id) ? list.map((c) => (c.id === next.id ? next : c)) : [next, ...list];
    });
  }, []);

  return <>
    <PageTitle title="Messages" sub="Trade conversations connected to your requests and orders."/>
    {error && <div className="verification-alert" role="alert">{error}</div>}
    <div className="messenger">
      <aside className="conversation-list">
        <div className="small-search"><Icon name="search"/><input placeholder="Search conversations" value={search} onChange={(event) => setSearch(event.target.value)} aria-label="Search conversations"/></div>
        {!conversations ? <p className="messages-empty" role="status">Loading…</p>
          : conversations.length === 0 ? <p className="messages-empty">No conversations yet. Start one from a confirmed import request, an accepted C&amp;F assignment, or a verified business’s profile.</p>
          : visible.length === 0 ? <p className="messages-empty">No conversations match “{search}”.</p>
          : visible.map((c) => <button className={c.id === selectedId ? "active" : ""} key={c.id} onClick={() => setSelectedId(c.id)}>
            <div className="avatar">{initials(c.title)}</div>
            <div><strong>{c.title}{c.kind === "ASSIGNMENT" && c.import_request ? ` · ${c.import_request.reference}` : ""}</strong><p>{c.last_message ? (c.last_message.deleted ? "Message deleted" : `${c.last_message.is_mine ? "You: " : ""}${c.last_message.preview}`) : c.import_request ? `${c.kind_label} · ${c.import_request.reference}` : c.trade_request ? `${c.kind_label} · ${c.trade_request.reference}` : "No messages yet"}</p></div>
            <span>{listTime(c.last_message_at ?? c.created_at)}{c.unread_count > 0 && <em aria-label={`${c.unread_count} unread`}>{c.unread_count > 99 ? "99+" : c.unread_count}</em>}</span>
          </button>)}
      </aside>
      {selectedId ? <ChatWindow key={selectedId} conversationId={selectedId} summary={selected} onChanged={onChanged}/>
        : <section className="chat-window"><p className="messages-empty messages-empty-chat">{conversations?.length ? "Choose a conversation." : "When you start a conversation, it opens here."}</p></section>}
      {selected ? <BusinessPanel conversation={selected} role={role} go={go}/> : <aside className="business-panel"><p className="messages-empty">Business details appear here when a conversation is open.</p></aside>}
    </div>
  </>;
}

function ChatWindow({ conversationId, summary, onChanged }: { conversationId: string; summary?: Conversation; onChanged: (c: Conversation) => void }) {
  const [conversation, setConversation] = useState<Conversation | undefined>(summary);
  const [items, setItems] = useState<ChatMessage[]>();
  const [participants, setParticipants] = useState<Participant[]>([]);
  const [olderCursor, setOlderCursor] = useState<string | null>(null);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [progress, setProgress] = useState<number>();
  const [error, setError] = useState("");
  const [sharing, setSharing] = useState(false);
  const [menu, setMenu] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const bottom = useRef<HTMLDivElement>(null);
  const lastSeen = useRef<string>("");

  const current = useRef<Conversation | undefined>(summary);
  useEffect(() => { if (summary) { setConversation(summary); current.current = summary; } }, [summary]);
  useEffect(() => {
    if (summary) return;
    // Opened directly (e.g. from "Message agent") before the list caught up.
    messagesApi.get(conversationId).then((c) => { setConversation(c); current.current = c; onChanged(c); }).catch((loadError) => setError(errorText(loadError, "This conversation could not be opened.")));
  }, [conversationId]); // eslint-disable-line react-hooks/exhaustive-deps

  const markRead = useCallback(async () => {
    if (document.visibilityState !== "visible") return;
    try {
      await messagesApi.read(conversationId);
      const base = current.current ?? await messagesApi.get(conversationId);
      onChanged({ ...base, unread_count: 0 });
    } catch { /* the next poll retries */ }
  }, [conversationId, onChanged]);

  const loadLatest = useCallback(async () => {
    try {
      const page = await messagesApi.messages(conversationId);
      setParticipants(page.participants);
      setItems((current) => {
        if (!current) { setOlderCursor(page.has_more ? page.next_before : null); return page.items; }
        const latestIds = new Set(page.items.map((m) => m.id));
        const oldest = page.items[0]?.created_at;
        const older = current.filter((m) => !latestIds.has(m.id) && (!oldest || m.created_at < oldest));
        return [...older, ...page.items];
      });
      const newest = page.items[page.items.length - 1];
      if (newest && newest.id !== lastSeen.current) {
        lastSeen.current = newest.id;
        if (!newest.is_mine) void markRead();
        window.setTimeout(() => bottom.current?.scrollIntoView({ block: "end" }), 0);
      }
      setError("");
    } catch (loadError) {
      setError(errorText(loadError, "Messages could not be loaded."));
      setItems((current) => current ?? []);
    }
  }, [conversationId, markRead]);
  useEffect(() => { void loadLatest(); }, [loadLatest]);
  useEffect(() => { void markRead(); }, [conversationId]); // eslint-disable-line react-hooks/exhaustive-deps
  usePolling(loadLatest, CHAT_POLL_MS, true);

  const loadOlder = async () => {
    if (!olderCursor) return;
    setLoadingOlder(true);
    try {
      const page = await messagesApi.messages(conversationId, olderCursor);
      setItems((current) => [...page.items, ...(current ?? []).filter((m) => !page.items.some((p) => p.id === m.id))]);
      setOlderCursor(page.has_more ? page.next_before : null);
    } catch (loadError) { setError(errorText(loadError, "Earlier messages could not be loaded.")); } finally { setLoadingOlder(false); }
  };

  const appendMine = (message: ChatMessage) => {
    setItems((current) => [...(current ?? []), message]);
    lastSeen.current = message.id;
    window.setTimeout(() => bottom.current?.scrollIntoView({ block: "end" }), 0);
    if (conversation) onChanged({ ...conversation, last_message: { preview: message.body || "Shared a file", kind: message.kind, is_mine: true, deleted: false, created_at: message.created_at }, last_message_at: message.created_at, unread_count: 0 });
  };
  const send = async (documentVersionIds: string[] = []) => {
    const text = draft.trim();
    if ((!text && documentVersionIds.length === 0) || sending) return;
    if (text.length > MAX_MESSAGE_LENGTH) { setError(`Messages can be up to ${MAX_MESSAGE_LENGTH} characters.`); return; }
    setSending(true);
    try { appendMine(await messagesApi.send(conversationId, text, documentVersionIds)); setDraft(""); setError(""); }
    catch (sendError) { setError(errorText(sendError, "The message could not be sent.")); }
    finally { setSending(false); }
  };
  const upload = async (file: File | undefined) => {
    if (!file) return;
    if (file.size > MAX_ATTACHMENT_BYTES) { setError("Attachments must be 10 MB or smaller."); return; }
    if (!/\.(pdf|jpe?g|png)$/i.test(file.name)) { setError("Attach a PDF, JPG or PNG file."); return; }
    setSending(true); setProgress(0);
    try { appendMine(await messagesApi.upload(conversationId, file, draft.trim(), setProgress)); setDraft(""); setError(""); }
    catch (uploadError) { setError(errorText(uploadError, "The file could not be sent.")); }
    finally { setSending(false); setProgress(undefined); if (fileInput.current) fileInput.current.value = ""; }
  };
  const remove = async (message: ChatMessage) => {
    if (!window.confirm("Delete this message for everyone?")) return;
    try {
      const updated = await messagesApi.remove(conversationId, message.id);
      setItems((current) => (current ?? []).map((m) => (m.id === updated.id ? updated : m)));
      const base = current.current;
      if (base?.last_message && items?.[items.length - 1]?.id === updated.id) onChanged({ ...base, last_message: { ...base.last_message, preview: "", deleted: true } });
    } catch (deleteError) { setError(errorText(deleteError, "The message could not be deleted.")); }
  };
  const download = async (attachment: Attachment) => {
    try { downloadBlob(await messagesApi.attachmentFile(conversationId, attachment.id), attachment.filename); }
    catch (downloadError) { setError(errorText(downloadError, "This file is no longer available.")); }
  };

  const counterpart = participants.find((p) => !p.is_me) ?? conversation?.counterpart ?? null;
  const lastMine = [...(items ?? [])].reverse().find((m) => m.is_mine && !m.deleted);
  const readByThem = Boolean(lastMine && counterpart?.last_read_at && counterpart.last_read_at >= lastMine.created_at);
  const now = Date.now();
  let previousDay = "";

  return <section className="chat-window">
    <div className="chat-head">
      <div className="avatar">{initials(conversation?.title ?? "")}</div>
      <div><strong>{conversation?.title ?? "Conversation"}</strong><span>{[counterpart?.role, conversation?.import_request ? `${conversation.kind_label} ${conversation.import_request.reference}` : conversation?.trade_request ? `${conversation.kind_label} ${conversation.trade_request.reference}` : conversation?.kind_label].filter(Boolean).join(" · ")}</span></div>
    </div>
    {error && <div className="verification-alert messages-alert" role="alert">{error}</div>}
    <div className="messages" aria-live="polite">
      {olderCursor && <button className="text-button messages-older" disabled={loadingOlder} onClick={() => void loadOlder()}>{loadingOlder ? "Loading…" : "Load earlier messages"}</button>}
      {!items ? <p className="messages-empty" role="status">Loading messages…</p>
        : items.length === 0 ? <p className="messages-empty">No messages yet. Say hello to {conversation?.title ?? "the other business"}.</p>
        : items.map((m) => {
          const label = dayLabel(m.created_at);
          const showDay = label !== previousDay;
          previousDay = label;
          const time = new Date(m.created_at).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
          const canDelete = m.can_delete_until !== null && new Date(m.can_delete_until).getTime() > now;
          return <div key={m.id}>
            {showDay && <div className="date-line"><span>{label}</span></div>}
            <div className={`bubble ${m.is_mine ? "mine" : "theirs"}${m.deleted ? " deleted" : ""}`}>
              {m.deleted ? <p className="message-deleted">{m.is_mine ? "You deleted this message." : "This message was deleted."}</p> : <>
                {m.body && <p className="message-text">{m.body}</p>}
                {m.attachments.map((a) => <div className="message-attachment" key={a.id}>
                  <span className={`file-tile ${a.content_type === "application/pdf" ? "red" : "blue"}`}><Icon name="file"/></span>
                  <div><strong>{a.document_label ? `${a.document_label}${a.version ? ` · v${a.version}` : ""}` : a.filename}</strong><small>{a.document_label ? `${a.filename} · from the Document Center` : `${a.content_type === "application/pdf" ? "PDF" : "Image"} · ${formatSize(a.size)}`}</small></div>
                  {a.available ? <button aria-label={`Download ${a.filename}`} onClick={() => void download(a)}>↓</button> : <small className="cf-muted">No longer available</small>}
                </div>)}
              </>}
              <span>{time}{m.is_mine && m.id === lastMine?.id && readByThem ? " · Read" : ""}{canDelete && <button className="text-button message-delete" onClick={() => void remove(m)}>Delete</button>}</span>
            </div>
          </div>;
        })}
      <div ref={bottom}/>
    </div>
    {conversation && !conversation.can_send ? <p className="messages-closed">You can read this conversation, but new messages can’t be sent because the trade relationship has ended or the other account is unavailable.</p>
      : <>
        {progress !== undefined && <div className="messages-progress"><i style={{ width: `${Math.round(progress * 100)}%` }}/></div>}
        <div className="message-box">
          <div className="message-attach">
            <button type="button" aria-label="Attach" aria-expanded={menu} disabled={sending} onClick={() => setMenu(!menu)}>＋</button>
            {menu && <div className="message-attach-menu" role="menu">
              <button role="menuitem" onClick={() => { setMenu(false); fileInput.current?.click(); }}>Upload a file (PDF, JPG, PNG · 10 MB)</button>
              {conversation?.can_reference_documents && <button role="menuitem" onClick={() => { setMenu(false); setSharing(true); }}>Share from Document Center</button>}
            </div>}
          </div>
          <input type="file" ref={fileInput} hidden accept="application/pdf,image/jpeg,image/png,.pdf,.jpg,.jpeg,.png" onChange={(event) => void upload(event.target.files?.[0])}/>
          <input value={draft} maxLength={MAX_MESSAGE_LENGTH} onChange={(event) => setDraft(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); void send(); } }} placeholder="Write a message..." aria-label="Message"/>
          <button className="send" disabled={sending || !draft.trim()} onClick={() => void send()}>{sending ? "Sending…" : "Send"}</button>
        </div>
      </>}
    {sharing && <ShareDocuments conversationId={conversationId} onClose={() => setSharing(false)} onShare={(ids) => { setSharing(false); void send(ids); }}/>}
  </section>;
}

function ShareDocuments({ conversationId, onClose, onShare }: { conversationId: string; onClose: () => void; onShare: (versionIds: string[]) => void }) {
  const [documents, setDocuments] = useState<SharableDocument[]>();
  const [chosen, setChosen] = useState<string[]>([]);
  const [error, setError] = useState("");
  useEffect(() => { messagesApi.documents(conversationId).then(setDocuments).catch((loadError) => { setError(errorText(loadError, "Documents could not be loaded.")); setDocuments([]); }); }, [conversationId]);
  const toggle = (id: string) => setChosen(chosen.includes(id) ? chosen.filter((x) => x !== id) : chosen.length >= 5 ? chosen : [...chosen, id]);
  return <div className="modal-backdrop" onClick={onClose}>
    <section className="modal" role="dialog" aria-modal="true" aria-label="Share from Document Center" onClick={(event) => event.stopPropagation()}>
      <div className="modal-top"><div><span className="kicker">DOCUMENT CENTER</span><h2>Share documents</h2></div><button aria-label="Close" onClick={onClose}>×</button></div>
      <p className="cf-muted">The other party opens the current version through Tradexa; the file isn’t copied. If you remove it from the Document Center, the link stops working. Up to 5 at a time.</p>
      {error && <div className="verification-alert" role="alert">{error}</div>}
      {!documents ? <p className="verification-empty" role="status">Loading…</p> : documents.length === 0 ? <p className="verification-empty">There are no documents you can share in this conversation.</p>
        : <div className="share-document-list">{documents.map((d) => <label key={d.version_id}><input type="checkbox" checked={chosen.includes(d.version_id)} onChange={() => toggle(d.version_id)}/><span><strong>{d.label}</strong><small>{d.filename} · v{d.version} · {formatSize(d.size)}</small></span></label>)}</div>}
      <div className="modal-actions"><button className="secondary" onClick={onClose}>Cancel</button><button className="primary" disabled={chosen.length === 0} onClick={() => onShare(chosen)}>Share {chosen.length || ""}</button></div>
    </section>
  </div>;
}

function BusinessPanel({ conversation, role, go }: { conversation: Conversation; role: string; go: Go }) {
  const other = conversation.counterpart;
  const request = conversation.import_request;
  const openRecord = () => {
    if (!request) return;
    if (role === "Importer") go("Documents", { requestId: request.id });
    else if (role === "C&F Agent" && conversation.assignment_id) go("Clearance", { id: conversation.assignment_id });
    else if (role === "Exporter") go("Documents", { requestId: request.id, id: request.id });
  };
  const trade = conversation.trade_request;
  return <aside className="business-panel">
    <div className="company-mark">{initials(conversation.title)}</div>
    <h3>{conversation.title}</h3>
    <p>{other ? `${other.role}${other.name ? ` · ${other.name}` : ""}` : ""}</p>
    <Badge tone="green">Verified business on Tradexa</Badge>
    <hr/>
    <span className="kicker">{request ? "RELATED IMPORT REQUEST" : "CONVERSATION"}</span>
    {request ? <>
      <strong>{request.reference}</strong>
      <p>{request.title} · {request.port_of_entry}</p>
      <button className="secondary full" onClick={openRecord}>{role === "Importer" ? "View import request" : role === "C&F Agent" ? "View assignment" : "View order documents"}</button>
      {role === "Exporter" && <button className="text-button" onClick={() => go("Shipments", { id: request.id })}>View shipment</button>}
    </> : trade ? <>
      <strong>{trade.reference}</strong>
      <p>Trade request · {trade.status_label}. Negotiate details, quantity, price, payment and delivery here; nothing is confirmed until the importer accepts.</p>
      <button className="secondary full" onClick={() => go("TradeRequests", { id: trade.id })}>View trade request</button>
    </> : <p>{conversation.kind_label}. Not linked to an import request.</p>}
    {request && trade && <p>Negotiated as trade request {trade.reference} · the earlier messages are kept above.</p>}
    <hr/>
    <span className="kicker">PARTICIPANTS</span>
    {conversation.participants.map((p) => <p key={p.user_id}>{p.is_me ? "You" : p.company} · {p.role}</p>)}
  </aside>;
}
