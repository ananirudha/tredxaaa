import { useState } from "react";
import { errorMessage } from "../lib/api";
import { formatDate } from "../lib/shipments";
import { formatMoney, REVIEW_STATUS, reviewsApi, type Review, type ReviewOffer, type ReviewScope } from "../lib/reviews";
import { Icon } from "./Icon";
import { Badge } from "./ui";

/** Order a review from the configured C&F partner. Prices and partner come from the server. */
export function ReviewModal({ offer, shipmentId, documentCount, document, onClose, onCreated }: {
  offer: ReviewOffer;
  shipmentId: string;
  documentCount: number;
  document: { id: string; name: string; related: { id: string; name: string }[] } | null;
  onClose: () => void;
  onCreated: (review: Review) => void;
}) {
  const [scope, setScope] = useState<ReviewScope>(document && offer.per_document ? "DOCUMENTS" : "FULL_SET");
  const [note, setNote] = useState("");
  const [agreed, setAgreed] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const chosen = document ? [document.id, ...document.related.map((r) => r.id)] : [];
  const count = scope === "DOCUMENTS" ? chosen.length : documentCount;
  const perDocTotal = offer.per_document ? { ...offer.per_document, amount_minor: offer.per_document.amount_minor * chosen.length } : null;
  const price = scope === "DOCUMENTS" ? perDocTotal : offer.full_set;

  const submit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSaving(true);
    setError("");
    try {
      onCreated(await reviewsApi.create(shipmentId, { scope, document_ids: scope === "DOCUMENTS" ? chosen : [], note: note.trim(), share_consent: agreed }));
    } catch (createError) {
      setError(errorMessage(createError, "The review could not be requested."));
    } finally {
      setSaving(false);
    }
  };

  return <div className="modal-backdrop" onClick={onClose}><form className="modal review-modal" role="dialog" aria-labelledby="review-title" onClick={(e) => e.stopPropagation()} onSubmit={submit}>
    <div className="modal-top"><div><span className="kicker">HUMAN DOCUMENT REVIEW</span><h2 id="review-title">Ask {offer.partner_name} to check</h2></div><button type="button" onClick={onClose} aria-label="Close">×</button></div>
    <div className="review-options">
      {document && offer.per_document && <label className={scope === "DOCUMENTS" ? "active" : ""}><input type="radio" name="scope" checked={scope === "DOCUMENTS"} onChange={() => setScope("DOCUMENTS")}/><span><strong>{document.related.length ? `This document and ${document.related.length === 1 ? "the one" : `the ${document.related.length}`} it disagrees with` : "This document"}</strong><small>{[document.name, ...document.related.map((r) => r.name)].join(", ")}{document.related.length ? ". The reviewer needs both sides to settle a difference." : ""}</small></span><b>{formatMoney(perDocTotal)}</b></label>}
      {offer.full_set && <label className={scope === "FULL_SET" ? "active" : ""}><input type="radio" name="scope" checked={scope === "FULL_SET"} onChange={() => setScope("FULL_SET")}/><span><strong>All documents of this shipment</strong><small>{documentCount} document{documentCount === 1 ? "" : "s"} as they are now</small></span><b>{formatMoney(offer.full_set)}</b></label>}
    </div>
    <label>Anything the reviewer should look at? (optional)<textarea value={note} onChange={(e) => setNote(e.target.value)} maxLength={2000} rows={3} placeholder="e.g. Please confirm the quantity difference"/></label>
    {offer.turnaround_note && <p className="modal-note">{offer.turnaround_note}</p>}
    <label className="consent-check"><input type="checkbox" checked={agreed} onChange={(e) => setAgreed(e.target.checked)}/><span>I agree to share {count === 1 ? "this document" : `these ${count} documents`} with {offer.partner_name} for this review. They can open {count === 1 ? "it" : "them"} only after payment, for up to {offer.access_days} days or until the review is done.</span></label>
    <div className="payment-total"><span>Total</span><strong>{formatMoney(price)}</strong></div>
    <p className="modal-note">Payment is not taken here. After you send the request you will see how to pay; the review starts once Tradexa records your payment.</p>
    {error && <p className="auth-error" role="alert">{error}</p>}
    <div className="modal-actions"><button type="button" className="secondary" onClick={onClose}>Cancel</button><button className="primary" type="submit" disabled={!agreed || saving || !price || count === 0}>{saving ? "Sending..." : "Request review"}</button></div>
  </form></div>;
}

/** Status of the shipment's latest review, shown above the document list. */
export function ReviewBanner({ review, onCancelled }: { review: Review; onCancelled: (review: Review) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [label, tone] = REVIEW_STATUS[review.status];
  const cancel = async () => {
    setBusy(true);
    setError("");
    try {
      onCancelled(await reviewsApi.cancel(review.id));
    } catch (cancelError) {
      setError(errorMessage(cancelError, "The review could not be cancelled."));
    } finally {
      setBusy(false);
    }
  };
  const docs = `${review.documents.length} document${review.documents.length === 1 ? "" : "s"}`;
  let text = "";
  if (review.status === "PAYMENT_PENDING") text = review.payment_instructions || "Tradexa will contact you with payment details.";
  else if (review.status === "SUBMITTED") text = `Payment recorded${review.paid_at ? ` on ${formatDate(review.paid_at)}` : ""}. ${review.reviewer_company_name ?? "The reviewer"} will start soon.`;
  else if (review.status === "IN_REVIEW") text = `${review.reviewer_company_name ?? "The reviewer"} is checking ${docs}.`;
  else if (review.status === "CANCELLED") text = review.cancel_reason ? `Cancelled: ${review.cancel_reason}` : "This review was cancelled.";
  return <section className={`review-banner ${review.status === "COMPLETED" ? (review.outcome === "ISSUES_FOUND" ? "issues" : "clear") : ""}`}>
    <span className="review-icon"><Icon name={review.status === "COMPLETED" ? (review.outcome === "ISSUES_FOUND" ? "alert" : "check") : "users"} size={16}/></span>
    <div>
      <strong>Human review {review.reference} · {docs} · {formatMoney(review.price)}</strong>
      {review.status === "COMPLETED" ? <>
        <p>{review.outcome === "ISSUES_FOUND" ? "Issues found" : "No issues found"} by {review.reviewer_company_name ?? "the reviewer"}{review.completed_at ? ` on ${formatDate(review.completed_at)}` : ""}. {review.summary}</p>
        {review.items.length > 0 && <ul className="review-items">{review.items.map((item, i) => <li key={i} className={item.decision === "PROBLEM" ? "bad" : "ok"}><Icon name={item.decision === "PROBLEM" ? "alert" : "check"} size={12}/><span><b>{item.label}</b>: {item.decision === "PROBLEM" ? "problem" : item.decision === "ACCEPTABLE" ? "difference accepted" : "looks right"}{item.comment ? `. ${item.comment}` : ""}</span></li>)}</ul>}
      </> : <p>{text}</p>}
      {error && <p className="auth-error" role="alert">{error}</p>}
    </div>
    <div className="review-side"><Badge tone={tone}>{label}</Badge>{review.status === "PAYMENT_PENDING" && <button className="text-button" disabled={busy} onClick={() => { void cancel(); }}>Cancel request</button>}</div>
  </section>;
}
