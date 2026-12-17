import { useEffect, useState } from "react";

export type BusinessRole = "Importer" | "Exporter" | "C&F Agent";

const accountDescriptions: Record<BusinessRole, string> = {
  Importer: "Register importing operations, licences and supporting trade documents.",
  Exporter: "Create an exporter profile for buyers, ERC and export documentation.",
  "C&F Agent": "Register a customs and freight agency with professional licence details.",
};

function Field({ label, required, children, className = "" }: { label: string; required?: boolean; children: React.ReactNode; className?: string }) {
  return <label className={`tx-field ${className}`}><span>{label}{required && <b>*</b>}</span>{children}</label>;
}

function UploadBox({ title, onFile }: { title: string; onFile: (file: File) => void }) {
  const [file, setFile] = useState<File>();
  const accept = (event: React.ChangeEvent<HTMLInputElement>) => {
    const selected = event.target.files?.[0];
    if (selected) { setFile(selected); onFile(selected); }
  };
  return <div className="tx-upload"><input type="file" accept=".pdf,.jpg,.jpeg,.png" onChange={accept}/><strong>{title}</strong><p>PDF, JPG or PNG · drag & drop or browse</p>{file && <div className="tx-file"><span>{file.name}</span><small>{(file.size / 1024).toFixed(1)} KB</small></div>}</div>;
}

export function RegistrationFlow({ initialRole, onComplete }: { initialRole: BusinessRole; onComplete: (role: BusinessRole) => void }) {
  const [role, setRole] = useState<BusinessRole>(initialRole);
  const [step, setStep] = useState(1);
  const [files, setFiles] = useState<Record<string, File>>({});
  const [error, setError] = useState("");
  const [payment, setPayment] = useState("bKash");
  const [paymentState, setPaymentState] = useState<"idle" | "processing" | "success" | "failed">("idle");
  const [successModal,setSuccessModal]=useState(false);
  const [verificationEmail,setVerificationEmail]=useState("");
  const [verificationOtp,setVerificationOtp]=useState("");
  const [otpSent,setOtpSent]=useState(false);
  const [emailVerified,setEmailVerified]=useState(false);
  const [verificationError,setVerificationError]=useState("");
  useEffect(()=>{ if(step===8) setSuccessModal(true); },[step]);
  const steps = ["Account Type", "Personal", "Business", "Legal", "Documents", "Review", "Payment", "Confirmation"];
  const next = () => { setError(""); setStep(s => Math.min(8, s + 1)); };
  const pay = () => {
    setPaymentState("processing");
    window.setTimeout(() => setPaymentState("success"), 700);
  };
  const legalTitle = role === "Importer" ? "IRC number" : role === "Exporter" ? "ERC number" : "C&F Agent Licence number";
  if (!emailVerified) return <div className="tx-registration tx-email-verification">
    <header className="tx-reg-header"><div className="logo"><span className="logo-mark"><span/><span/><span/></span><span>Trade<strong>xa</strong></span></div><span>Email verification</span></header>
    <main className="tx-email-verification-main">
      <div className="tx-email-verification-card">
        <span className="tx-pending-kicker">VERIFY YOUR EMAIL</span>
        <h1>{otpSent ? "Enter your verification code" : "Confirm your email address"}</h1>
        <p>{otpSent ? `A 6-digit verification code was sent to ${verificationEmail}.` : "We will send a 6-digit verification code to continue registration."}</p>
        {!otpSent ? <form onSubmit={(event)=>{event.preventDefault();if(!verificationEmail.trim()){setVerificationError("Enter an email address.");return;}setVerificationError("");setOtpSent(true);}}>
          <Field label="Email address" required><input type="email" required value={verificationEmail} onChange={event=>setVerificationEmail(event.target.value)} placeholder="name@company.com"/></Field>
          {verificationError&&<p className="tx-error">{verificationError}</p>}
          <button className="tx-primary" type="submit">Send verification code</button>
        </form> : <form onSubmit={(event)=>event.preventDefault()}>
          <Field label="One-time code" required><input inputMode="numeric" maxLength={6} value={verificationOtp} onChange={event=>setVerificationOtp(event.target.value.replace(/\D/g,""))} placeholder="123456"/></Field>
          {verificationError&&<p className="tx-error">{verificationError}</p>}
          <button className="tx-primary" type="button" onClick={()=>{if(verificationOtp==="123456"){setVerificationError("");setEmailVerified(true);}else setVerificationError("Invalid mock OTP. Use 123456 for this prototype.");}}>Verify and continue</button>
          <button className="tx-secondary" type="button" onClick={()=>{setOtpSent(false);setVerificationOtp("");setVerificationError("");}}>Change email</button>
        </form>}
        <small>Frontend demonstration: use 123456 as the mock OTP.</small>
      </div>
    </main>
  </div>;
  return <div className="tx-registration">
    <header className="tx-reg-header"><div className="logo"><span className="logo-mark"><span/><span/><span/></span><span>Trade<strong>xa</strong></span></div><span>Business registration</span></header>
    <div className="tx-stepper">{steps.map((label,i)=><div key={label} className={i+1===step?"active":i+1<step?"done":""}><b>{i+1}</b><span>{label}</span></div>)}</div>
    <main className="tx-reg-main">
      {step === 1 && <><div className="tx-section-heading"><h1>Account type confirmed</h1><p>Your selected account type is carried automatically throughout this application.</p></div><div className="tx-account tx-account-readonly"><span className="tx-account-icon">{role==="Importer"?"IN":role==="Exporter"?"EX":"C&F"}</span><h2>{role}</h2><p>{accountDescriptions[role]}</p><em>Selected account · read only</em></div></>}
      {step === 2 && <><div className="tx-section-heading"><h1>Personal information</h1><p>Tell us who will manage this {role.toLowerCase()} account.</p></div><div className="tx-form-grid">
        <Field label="Full name" required><input required placeholder="Full name"/></Field><Field label="Email address" required><input type="email" required placeholder="name@company.com"/></Field>
        <Field label="Mobile number" required><input type="tel" required placeholder="+880"/></Field><Field label={role==="C&F Agent"?"Designation":"Company designation"} required><input required placeholder="Designation"/></Field>
      </div></>}
      {step === 3 && <><div className="tx-section-heading"><h1>Business information</h1><p>Provide your registered business address.</p></div><div className="tx-form-grid">
        <Field label={role==="C&F Agent"?"C&F agency name":"Registered company name"} required><input required/></Field><Field label={role==="C&F Agent"?"Registered business name":"Business type"} required><input required/></Field>
        <Field label="Address" required className="tx-span"><input required/></Field><Field label="District" required><input required/></Field><Field label="City" required><input required/></Field>
        <Field label="Country" required><input required defaultValue="Bangladesh"/></Field>{role!=="C&F Agent"&&<Field label="Business contact number" required><input required/></Field>}
        {role!=="C&F Agent"&&<Field label="Website (optional)"><input type="url" placeholder="https://"/></Field>}
      </div></>}
      {step === 4 && <><div className="tx-section-heading"><h1>Legal information</h1><p>Enter licence and tax details for verification.</p></div><div className="tx-form-grid">
        <Field label={legalTitle} required><input required/></Field>{role==="C&F Agent"?<Field label="Issuing authority" required><input required/></Field>:<Field label={`${role==="Importer"?"IRC":"ERC"} registration date`} required><input type="date" required/></Field>}
        {role==="C&F Agent" ? <><Field label="Licence issue date" required><input type="date" required/></Field><Field label="Licence expiry date" required><input type="date" required/></Field><Field label="Customs station/jurisdiction" required><input required/></Field></> :
          <><Field label={`${role==="Importer"?"IRC":"ERC"} expiry date (if applicable)`}><input type="date"/></Field></>}
        <Field label="Trade Licence number" required><input required/></Field><Field label="e-TIN number" required><input required/></Field><Field label="BIN/VAT number (optional)"><input/></Field>
      </div></>}
      {step === 5 && <><div className="tx-section-heading"><h1>Document upload</h1><p>Upload clear, readable copies. PDF, JPG and PNG are supported.</p></div><div className="tx-upload-grid">
        <UploadBox title={role==="C&F Agent"?"C&F Agent Licence":role==="Importer"?"IRC certificate":"ERC certificate"} onFile={f=>setFiles(v=>({...v,"Licence":f}))}/>
        <UploadBox title="Trade Licence" onFile={f=>setFiles(v=>({...v,"Trade":f}))}/><UploadBox title="e-TIN certificate" onFile={f=>setFiles(v=>({...v,"TIN":f}))}/><UploadBox title="BIN certificate (optional)" onFile={f=>setFiles(v=>({...v,"BIN":f}))}/>
      </div></>}
      {step === 6 && <><div className="tx-section-heading"><h1>Review application</h1><p>Confirm the information below before payment.</p></div><div className="tx-review">
        <section><h3>Account & personal</h3><button onClick={()=>setStep(2)}>Edit personal</button><dl><dt>Account type</dt><dd>{role}</dd><dt>Applicant</dt><dd>Application details</dd></dl></section>
        <section><h3>Business & legal</h3><button onClick={()=>setStep(3)}>Edit business</button><dl><dt>Country</dt><dd>Bangladesh</dd><dt>Legal identifier</dt><dd>{legalTitle}</dd></dl></section>
        <section><h3>Documents</h3><button onClick={()=>setStep(5)}>Edit documents</button>{Object.keys(files).length ? Object.entries(files).map(([k,f])=><p key={k}>{k}: {f.name} ({(f.size/1024).toFixed(1)} KB)</p>) : <p>No documents selected in this demo.</p>}</section>
      </div></>}
      {step === 7 && <><div className="tx-section-heading"><h1>Registration payment</h1><p>Frontend demonstration only. No real payment will be processed.</p></div><div className="tx-payment-layout"><div className="tx-payment-methods">{["bKash","Nagad","Debit/Credit card"].map(m=><button key={m} className={payment===m?"selected":""} onClick={()=>setPayment(m)}><b>{m}</b><span>{m==="bKash"?"Mobile payment":m==="Nagad"?"Mobile payment":"Card payment"}</span></button>)}</div><aside><h3>Payment summary</h3><dl><dt>Registration fee</dt><dd>৳1,000</dd><dt>Processing</dt><dd>৳0</dd><dt>Total</dt><dd>৳1,000 BDT</dd></dl>{paymentState==="failed"?<p className="tx-error">Mock payment failed. Please try again.</p>:null}<button className="tx-primary" onClick={pay} disabled={paymentState==="processing"}>{paymentState==="processing"?"Processing mock payment…":paymentState==="success"?"Payment successful":"Confirm Payment"}</button><button className="tx-link" onClick={()=>setPaymentState("failed")}>Simulate failed payment</button></aside></div>{paymentState==="success"&&<button className="tx-primary tx-continue" onClick={next}>Continue to confirmation</button>}</>}
      {step === 8 && <div className="tx-success"><span>✓</span><h1>Application submitted</h1><p>Your mock payment and application have been recorded locally for demonstration.</p><div><b>Application ID</b><strong>TRX-2026-1042</strong></div><button className="tx-primary" onClick={()=>onComplete(role)}>View verification status</button>
        {successModal&&<div className="tx-success-modal-backdrop"><div className="tx-success-modal" role="dialog" aria-modal="true"><span className="tx-success-icon">✓</span><h2>Application Submitted Successfully!</h2><p>Thank you for registering with Tradexa!<br/><br/>Your business registration and submitted documents have been received successfully.<br/><br/>Our verification team will carefully review your information and submitted documents. The verification process may take up to 24 hours.<br/><br/>You will receive an email notification once your business has been successfully verified.<br/><br/>Thank you for your patience!</p><b>Expected review: up to 24 hours</b><button className="tx-primary" onClick={()=>{setSuccessModal(false);onComplete(role);}}>Continue to Tradexa</button></div></div>}
      </div>}
      {error && <p className="tx-error">{error}</p>}
    </main>
    {step < 8 && <footer className="tx-reg-footer"><button className="tx-secondary" onClick={()=>step===1?setRole(initialRole):setStep(s=>s-1)} disabled={step===1}>Back</button><button className="tx-primary" onClick={step===7?(paymentState==="success"?next:()=>setError("Complete the mock payment first.")):next}>{step===6?"Proceed to payment":"Next"}</button></footer>}
  </div>;
}

export function VerificationStatus({ status: initialStatus = "Under Review", role = "Importer" }: { status?: string; role?: BusinessRole }) {
  const [status,setStatus]=useState(initialStatus);
  const [seconds,setSeconds]=useState(18*60*60);
  const [missing,setMissing]=useState<File>();
  const statuses=["Application Submitted","Payment Confirmed","Under Verification","Document Review","Verification Approved"];
  const hours=Math.floor(seconds/3600), minutes=Math.floor((seconds%3600)/60);
  return <div className="tx-page"><PageHead eyebrow="24-HOUR REVIEW" title="Your Business is Under Verification" sub="Registration was submitted successfully. Our team is reviewing the business information and submitted legal documents. Email notification is simulated in this frontend."/>
    <div className="tx-status-grid"><section className="tx-card"><div className="tx-status-head"><span className="tx-status-badge">{status}</span><div><small>Expected remaining review time</small><strong>{String(hours).padStart(2,"0")}:{String(minutes).padStart(2,"0")}:00</strong></div></div><div className="tx-timeline">{statuses.map((s,i)=><div key={s} className={i<3?"done":i===3?"current":""}><b>{i<3?"✓":i+1}</b><span>{s}</span></div>)}</div><button className="tx-secondary" onClick={()=>setSeconds(s=>Math.max(0,s-3600))}>Refresh mock countdown</button></section>
    <aside className="tx-card tx-app-summary"><h3>Application details</h3><dl><dt>Application ID</dt><dd>TRX-2026-1042</dd><dt>Business name</dt><dd>Dhaka Trade Imports Ltd.</dd><dt>Account type</dt><dd>{role}</dd><dt>Submitted</dt><dd>17 Dec 2026</dd><dt>Payment</dt><dd>Mock confirmed</dd></dl></aside></div>
    <div className="tx-card tx-status-controls"><h3>Demo status screens</h3><div>{["Pending Verification","Under Review","Additional Information Required","Approved","Rejected","Expired"].map(s=><button key={s} className={status===s?"selected":""} onClick={()=>setStatus(s)}>{s}</button>)}</div>
    {status==="Additional Information Required"&&<div className="tx-missing"><h4>Corrected or missing documents required</h4><input type="file" accept=".pdf,.jpg,.png" onChange={e=>e.target.files?.[0]&&setMissing(e.target.files[0])}/>{missing&&<p>{missing.name} selected</p>}<button className="tx-primary">Submit documents</button></div>}
    </div>
  </div>;
}

export function PasswordLogin({ onTemporarySuccess, onNormalSuccess }: { onTemporarySuccess: () => void; onNormalSuccess: () => void }) {
  const [identity,setIdentity]=useState("");
  const [password,setPassword]=useState("");
  const [show,setShow]=useState(false);
  const [error,setError]=useState("");
  const submit=(event:React.FormEvent)=>{event.preventDefault(); if(!identity){setError("Enter your registered email address or mobile number.");return;} if(password==="12345678"){setError("");onTemporarySuccess();}else if(password.length>=8){setError("");onNormalSuccess();}else setError("Invalid mock password. Use 12345678 for temporary-password login.");};
  return <div className="tx-password-login"><h1>Log in to Tradexa</h1><p>Frontend mock password login. Temporary password: <b>12345678</b></p><form onSubmit={submit}><label>Email address or mobile number<input value={identity} onChange={e=>setIdentity(e.target.value)} required/></label><label>Password<div className="tx-password-field"><input type={show?"text":"password"} value={password} onChange={e=>setPassword(e.target.value)} required/><button type="button" onClick={()=>setShow(s=>!s)}>{show?"Hide":"Show"}</button></div></label>{error&&<p className="tx-error">{error}</p>}<button className="tx-primary" type="submit">Log in</button></form></div>;
}

export function ChangePassword({ onComplete }: { onComplete: () => void }) {
  const [current,setCurrent]=useState("");
  const [next,setNext]=useState("");
  const [confirm,setConfirm]=useState("");
  const [show,setShow]=useState(false);
  const [error,setError]=useState("");
  const valid=next.length>=8&&/[A-Z]/.test(next)&&/[a-z]/.test(next)&&/\d/.test(next)&&/[^A-Za-z0-9]/.test(next);
  const save=(event:React.FormEvent)=>{event.preventDefault();if(current!=="12345678"){setError("Enter the temporary password 12345678.");return;}if(!valid){setError("The new password does not meet all requirements.");return;}if(next!==confirm){setError("Password confirmation does not match.");return;}if(next==="12345678"){setError("The temporary password cannot be reused.");return;}setError("");onComplete();};
  return <div className="tx-change-password"><div className="tx-card"><h1>Create Your New Password</h1><p>For your account security, please change your temporary password before accessing your Tradexa dashboard.</p><form onSubmit={save}>
    <label>Current temporary password<div className="tx-password-field"><input type={show?"text":"password"} value={current} onChange={e=>setCurrent(e.target.value)} required/><button type="button" onClick={()=>setShow(s=>!s)}>{show?"Hide":"Show"}</button></div></label>
    <label>New password<div className="tx-password-field"><input type={show?"text":"password"} value={next} onChange={e=>setNext(e.target.value)} required/><button type="button" onClick={()=>setShow(s=>!s)}>{show?"Hide":"Show"}</button></div></label>
    <label>Confirm new password<input type={show?"text":"password"} value={confirm} onChange={e=>setConfirm(e.target.value)} required/></label>
    <div className="tx-strength"><i style={{width:`${[next.length>=8,/[A-Z]/.test(next),/[a-z]/.test(next),/\d/.test(next),/[^A-Za-z0-9]/.test(next)].filter(Boolean).length*20}%`}}/></div>
    <ul className="tx-requirements"><li className={next.length>=8?"met":""}>Minimum 8 characters</li><li className={/[A-Z]/.test(next)?"met":""}>Uppercase letter</li><li className={/[a-z]/.test(next)?"met":""}>Lowercase letter</li><li className={/\d/.test(next)?"met":""}>Number</li><li className={/[^A-Za-z0-9]/.test(next)?"met":""}>Special character</li></ul>
    {error&&<p className="tx-error">{error}</p>}<button className="tx-primary" type="submit">Save New Password</button>
  </form></div></div>;
}

export function BusinessDashboard() {
  const [status,setStatus]=useState("Verified Business");
  const badges=["Pending Verification","Verified Business","Additional Information Required","Rejected","Expired"];
  return <div className="tx-page"><PageHead eyebrow="BUSINESS VERIFICATION" title="Compliance overview" sub="Tradexa authentication and licence status"/><div className="tx-compliance-grid"><section className="tx-card tx-company-card"><div className="tx-company-mark">DT</div><div><h2>Dhaka Trade Imports Ltd.</h2><p>Importer · Tradexa Verification ID <b>TX-VER-24018</b></p><span className={`tx-verification ${status==="Verified Business"?"verified":"attention"}`}>{status}</span></div></section><section className="tx-card"><h3>Authentication</h3><dl className="tx-details"><dt>IRC number</dt><dd>IRC-2026-1842</dd><dt>Issue date</dt><dd>18 Dec 2025</dd><dt>Expiry date</dt><dd>17 Dec 2026</dd><dt>Next renewal</dt><dd>17 Nov 2026</dd><dt>Registration payment</dt><dd>Mock confirmed</dd></dl></section></div><div className="tx-card tx-status-controls"><h3>Verification badge demo</h3><div>{badges.map(b=><button key={b} className={status===b?"selected":""} onClick={()=>setStatus(b)}>{b}</button>)}</div></div></div>;
}

export function RenewalPage() {
  const [status,setStatus]=useState<"idle"|"processing"|"success">("idle");
  const [method,setMethod]=useState("bKash");
  const renew=()=>{setStatus("processing");window.setTimeout(()=>setStatus("success"),700)};
  return <div className="tx-page"><PageHead eyebrow="ANNUAL AUTHENTICATION" title="Renew business verification" sub="Mock renewal workflow"/><div className="tx-renew-layout"><section className="tx-card"><h3>Current authentication</h3><p className="tx-renew-status">Expires 17 Dec 2026</p><div className="tx-notices"><b>30 days before expiry</b><p>Renewal reminder will appear in notifications.</p><b>7 days before expiry</b><p>Urgent renewal reminder.</p><b>Expiry date</b><p>Status may change to Expired.</p></div></section><aside className="tx-card"><h3>Renewal fee</h3><strong className="tx-fee">৳500 <small>/ year</small></strong><label>Payment method<select value={method} onChange={e=>setMethod(e.target.value)}><option>bKash</option><option>Nagad</option><option>Debit/Credit card</option></select></label>{status==="success"?<div className="tx-renew-success"><b>Renewal successful (simulated)</b><p>Updated expiry date: 17 Dec 2027</p></div>:<button className="tx-primary" onClick={renew} disabled={status==="processing"}>{status==="processing"?"Processing…":"Renew Now"}</button>}</aside></div></div>;
}

export function AdminDashboard() {
  const [selected,setSelected]=useState("Pending Applications");
  const [approvalEmail,setApprovalEmail]=useState(false);
  const cards=[["Total Importers","184"],["Total Exporters","127"],["Total C&F Agents","63"],["Pending Applications","38"],["Approved Businesses","301"],["Rejected Applications","19"],["Expired Authentications","14"],["Registration Revenue","৳184,000"],["Renewal Revenue","৳62,500"]];
  const [rows,setRows]=useState([
    ["TRX-1042","Dhaka Trade Imports","Importer","Pending"],
    ["TRX-1038","Bengal Export House","Exporter","Under Review"],
    ["TRX-1031","Eastern C&F Services","C&F Agent","Additional Information"],
  ]);
  const update=(index:number,status:string)=>{setRows(r=>r.map((row,i)=>i===index?[...row.slice(0,3),status]:row));const mockStatus=status==="Approved"?"APPROVED":status==="Rejected"?"REJECTED":status==="Additional Information"?"ADDITIONAL_INFORMATION":status;localStorage.setItem("tradexa-verification-status",mockStatus);localStorage.setItem("tradexa-verification-timestamp",new Date().toISOString());window.dispatchEvent(new Event("tradexa-verification-changed"));if(status==="Approved"){setApprovalEmail(true);localStorage.setItem("tradexa-mock-otp","123456");}};
  return <div className="tx-page tx-admin"><PageHead eyebrow="ADMINISTRATION" title="Tradexa verification operations" sub="Mock application review workspace"/><div className="tx-overview-cards">{cards.map(([label,value])=><article className="tx-card" key={label}><span>{label}</span><strong>{value}</strong></article>)}</div><section className="tx-card"><div className="tx-admin-tabs">{["Pending Applications","Importers","Exporters","C&F Agents"].map(t=><button className={selected===t?"active":""} onClick={()=>setSelected(t)} key={t}>{t}</button>)}</div><div className="tx-table"><div className="tx-table-row head"><b>Application</b><b>Business</b><b>Type</b><b>Status</b><b>Actions</b></div>{rows.map((row,i)=><div className="tx-table-row" key={row[0]}><span>{row[0]}</span><span>{row[1]}</span><span>{row[2]}</span><span>{row[3]}</span><div><button onClick={()=>update(i,"Approved")}>Approve Application</button><button onClick={()=>update(i,"Rejected")}>Reject Application</button><button onClick={()=>update(i,"Additional Information")}>Request Additional Information</button></div></div>)}</div></section>{approvalEmail&&<section className="tx-card tx-email-preview"><h3>Mock approval email generated</h3><p><b>Subject:</b> Your Tradexa Business Account Has Been Verified!</p><p>Congratulations! Your business registration has been successfully verified. Temporary Password: <b>12345678</b>. For security reasons, change this temporary password immediately after first login.</p><small>This is a frontend simulation; no email was sent.</small></section>}</div>;
}

function PageHead({eyebrow,title,sub}:{eyebrow:string,title:string,sub:string}){return <div className="tx-page-head"><span>{eyebrow}</span><h1>{title}</h1><p>{sub}</p></div>}

export function PendingVerification({ role, email, onLogin }: { role: BusinessRole; email: string; onLogin: () => void }) {
  return <div className="tx-pending-page"><div className="tx-pending-card"><div className="tx-pending-icon">✓</div><span className="tx-pending-kicker">APPLICATION RECEIVED</span><h1>Your application has been submitted successfully!</h1><p>Thank you for registering with Tradexa. Your account is currently under review. Our team will verify your information within 24 hours.</p><dl><dt>Registered email</dt><dd>{email || "Not available"}</dd><dt>Account type</dt><dd>{role}</dd><dt>Verification status</dt><dd>Pending verification</dd></dl><div className="tx-pending-note"><b>Login access will be provided after verification.</b><p>A verification email or mock OTP will be sent to your registered email address. This frontend prototype does not send email or provide server-side route protection.</p></div><button className="tx-primary" onClick={onLogin}>Return to login</button></div></div>;
}

export function MockOTPVerification({ email, onVerified, onBack }: { email: string; onVerified: () => void; onBack: () => void }) {
  const [code,setCode]=useState("");
  const [error,setError]=useState("");
  const verify=(event:React.FormEvent)=>{event.preventDefault();if(code==="123456"){localStorage.setItem("tradexa-verification-status","VERIFIED");setError("");onVerified();}else setError("Invalid mock OTP. Use 123456 for this prototype.");};
  return <div className="tx-mock-otp"><h2>Verify your approved account</h2><p>A mock approval OTP was sent to <b>{email}</b>. No email or SMS is sent in this frontend-only prototype.</p><form onSubmit={verify}><label>Mock one-time code<input inputMode="numeric" maxLength={6} value={code} onChange={e=>setCode(e.target.value.replace(/\D/g,""))} placeholder="123456"/></label>{error&&<p className="tx-error">{error}</p>}<button className="tx-primary" type="submit">Verify and continue</button><button className="tx-secondary" type="button" onClick={onBack}>Back to login</button></form></div>;
}
