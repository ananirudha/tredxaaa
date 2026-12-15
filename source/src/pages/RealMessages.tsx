import { useCallback, useEffect, useRef, useState } from "react";
import { Icon } from "../components/Icon";
import { Badge, PageTitle } from "../components/ui";
import { api, errorMessage } from "../lib/api";
import { initials, messagingApi, shortTime, type ChatMessage, type Conversation } from "../lib/messaging";
import { reviewerApi, type Review } from "../lib/reviews";
import { shipmentsApi, type ShipmentSummary } from "../lib/shipments";

const REFRESH_MS = 15000;

function dayLabel(iso: string): string {
  const d = new Date(iso);
  const today = new Date();
  if (d.toDateString() === today.toDateString()) return "Today";
  if (d.toDateString() === new Date(today.getTime() - 86400000).toDateString()) return "Yesterday";
  return d.toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" });
}

/** Messages on real data: team threads and threads with the review partner on a human review. */
export function RealMessages({ importer, initialConversationId, openDocuments, onChanged }: { importer: boolean; initialConversationId?: string; openDocuments: (shipmentId: string) => void; onChanged: () => void }) {
  const [list, setList] = useState<Conversation[] | null>(null);
  const [selectedId, setSelectedId] = useState(initialConversationId ?? "");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [filter, setFilter] = useState("");
  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState("");
  const endRef = useRef<HTMLDivElement>(null);

  const loadList = useCallback(async (prefer?: string) => {
    try {
      const items = await messagingApi.list();
      setList(items);
      setSelectedId((current) => prefer || current || (window.innerWidth > 560 ? items[0]?.id : "") || "");
    } catch (e) {
      setError(errorMessage(e, "Conversations could not be loaded."));
      setList([]);
    }
  }, []);
  useEffect(() => { void loadList(); }, [loadList]);

  const loadMessages = useCallback(async (id: string, markRead: boolean) => {
    try {
      setMessages(await messagingApi.messages(id));
      if (markRead) { await messagingApi.read(id); onChanged(); }
    } catch (e) {
      setError(errorMessage(e, "Messages could not be loaded."));
    }
  }, [onChanged]);

  useEffect(() => {
    if (!selectedId) { setMessages([]); return; }
    void loadMessages(selectedId, true).then(() => loadList());
    const timer = window.setInterval(() => { void loadMessages(selectedId, true); void loadList(); }, REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [selectedId, loadMessages, loadList]);
  useEffect(() => { endRef.current?.scrollIntoView({ block: "end" }); }, [messages]);

  const current = list?.find((c) => c.id === selectedId) ?? null;
  const send = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!current || !draft.trim()) return;
    setSending(true);
    setError("");
    try {
      const m = await messagingApi.send(current.id, draft);
      setMessages((prev) => [...prev, m]);
      setDraft("");
      void loadList();
    } catch (sendError) {
      setError(errorMessage(sendError, "The message could not be sent."));
    } finally {
      setSending(false);
    }
  };

  const shown = (list ?? []).filter((c) => !filter.trim() || `${c.subject} ${c.counterpart} ${c.shipment_reference ?? ""} ${c.review_reference ?? ""}`.toLowerCase().includes(filter.trim().toLowerCase()));

  return <>
    <PageTitle title="Messages" sub={importer ? "Talk with your team about a shipment, and with your C&F review partner about a human review." : "Conversations with importers about the reviews shared with you."} action={<button className="primary" onClick={() => setCreating(true)}><Icon name="chat" size={15}/>{importer ? "New conversation" : "Message an importer"}</button>}/>
    {error && <p className="auth-error" role="alert">{error}</p>}
    <div className={`messenger ${current ? "has-chat" : "no-chat"}`}>
      <aside className="conversation-list"><div className="small-search"><Icon name="search"/><input placeholder="Search conversations" value={filter} onChange={(e) => setFilter(e.target.value)}/></div>
        {list === null ? <p className="panel-empty">Loading…</p> : shown.length === 0 ? <p className="panel-empty">{list.length ? "No matches." : importer ? "No conversations yet. Start one with your team, or open the thread on a human review." : "No conversations yet. Importers can message you about a review once it's shared with you."}</p>
          : shown.map((c) => <button className={c.id === selectedId ? "active" : ""} key={c.id} onClick={() => setSelectedId(c.id)}>
            <div className="avatar">{c.kind === "REVIEW" ? initials(c.counterpart) : <Icon name="users" size={15}/>}</div>
            <div><strong>{c.subject}</strong><p>{c.last_message_preview ? `${c.last_message_sender ? `${c.last_message_sender}: ` : ""}${c.last_message_preview}` : "No messages yet"}</p></div>
            <span>{shortTime(c.last_message_at ?? c.created_at)}{c.unread > 0 && <em>{c.unread}</em>}</span>
          </button>)}
      </aside>
      <section className="chat-window">
        {!current ? <div className="chat-empty"><Icon name="chat"/><p>Choose a conversation.</p></div> : <>
          <div className="chat-head"><div className="avatar">{current.kind === "REVIEW" ? initials(current.counterpart) : <Icon name="users" size={15}/>}</div><div><strong>{current.subject}</strong><span>{current.counterpart}{current.shipment_reference ? ` · Shipment ${current.shipment_reference}` : ""}</span></div><button className="chat-back" onClick={() => setSelectedId("")} aria-label="Back to conversations">‹</button></div>
          <div className="messages">
            {messages.length === 0 && <p className="panel-empty">No messages yet. Say hello.</p>}
            {messages.map((m, i) => {
              const newDay = i === 0 || dayLabel(messages[i - 1].created_at) !== dayLabel(m.created_at);
              return <div key={m.id}>{newDay && <div className="date-line"><span>{dayLabel(m.created_at)}</span></div>}
                <div className={`bubble ${m.mine ? "mine" : "theirs"}`}>{!m.mine && <b className="bubble-from">{m.sender_name}{!m.from_my_company && m.sender_company ? ` · ${m.sender_company}` : ""}</b>}<p>{m.body}</p><span>{new Date(m.created_at).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })}</span></div></div>;
            })}
            <div ref={endRef}/>
          </div>
          {current.can_post
            ? <form className="message-box" onSubmit={send}><input placeholder="Write a message..." value={draft} maxLength={4000} onChange={(e) => setDraft(e.target.value)} aria-label="Message"/><button className="send" type="submit" disabled={sending || !draft.trim()}>{sending ? "Sending" : "Send"}</button></form>
            : <p className="chat-readonly">{importer ? "You can read this conversation but your role can't post." : "This review is finished, so the conversation is read-only."}</p>}
        </>}
      </section>
      <aside className="business-panel">{current && <>
        <div className="company-mark">{current.kind === "REVIEW" ? initials(current.counterpart) : <Icon name="users"/>}</div>
        <h3>{current.counterpart}</h3>
        <p>{current.kind === "REVIEW" ? "Human review conversation" : "Only people in your company can see this."}</p>
        <Badge tone={current.kind === "REVIEW" ? "blue" : "slate"}>{current.kind === "REVIEW" ? "Shared with review partner" : "Team only"}</Badge>
        {current.review_reference && <><hr/><span className="kicker">REVIEW</span><strong>{current.review_reference}</strong></>}
        {current.shipment_reference && <><hr/><span className="kicker">SHIPMENT</span><strong>{current.shipment_reference}</strong>{importer && current.shipment_id && <button className="secondary full" onClick={() => openDocuments(current.shipment_id!)}>Open documents</button>}</>}
        {current.kind === "REVIEW" && <p className="modal-note">The review partner sees this conversation only while they can see the review.</p>}
      </>}</aside>
    </div>
    {creating && <NewConversation importer={importer} onClose={() => setCreating(false)} onCreated={(c) => { setCreating(false); void loadList(c.id); setSelectedId(c.id); }}/>}
  </>;
}

function NewConversation({ importer, onClose, onCreated }: { importer: boolean; onClose: () => void; onCreated: (c: Conversation) => void }) {
  const [kind, setKind] = useState<"TEAM" | "REVIEW">(importer ? "TEAM" : "REVIEW");
  const [subject, setSubject] = useState("");
  const [shipmentId, setShipmentId] = useState("");
  const [reviewId, setReviewId] = useState("");
  const [shipments, setShipments] = useState<ShipmentSummary[]>([]);
  const [reviews, setReviews] = useState<Review[]>([]);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!importer) {
      // A reviewer can only message about reviews currently shared with them.
      reviewerApi.queue().then((q) => {
        const open = q.filter((t) => t.access_expires_at).map((t) => ({ id: t.id, reference: t.reference, shipment_reference: `${t.importer_company_name ?? "Importer"} · ${t.shipment_reference}`, status: t.status }) as Review);
        setReviews(open);
        if (open[0]) setReviewId(open[0].id);
      }).catch(() => setReviews([]));
      return;
    }
    shipmentsApi.list().then((p) => setShipments(p.items)).catch(() => setShipments([]));
    api<Review[]>("/reviews").then((r) => { const open = r.filter((x) => x.status !== "CANCELLED"); setReviews(open); if (open[0]) setReviewId(open[0].id); }).catch(() => setReviews([]));
  }, [importer]);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setError("");
    try {
      onCreated(await messagingApi.create(kind === "TEAM" ? { kind, subject: subject.trim(), shipment_id: shipmentId || null } : { kind, review_request_id: reviewId }));
    } catch (createError) {
      setError(errorMessage(createError, "The conversation could not be started."));
    } finally {
      setSaving(false);
    }
  };
  return <div className="modal-backdrop" onClick={onClose}><form className="modal" role="dialog" aria-labelledby="new-conv" onClick={(e) => e.stopPropagation()} onSubmit={submit}>
    <div className="modal-top"><div><span className="kicker">MESSAGES</span><h2 id="new-conv">New conversation</h2></div><button type="button" onClick={onClose} aria-label="Close">×</button></div>
    {importer && <label>With<select value={kind} onChange={(e) => setKind(e.target.value as "TEAM" | "REVIEW")}><option value="TEAM">My team</option><option value="REVIEW" disabled={!reviews.length}>C&F review partner, about a review{reviews.length ? "" : " (no reviews yet)"}</option></select></label>}
    {kind === "TEAM" ? <>
      <label>Subject<input value={subject} onChange={(e) => setSubject(e.target.value)} maxLength={200} required placeholder="e.g. Port charges for the cotton shipment"/></label>
      <label>Shipment (optional)<select value={shipmentId} onChange={(e) => setShipmentId(e.target.value)}><option value="">None</option>{shipments.map((s) => <option key={s.id} value={s.id}>{s.reference} · {s.title}</option>)}</select></label>
    </> : <>
      <label>Review<select value={reviewId} onChange={(e) => setReviewId(e.target.value)}>{reviews.map((r) => <option key={r.id} value={r.id}>{r.reference} · {r.shipment_reference} ({r.status.replace("_", " ").toLowerCase()})</option>)}</select></label>
      {importer ? <p className="modal-note">Your review partner sees this conversation only once the review is paid and shared with them, and until their access ends. If a conversation already exists for this review, it opens.</p> : <p className="modal-note">{reviews.length ? "The importer's team sees this conversation. If one already exists for this review, it opens." : "No reviews are shared with you right now."}</p>}
    </>}
    {error && <p className="auth-error" role="alert">{error}</p>}
    <div className="modal-actions"><button type="button" className="secondary" onClick={onClose}>Cancel</button><button className="primary" type="submit" disabled={saving || (kind === "REVIEW" && !reviewId)}>{saving ? "Starting..." : "Start conversation"}</button></div>
  </form></div>;
}
