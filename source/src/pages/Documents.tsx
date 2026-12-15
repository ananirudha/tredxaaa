import { useState } from "react";
import { Icon } from "../components/Icon";
import { Badge, PageTitle } from "../components/ui";
import type { Page } from "../types";

const docs = [
  ["Commercial Invoice", "CI-24018-v2.pdf", "Mismatch Detected", "red", "Required"],
  ["Detailed Packing List", "packing-list-final.pdf", "Verified", "green", "Required"],
  ["Letter of Credit (LC)", "LC-0098734.pdf", "Verified", "green", "Required"],
  ["Insurance Cover Note", "insurance-cover.pdf", "Processing", "blue", "Conditional"],
  ["Certificate of Origin", "—", "Not Uploaded", "slate", "Required"],
  ["Phytosanitary Certificate", "—", "Not Applicable", "grey", "Not applicable"],
];

export function Documents() {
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
