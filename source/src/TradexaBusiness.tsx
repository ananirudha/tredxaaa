import { useEffect, useRef, useState } from "react";
import { adminApi, ApiError, applicationsApi, authApi, isOtpRequired, newIdempotencyKey, type AdminApplication, type AdminUser, type Application, type ApplicationStatus, type BusinessStep, type DocumentKind, type LegalStep, type PaymentMethod, type PersonalStep, type Role, type VerificationState } from "./api";
import { useAuth, type RegistrationDraft } from "./auth";
import { bdMobileError, binError, documentError, emailError, etinError, expiryDateError, pastDateError, personNameError, phoneError, placeError, referenceError, requiredError, websiteError } from "./validation";

export type BusinessRole = "Importer" | "Exporter" | "C&F Agent";

const accountDescriptions: Record<BusinessRole, string> = {
  Importer: "Register importing operations, licences and supporting trade documents.",
  Exporter: "Create an exporter profile for buyers, ERC and export documentation.",
  "C&F Agent": "Register a customs and freight agency with professional licence details.",
};

function Field({ label, required, children, className = "", error }: { label: string; required?: boolean; children: React.ReactNode; className?: string; error?: string }) {
  return <label className={`tx-field ${error ? "invalid" : ""} ${className}`}><span>{label}{required && <b>*</b>}</span>{children}{error && <small className="tx-field-error" role="alert">{error}</small>}</label>;
}

/** A chosen file, or a document already stored on the server. */
type UploadedFile = { name: string; size: number };

function UploadBox({ title, file, error, onFile }: { title: string; file?: UploadedFile; error?: string; onFile: (file: File) => void }) {
  const accept = (event: React.ChangeEvent<HTMLInputElement>) => {
    const selected = event.target.files?.[0];
    if (selected) onFile(selected);
    event.target.value = "";
  };
  return <div className={`tx-upload ${error ? "invalid" : ""}`} data-invalid={error ? "true" : undefined}><input type="file" accept=".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png" onChange={accept} aria-label={title} aria-invalid={error ? true : undefined}/><strong>{title}</strong><p>PDF, JPG or PNG · up to 10 MB · drag & drop or browse</p>{file && <div className="tx-file"><span>{file.name}</span><small>{(file.size / 1024).toFixed(1)} KB</small></div>}{error && <small className="tx-field-error" role="alert">{error}</small>}</div>;
}

type RegistrationForm = {
  fullName: string; email: string; mobile: string; designation: string;
  companyName: string; businessType: string; address: string; district: string; city: string; country: string; contactNumber: string; website: string;
  licenceNumber: string; registrationDate: string; expiryDate: string; issuingAuthority: string; licenceIssueDate: string; licenceExpiryDate: string; customsStation: string;
  tradeLicence: string; etin: string; bin: string;
};
type DocumentKey = "Licence" | "Trade" | "TIN" | "BIN";
type FormErrors = Partial<Record<keyof RegistrationForm | DocumentKey, string>>;

const documentKinds: Record<DocumentKey, DocumentKind> = { Licence: "LICENCE", Trade: "TRADE_LICENCE", TIN: "ETIN", BIN: "BIN" };

/**
 * API field name -> RegistrationForm key. The one place where the C&F agent and
 * importer/exporter shapes differ: both store their dates in the same API columns.
 */
function registrationFieldMap(role: BusinessRole): Record<string, keyof RegistrationForm | DocumentKey> {
  const agent = role === "C&F Agent";
  return {
    contact_name: "fullName", contact_email: "email", contact_phone: "mobile", designation: "designation",
    company_name: "companyName", business_type: "businessType", address: "address", district: "district", city: "city", country: "country",
    business_phone: "contactNumber", website: "website",
    licence_number: "licenceNumber", licence_registration_date: "registrationDate", licence_issue_date: "licenceIssueDate",
    licence_expiry_date: agent ? "licenceExpiryDate" : "expiryDate",
    issuing_authority: "issuingAuthority", customs_station: "customsStation",
    trade_licence_number: "tradeLicence", etin_number: "etin", bin_vat_number: "bin",
    "documents.LICENCE": "Licence", "documents.TRADE_LICENCE": "Trade", "documents.ETIN": "TIN", "documents.BIN": "BIN",
  };
}

const stepFields: Record<number, string[]> = {
  2: ["contact_name", "contact_email", "contact_phone", "designation"],
  3: ["company_name", "business_type", "address", "district", "city", "country", "business_phone", "website"],
  4: ["licence_number", "licence_registration_date", "licence_issue_date", "licence_expiry_date", "issuing_authority", "customs_station", "trade_licence_number", "etin_number", "bin_vat_number"],
};

function formFromApplication(application: Application, role: BusinessRole, current: RegistrationForm): RegistrationForm {
  const next: Record<string, string> = { ...current };
  const values = application as unknown as Record<string, unknown>;
  for (const [field, key] of Object.entries(registrationFieldMap(role))) {
    if (key in next && typeof values[field] === "string") next[key] = values[field] as string;
  }
  return next as RegistrationForm;
}

function stepPayload(step: number, form: RegistrationForm, role: BusinessRole): Record<string, string> {
  const map = registrationFieldMap(role);
  return Object.fromEntries(stepFields[step].map((field) => [field, form[map[field] as keyof RegistrationForm]]));
}

/** Server field errors keyed by API names -> the form's keys. */
function formErrorsFromApi(fields: Record<string, string>, role: BusinessRole): FormErrors {
  const map = registrationFieldMap(role);
  const errors: FormErrors = {};
  for (const [field, message] of Object.entries(fields)) if (map[field]) errors[map[field]] = message;
  return errors;
}

function firstIncompleteStep(application: Application): number {
  const incomplete = [2, 3, 4, 5].find((step) => !application.completed_steps.includes(step));
  if (incomplete) return incomplete;
  return application.payment?.status === "SUCCEEDED" ? 7 : 6;
}

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback;
}

export function RegistrationFlow({ initialRole, draft, resume = false, onComplete }: { initialRole: BusinessRole; draft: RegistrationDraft; resume?: boolean; onComplete: (role: BusinessRole) => void }) {
  const auth = useAuth();
  const [role] = useState<BusinessRole>(initialRole);
  const [step, setStep] = useState(1);
  const [files, setFiles] = useState<Partial<Record<DocumentKey, File>>>({});
  const [uploading, setUploading] = useState<Partial<Record<DocumentKey, boolean>>>({});
  const [application, setApplication] = useState<Application | null>(null);
  const [loadingApplication, setLoadingApplication] = useState(resume);
  const [saving, setSaving] = useState(false);
  const [paymentError, setPaymentError] = useState("");
  const paymentKey = useRef("");
  const [error, setError] = useState("");
  const [fieldErrors, setFieldErrors] = useState<FormErrors>({});
  const [form, setForm] = useState<RegistrationForm>({
    fullName: `${draft.firstName} ${draft.lastName}`.trim(), email: draft.email, mobile: "", designation: "",
    companyName: "", businessType: "", address: "", district: "", city: "", country: "Bangladesh", contactNumber: "", website: "",
    licenceNumber: "", registrationDate: "", expiryDate: "", issuingAuthority: "", licenceIssueDate: "", licenceExpiryDate: "", customsStation: "",
    tradeLicence: "", etin: "", bin: "",
  });
  const [payment, setPayment] = useState<PaymentMethod>("bKash");
  const [paymentState, setPaymentState] = useState<"idle" | "processing" | "success" | "failed">("idle");
  const [successModal,setSuccessModal]=useState(false);
  const [verificationEmail,setVerificationEmail]=useState(draft.email);
  const [verificationBusy,setVerificationBusy]=useState(false);
  const [verificationOtp,setVerificationOtp]=useState("");
  const [otpSent,setOtpSent]=useState(false);
  // Resuming a saved draft: the account and email were verified in an earlier session.
  const [emailVerified,setEmailVerified]=useState(resume);
  const [verificationError,setVerificationError]=useState("");
  useEffect(()=>{ if(step===8) setSuccessModal(true); },[step]);
  const steps = ["Account Type", "Personal", "Business", "Legal", "Documents", "Review", "Payment", "Confirmation"];
  const isAgent = role === "C&F Agent";
  const licenceShort = role === "Importer" ? "IRC" : "ERC";
  const legalTitle = role === "Importer" ? "IRC number" : role === "Exporter" ? "ERC number" : "C&F Agent Licence number";
  const licenceDocument = isAgent ? "C&F Agent Licence" : role === "Importer" ? "IRC certificate" : "ERC certificate";

  const validateStep = (current: number, values: RegistrationForm = form): FormErrors => {
    const errors: FormErrors = {};
    if (current === 2) {
      errors.fullName = personNameError(values.fullName);
      errors.email = emailError(values.email);
      errors.mobile = bdMobileError(values.mobile);
      errors.designation = requiredError(values.designation, "your designation", 2, 100);
    } else if (current === 3) {
      errors.companyName = requiredError(values.companyName, isAgent ? "the C&F agency name" : "the registered company name");
      errors.businessType = requiredError(values.businessType, isAgent ? "the registered business name" : "the business type");
      errors.address = requiredError(values.address, "the address", 5, 300);
      errors.district = placeError(values.district, "the district");
      errors.city = placeError(values.city, "the city");
      errors.country = placeError(values.country, "the country");
      if (!isAgent) {
        errors.contactNumber = phoneError(values.contactNumber);
        errors.website = websiteError(values.website);
      }
    } else if (current === 4) {
      errors.licenceNumber = referenceError(values.licenceNumber, legalTitle);
      if (isAgent) {
        errors.issuingAuthority = requiredError(values.issuingAuthority, "the issuing authority");
        errors.licenceIssueDate = pastDateError(values.licenceIssueDate, "licence issue date");
        errors.licenceExpiryDate = expiryDateError(values.licenceExpiryDate, values.licenceIssueDate, "licence expiry date", true);
        errors.customsStation = requiredError(values.customsStation, "the customs station or jurisdiction");
      } else {
        errors.registrationDate = pastDateError(values.registrationDate, `${licenceShort} registration date`);
        errors.expiryDate = expiryDateError(values.expiryDate, values.registrationDate, `${licenceShort} expiry date`, false);
      }
      errors.tradeLicence = referenceError(values.tradeLicence, "Trade Licence number");
      errors.etin = etinError(values.etin);
      errors.bin = binError(values.bin);
    } else if (current === 5) {
      // Documents count once they are stored on the server.
      const check = (key: DocumentKey, label: string, required: boolean) => {
        if (uploading[key]) return `Wait for the ${label} to finish uploading.`;
        if (serverDocument(key)) return "";
        const file = files[key];
        // An optional document that didn't upload is simply left out.
        if (!file || !required) return documentError(undefined, label, required);
        return documentError(file, label, required) || fieldErrors[key] || `Upload the ${label} again.`;
      };
      errors.Licence = check("Licence", licenceDocument, true);
      errors.Trade = check("Trade", "Trade Licence", true);
      errors.TIN = check("TIN", "e-TIN certificate", true);
      errors.BIN = check("BIN", "BIN certificate", false);
    }
    return Object.fromEntries(Object.entries(errors).filter(([, message]) => message)) as FormErrors;
  };

  const update = (name: keyof RegistrationForm) => (event: React.ChangeEvent<HTMLInputElement>) => {
    const values = { ...form, [name]: event.target.value };
    setForm(values);
    // Once a field has been flagged, re-check it as the person corrects it.
    if (fieldErrors[name]) setFieldErrors((current) => ({ ...current, [name]: validateStep(step, values)[name] }));
  };
  const input = (name: keyof RegistrationForm) => ({
    name,
    value: form[name],
    onChange: update(name),
    "aria-invalid": fieldErrors[name] ? true : undefined,
  });
  function serverDocument(key: DocumentKey) {
    return application?.documents.find((document) => document.kind === documentKinds[key]);
  }
  const shownFile = (key: DocumentKey): UploadedFile | undefined => {
    const stored = serverDocument(key);
    return files[key] ?? (stored ? { name: stored.filename, size: stored.size } : undefined);
  };
  const applyApplication = (saved: Application) => {
    setApplication(saved);
    setForm((current) => formFromApplication(saved, role, current));
    if (saved.payment?.status === "SUCCEEDED") setPaymentState("success");
  };

  // Load (or create) the saved application once the account exists.
  useEffect(() => {
    if (!emailVerified || application) return;
    let cancelled = false;
    applicationsApi.me()
      .then((saved) => {
        if (cancelled) return;
        applyApplication(saved);
        if (resume) setStep(firstIncompleteStep(saved));
      })
      .catch((loadError) => { if (!cancelled) setError(errorMessage(loadError, "Your application could not be loaded.")); })
      .finally(() => { if (!cancelled) setLoadingApplication(false); });
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [emailVerified]);

  const chooseFile = (key: DocumentKey, label: string, required: boolean) => async (file: File) => {
    const problem = documentError(file, label, required);
    setFiles((current) => ({ ...current, [key]: file }));
    setFieldErrors((current) => ({ ...current, [key]: problem }));
    if (problem) return;
    // Uploaded as soon as it is chosen.
    setUploading((current) => ({ ...current, [key]: true }));
    try {
      applyApplication(await applicationsApi.uploadDocument(documentKinds[key], file));
    } catch (uploadError) {
      const message = uploadError instanceof ApiError ? uploadError.fields.file || uploadError.message : errorMessage(uploadError, "The file could not be uploaded.");
      setFieldErrors((current) => ({ ...current, [key]: message }));
    } finally {
      setUploading((current) => ({ ...current, [key]: false }));
    }
  };

  const focusFirstInvalid = () => {
    window.requestAnimationFrame(() => {
      const first = window.document.querySelector<HTMLElement>(".tx-reg-main [aria-invalid='true'], .tx-reg-main [data-invalid='true']");
      first?.scrollIntoView({ behavior: "smooth", block: "center" });
      if (first instanceof HTMLInputElement) first.focus({ preventScroll: true });
    });
  };
  const showServerError = (serverError: unknown, fallback: string) => {
    const mapped = serverError instanceof ApiError ? formErrorsFromApi(serverError.fields, role) : {};
    setFieldErrors(mapped);
    setError(Object.keys(mapped).length ? "Please fix the highlighted fields to continue." : errorMessage(serverError, fallback));
    if (Object.keys(mapped).length) focusFirstInvalid();
  };
  const saveStep = (current: number): Promise<Application> => {
    const body = stepPayload(current, form, role);
    if (current === 2) return applicationsApi.savePersonal(body as PersonalStep);
    if (current === 3) return applicationsApi.saveBusiness(body as BusinessStep);
    return applicationsApi.saveLegal(body as LegalStep);
  };
  const submitApplication = async () => {
    setSaving(true);
    setError("");
    try {
      setApplication(await applicationsApi.submit());
      setStep(8);
      window.scrollTo({ top: 0 });
    } catch (submitError) {
      if (submitError instanceof ApiError && submitError.code === "APPLICATION_LOCKED") {
        // Submitted already (another tab): show the confirmation for the stored application.
        const saved = await applicationsApi.me().catch(() => null);
        if (saved?.reference) { setApplication(saved); setStep(8); return; }
      }
      showServerError(submitError, "Your application could not be submitted.");
    } finally {
      setSaving(false);
    }
  };

  const next = async () => {
    if (saving) return;
    const errors = validateStep(step);
    setFieldErrors(errors);
    if (Object.keys(errors).length) {
      setError("Please fix the highlighted fields to continue.");
      focusFirstInvalid();
      return;
    }
    setError("");
    if (step === 7) { await submitApplication(); return; }
    if (step >= 2 && step <= 4) {
      setSaving(true);
      try {
        applyApplication(await saveStep(step));
      } catch (saveError) {
        showServerError(saveError, "Your changes could not be saved.");
        return;
      } finally {
        setSaving(false);
      }
    }
    setStep(s => Math.min(8, s + 1));
    window.scrollTo({ top: 0 });
  };
  const back = () => { setError(""); setFieldErrors({}); setStep(s => Math.max(1, s - 1)); };
  const pay = async (simulateFailure = false) => {
    setPaymentState("processing");
    setPaymentError("");
    setError("");
    // One key per payment attempt, so a retried request can't charge twice.
    if (!paymentKey.current) paymentKey.current = newIdempotencyKey();
    try {
      const result = await applicationsApi.pay(payment, simulateFailure, simulateFailure ? newIdempotencyKey() : paymentKey.current);
      setApplication((current) => current ? { ...current, payment: result, can_pay: result.status !== "SUCCEEDED" } : current);
      if (result.status === "SUCCEEDED") { setPaymentState("success"); return; }
      paymentKey.current = "";
      setPaymentError(result.failure_reason || "The payment failed. Please try again.");
      setPaymentState("failed");
    } catch (payError) {
      if (payError instanceof ApiError && payError.code === "ALREADY_PAID") { setPaymentState("success"); return; }
      paymentKey.current = "";
      setPaymentError(errorMessage(payError, "The payment failed. Please try again."));
      setPaymentState("failed");
      if (payError instanceof ApiError && Object.keys(payError.fields).length) showServerError(payError, "The payment failed.");
    }
  };
  const fee = `৳${((application?.fee_amount ?? 100000) / 100).toLocaleString("en-US")}`;
  const feeCurrency = application?.fee_currency ?? "BDT";
  const saved = application ? formFromApplication(application, role, form) : form;
  const documentNames: Record<DocumentKind, string> = { LICENCE: licenceDocument, TRADE_LICENCE: "Trade Licence", ETIN: "e-TIN certificate", BIN: "BIN certificate" };
  const busy = saving || Object.values(uploading).some(Boolean);
  const sendCode = async (event: React.FormEvent) => {
    event.preventDefault();
    const problem = emailError(verificationEmail);
    if (problem) { setVerificationError(problem); return; }
    setVerificationBusy(true);
    try {
      await authApi.sendEmailOtp(verificationEmail.trim());
      setVerificationError("");
      setVerificationOtp("");
      setOtpSent(true);
    } catch (sendError) {
      setVerificationError(sendError instanceof Error ? sendError.message : "The code could not be sent.");
    } finally {
      setVerificationBusy(false);
    }
  };
  const verifyAndRegister = async () => {
    if (!/^\d{6}$/.test(verificationOtp)) { setVerificationError("Enter the 6-digit code from your email."); return; }
    setVerificationBusy(true);
    try {
      const email = verificationEmail.trim();
      const { email_verification_token } = await authApi.verifyEmailOtp(email, verificationOtp);
      // The account is created only once the email address is proven.
      await auth.register({ ...draft, email, role }, email_verification_token);
      setForm((current) => ({ ...current, email }));
      setVerificationError("");
      setEmailVerified(true);
    } catch (verifyError) {
      setVerificationError(verifyError instanceof Error ? verifyError.message : "The code could not be verified.");
    } finally {
      setVerificationBusy(false);
    }
  };
  const formatDate = (value: string) => value ? new Date(`${value}T00:00:00`).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "—";
  if (!emailVerified) return <div className="tx-registration tx-email-verification">
    <header className="tx-reg-header"><div className="logo"><span className="logo-mark"><span/><span/><span/></span><span>Trade<strong>xa</strong></span></div><span>Email verification</span></header>
    <main className="tx-email-verification-main">
      <div className="tx-email-verification-card">
        <span className="tx-pending-kicker">VERIFY YOUR EMAIL</span>
        <h1>{otpSent ? "Enter your verification code" : "Confirm your email address"}</h1>
        <p>{otpSent ? `A 6-digit verification code was sent to ${verificationEmail}.` : "We will send a 6-digit verification code to continue registration."}</p>
        {!otpSent ? <form onSubmit={sendCode} noValidate>
          <Field label="Email address" required><input type="email" autoComplete="email" value={verificationEmail} onChange={event=>{setVerificationEmail(event.target.value);setVerificationError("");}} placeholder="name@company.com" aria-invalid={verificationError ? true : undefined}/></Field>
          {verificationError&&<p className="tx-error" role="alert">{verificationError}</p>}
          <button className="tx-primary" type="submit" disabled={verificationBusy}>{verificationBusy ? "Sending…" : "Send verification code"}</button>
        </form> : <form onSubmit={(event)=>{event.preventDefault();void verifyAndRegister();}} noValidate>
          <Field label="One-time code" required><input inputMode="numeric" autoComplete="one-time-code" maxLength={6} value={verificationOtp} onChange={event=>setVerificationOtp(event.target.value.replace(/\D/g,""))} placeholder="6-digit code"/></Field>
          {verificationError&&<p className="tx-error" role="alert">{verificationError}</p>}
          <button className="tx-primary" type="submit" disabled={verificationBusy}>{verificationBusy ? "Verifying…" : "Verify and continue"}</button>
          <button className="tx-secondary" type="button" onClick={()=>{setOtpSent(false);setVerificationOtp("");setVerificationError("");}}>Change email</button>
        </form>}
        <small>The code expires in 10 minutes. Check your spam folder if it doesn't arrive.</small>
      </div>
    </main>
  </div>;
  return <div className="tx-registration">
    <header className="tx-reg-header"><div className="logo"><span className="logo-mark"><span/><span/><span/></span><span>Trade<strong>xa</strong></span></div><span>Business registration</span></header>
    <div className="tx-stepper">{steps.map((label,i)=><div key={label} className={i+1===step?"active":i+1<step?"done":""}><b>{i+1}</b><span>{label}</span></div>)}</div>
    <main className="tx-reg-main">
      <form id="tx-registration-step" noValidate onSubmit={(event) => { event.preventDefault(); if (step < 7) void next(); }}>
      {loadingApplication && <div className="tx-section-heading"><h1>Loading your application…</h1><p>Restoring the details you saved earlier.</p></div>}
      {!loadingApplication && step === 1 && <><div className="tx-section-heading"><h1>Account type confirmed</h1><p>Your selected account type is carried automatically throughout this application.</p></div><div className="tx-account tx-account-readonly"><span className="tx-account-icon">{role==="Importer"?"IN":role==="Exporter"?"EX":"C&F"}</span><h2>{role}</h2><p>{accountDescriptions[role]}</p><em>Selected account · read only</em></div></>}
      {step === 2 && <><div className="tx-section-heading"><h1>Personal information</h1><p>Tell us who will manage this {role.toLowerCase()} account.</p></div><div className="tx-form-grid">
        <Field label="Full name" required error={fieldErrors.fullName}><input {...input("fullName")} autoComplete="name" placeholder="Full name"/></Field><Field label="Email address" required error={fieldErrors.email}><input {...input("email")} type="email" autoComplete="email" placeholder="name@company.com"/></Field>
        <Field label="Mobile number" required error={fieldErrors.mobile}><input {...input("mobile")} type="tel" inputMode="tel" autoComplete="tel" placeholder="+880"/></Field><Field label={isAgent?"Designation":"Company designation"} required error={fieldErrors.designation}><input {...input("designation")} autoComplete="organization-title" placeholder="Designation"/></Field>
      </div></>}
      {step === 3 && <><div className="tx-section-heading"><h1>Business information</h1><p>Provide your registered business address.</p></div><div className="tx-form-grid">
        <Field label={isAgent?"C&F agency name":"Registered company name"} required error={fieldErrors.companyName}><input {...input("companyName")} autoComplete="organization"/></Field><Field label={isAgent?"Registered business name":"Business type"} required error={fieldErrors.businessType}><input {...input("businessType")}/></Field>
        <Field label="Address" required className="tx-span" error={fieldErrors.address}><input {...input("address")} autoComplete="street-address"/></Field><Field label="District" required error={fieldErrors.district}><input {...input("district")}/></Field><Field label="City" required error={fieldErrors.city}><input {...input("city")} autoComplete="address-level2"/></Field>
        <Field label="Country" required error={fieldErrors.country}><input {...input("country")} autoComplete="country-name"/></Field>{!isAgent&&<Field label="Business contact number" required error={fieldErrors.contactNumber}><input {...input("contactNumber")} type="tel" inputMode="tel"/></Field>}
        {!isAgent&&<Field label="Website (optional)" error={fieldErrors.website}><input {...input("website")} type="url" inputMode="url" placeholder="https://"/></Field>}
      </div></>}
      {step === 4 && <><div className="tx-section-heading"><h1>Legal information</h1><p>Enter licence and tax details for verification.</p></div><div className="tx-form-grid">
        <Field label={legalTitle} required error={fieldErrors.licenceNumber}><input {...input("licenceNumber")}/></Field>{isAgent?<Field label="Issuing authority" required error={fieldErrors.issuingAuthority}><input {...input("issuingAuthority")}/></Field>:<Field label={`${licenceShort} registration date`} required error={fieldErrors.registrationDate}><input {...input("registrationDate")} type="date"/></Field>}
        {isAgent ? <><Field label="Licence issue date" required error={fieldErrors.licenceIssueDate}><input {...input("licenceIssueDate")} type="date"/></Field><Field label="Licence expiry date" required error={fieldErrors.licenceExpiryDate}><input {...input("licenceExpiryDate")} type="date"/></Field><Field label="Customs station/jurisdiction" required error={fieldErrors.customsStation}><input {...input("customsStation")}/></Field></> :
          <><Field label={`${licenceShort} expiry date (if applicable)`} error={fieldErrors.expiryDate}><input {...input("expiryDate")} type="date"/></Field></>}
        <Field label="Trade Licence number" required error={fieldErrors.tradeLicence}><input {...input("tradeLicence")}/></Field><Field label="e-TIN number" required error={fieldErrors.etin}><input {...input("etin")} inputMode="numeric" maxLength={14}/></Field><Field label="BIN/VAT number (optional)" error={fieldErrors.bin}><input {...input("bin")} inputMode="numeric" maxLength={16}/></Field>
      </div></>}
      {step === 5 && <><div className="tx-section-heading"><h1>Document upload</h1><p>Upload clear, readable copies. PDF, JPG and PNG are supported.</p></div><div className="tx-upload-grid">
        <UploadBox title={`${licenceDocument} *`} file={shownFile("Licence")} error={fieldErrors.Licence} onFile={chooseFile("Licence", licenceDocument, true)}/>
        <UploadBox title="Trade Licence *" file={shownFile("Trade")} error={fieldErrors.Trade} onFile={chooseFile("Trade", "Trade Licence", true)}/><UploadBox title="e-TIN certificate *" file={shownFile("TIN")} error={fieldErrors.TIN} onFile={chooseFile("TIN", "e-TIN certificate", true)}/><UploadBox title="BIN certificate (optional)" file={shownFile("BIN")} error={fieldErrors.BIN} onFile={chooseFile("BIN", "BIN certificate", false)}/>
      </div></>}
      {step === 6 && <><div className="tx-section-heading"><h1>Review application</h1><p>Confirm the information below before payment.</p></div><div className="tx-review">
        <section><h3>Account & personal</h3><button type="button" onClick={()=>setStep(2)}>Edit personal</button><dl><dt>Account type</dt><dd>{role}</dd><dt>Applicant</dt><dd>{saved.fullName}</dd><dt>Email</dt><dd>{saved.email}</dd><dt>Mobile</dt><dd>{saved.mobile}</dd><dt>Designation</dt><dd>{saved.designation}</dd></dl></section>
        <section><h3>Business & legal</h3><button type="button" onClick={()=>setStep(3)}>Edit business</button><dl><dt>{isAgent?"C&F agency":"Company"}</dt><dd>{saved.companyName}</dd><dt>Address</dt><dd>{[saved.address, saved.city, saved.district, saved.country].filter(Boolean).join(", ")}</dd>{!isAgent&&<><dt>Contact number</dt><dd>{saved.contactNumber}</dd></>}<dt>{legalTitle}</dt><dd>{saved.licenceNumber}</dd>{isAgent?<><dt>Licence validity</dt><dd>{formatDate(saved.licenceIssueDate)} – {formatDate(saved.licenceExpiryDate)}</dd></>:<><dt>{licenceShort} registered</dt><dd>{formatDate(saved.registrationDate)}{saved.expiryDate?` · expires ${formatDate(saved.expiryDate)}`:""}</dd></>}<dt>Trade Licence</dt><dd>{saved.tradeLicence}</dd><dt>e-TIN</dt><dd>{saved.etin}</dd>{saved.bin&&<><dt>BIN/VAT</dt><dd>{saved.bin}</dd></>}</dl></section>
        <section><h3>Documents</h3><button type="button" onClick={()=>setStep(5)}>Edit documents</button>{(application?.documents ?? []).map(d=><p key={d.kind}>{documentNames[d.kind]}: {d.filename} ({(d.size/1024).toFixed(1)} KB)</p>)}</section>
      </div></>}
      {step === 7 && <><div className="tx-section-heading"><h1>Registration payment</h1><p>Frontend demonstration only. No real payment will be processed.</p></div><div className="tx-payment-layout"><div className="tx-payment-methods">{(["bKash","Nagad","Debit/Credit card"] as const).map(m=><button type="button" key={m} className={payment===m?"selected":""} onClick={()=>setPayment(m)} disabled={paymentState==="success"}><b>{m}</b><span>{m==="bKash"?"Mobile payment":m==="Nagad"?"Mobile payment":"Card payment"}</span></button>)}</div><aside><h3>Payment summary</h3><dl><dt>Registration fee</dt><dd>{fee}</dd><dt>Processing</dt><dd>৳0</dd><dt>Total</dt><dd>{fee} {feeCurrency}</dd></dl>{paymentState==="failed"?<p className="tx-error">{paymentError || "Mock payment failed. Please try again."}</p>:null}<button type="button" className="tx-primary" onClick={()=>void pay()} disabled={paymentState==="processing"||paymentState==="success"}>{paymentState==="processing"?"Processing mock payment…":paymentState==="success"?"Payment successful":"Confirm Payment"}</button><button type="button" className="tx-link" onClick={()=>void pay(true)} disabled={paymentState==="processing"||paymentState==="success"}>Simulate failed payment</button></aside></div>{paymentState==="success"&&<button type="button" className="tx-primary tx-continue" onClick={()=>void next()} disabled={saving}>{saving?"Submitting…":"Continue to confirmation"}</button>}</>}
      {step === 8 && <div className="tx-success"><span>✓</span><h1>Application submitted</h1><p>Your application and registration payment have been received. A confirmation email with your application ID has been sent to {auth.user?.email ?? draft.email}.</p><div><b>Application ID</b><strong>{application?.reference ?? "—"}</strong></div><button type="button" className="tx-primary" onClick={()=>onComplete(role)}>View verification status</button>
        {successModal&&<div className="tx-success-modal-backdrop"><div className="tx-success-modal" role="dialog" aria-modal="true"><span className="tx-success-icon">✓</span><h2>Application Submitted Successfully!</h2><p>Thank you for registering with Tradexa!<br/><br/>Your business registration and submitted documents have been received successfully.<br/><br/>Our verification team will carefully review your information and submitted documents. The verification process may take up to 24 hours.<br/><br/>You will receive an email notification once your business has been successfully verified.<br/><br/>Thank you for your patience!</p><b>Expected review: up to 24 hours</b><button type="button" className="tx-primary" onClick={()=>{setSuccessModal(false);onComplete(role);}}>Continue to Tradexa</button></div></div>}
      </div>}
      </form>
      {error && <p className="tx-error" role="alert">{error}</p>}
    </main>
    {step < 8 && <footer className="tx-reg-footer"><button type="button" className="tx-secondary" onClick={back} disabled={step===1}>Back</button>{step===7 ? <button type="button" className="tx-primary" onClick={paymentState==="success"?()=>void next():()=>setError("Complete the mock payment first.")} disabled={saving}>{saving?"Submitting…":"Next"}</button> : <button type="submit" form="tx-registration-step" className="tx-primary" disabled={busy||loadingApplication}>{saving?"Saving…":Object.values(uploading).some(Boolean)?"Uploading…":step===6?"Proceed to payment":"Next"}</button>}</footer>}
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
  const auth = useAuth();
  const [identity,setIdentity]=useState("");
  const [password,setPassword]=useState("");
  const [show,setShow]=useState(false);
  const [error,setError]=useState("");
  const submit=async(event:React.FormEvent)=>{event.preventDefault(); {const problem=emailError(identity);if(problem){setError(problem);return;}} try { const response=await authApi.login(identity.trim(),password,false); if(isOtpRequired(response)){setError("Your account was approved. Log in from the main sign-in page to enter your one-time code.");return;} auth.acceptSession(response); setError(""); if(response.user.must_change_password) onTemporarySuccess(); else onNormalSuccess(); } catch(loginError) { setError(loginError instanceof Error?loginError.message:"Login failed."); }};
  return <div className="tx-password-login"><h1>Log in to Tradexa</h1><p>Log in with your registered email address and password.</p><form onSubmit={submit}><label>Email address<input type="email" autoComplete="email" placeholder="name@company.com" value={identity} onChange={e=>{setIdentity(e.target.value);setError("");}} required/></label><label>Password<div className="tx-password-field"><input type={show?"text":"password"} value={password} onChange={e=>setPassword(e.target.value)} required/><button type="button" onClick={()=>setShow(s=>!s)}>{show?"Hide":"Show"}</button></div></label>{error&&<p className="tx-error">{error}</p>}<button className="tx-primary" type="submit">Log in</button></form></div>;
}

export function ChangePassword({ onComplete }: { onComplete: () => void }) {
  const auth = useAuth();
  const [busy,setBusy]=useState(false);
  const [current,setCurrent]=useState("");
  const [next,setNext]=useState("");
  const [confirm,setConfirm]=useState("");
  const [show,setShow]=useState(false);
  const [error,setError]=useState("");
  const valid=next.length>=8&&/[A-Z]/.test(next)&&/[a-z]/.test(next)&&/\d/.test(next)&&/[^A-Za-z0-9]/.test(next);
  const save=async(event:React.FormEvent)=>{event.preventDefault();if(!valid){setError("The new password does not meet all requirements.");return;}if(next!==confirm){setError("Password confirmation does not match.");return;}if(next===current){setError("The new password must be different from your current password.");return;}setBusy(true);try{await auth.changePassword(current,next);setError("");onComplete();}catch(changeError){setError(changeError instanceof Error?changeError.message:"Your password could not be changed.");}finally{setBusy(false);}};
  return <div className="tx-change-password"><div className="tx-card"><h1>Create Your New Password</h1><p>For your account security, please change your temporary password before accessing your Tradexa dashboard.</p><form onSubmit={save}>
    <label>Current temporary password<div className="tx-password-field"><input type={show?"text":"password"} value={current} onChange={e=>setCurrent(e.target.value)} required/><button type="button" onClick={()=>setShow(s=>!s)}>{show?"Hide":"Show"}</button></div></label>
    <label>New password<div className="tx-password-field"><input type={show?"text":"password"} value={next} onChange={e=>setNext(e.target.value)} required/><button type="button" onClick={()=>setShow(s=>!s)}>{show?"Hide":"Show"}</button></div></label>
    <label>Confirm new password<input type={show?"text":"password"} value={confirm} onChange={e=>setConfirm(e.target.value)} required/></label>
    <div className="tx-strength"><i style={{width:`${[next.length>=8,/[A-Z]/.test(next),/[a-z]/.test(next),/\d/.test(next),/[^A-Za-z0-9]/.test(next)].filter(Boolean).length*20}%`}}/></div>
    <ul className="tx-requirements"><li className={next.length>=8?"met":""}>Minimum 8 characters</li><li className={/[A-Z]/.test(next)?"met":""}>Uppercase letter</li><li className={/[a-z]/.test(next)?"met":""}>Lowercase letter</li><li className={/\d/.test(next)?"met":""}>Number</li><li className={/[^A-Za-z0-9]/.test(next)?"met":""}>Special character</li></ul>
    {error&&<p className="tx-error">{error}</p>}<button className="tx-primary" type="submit" disabled={busy}>Save New Password</button>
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

const adminTabs: Record<string, { status?: VerificationState; role?: Role }> = {
  "Pending Applications": { status: "PENDING_VERIFICATION" },
  Importers: { role: "Importer" },
  Exporters: { role: "Exporter" },
  "C&F Agents": { role: "C&F Agent" },
};
const applicationStatusLabels: Record<ApplicationStatus, string> = {
  DRAFT: "Draft",
  SUBMITTED: "Submitted",
  APPROVED: "Approved",
  REJECTED: "Rejected",
};
const adminDocumentLabels: Record<DocumentKind, string> = {
  LICENCE: "Licence (IRC / ERC / C&F)",
  TRADE_LICENCE: "Trade Licence",
  ETIN: "e-TIN certificate",
  BIN: "BIN certificate",
};
const adminStatusLabels: Record<VerificationState, string> = {
  EMAIL_UNVERIFIED: "Email unverified",
  PENDING_VERIFICATION: "Pending",
  APPROVED: "Approved",
  REJECTED: "Rejected",
  VERIFIED: "Verified",
};

export function AdminDashboard() {
  const [selected,setSelected]=useState("Pending Applications");
  const [approvalEmail,setApprovalEmail]=useState("");
  const [users,setUsers]=useState<AdminUser[]>([]);
  const [localStatus,setLocalStatus]=useState<Record<string,string>>({});
  const [error,setError]=useState("");
  const [viewing,setViewing]=useState<{ user: AdminUser; application: AdminApplication } | null>(null);
  const cards=[["Total Importers","184"],["Total Exporters","127"],["Total C&F Agents","63"],["Pending Applications","38"],["Approved Businesses","301"],["Rejected Applications","19"],["Expired Authentications","14"],["Registration Revenue","৳184,000"],["Renewal Revenue","৳62,500"]];
  useEffect(()=>{
    let cancelled=false;
    adminApi.listUsers({...adminTabs[selected],size:50})
      .then(page=>{if(!cancelled){setUsers(page.items);setError("");}})
      .catch(loadError=>{if(!cancelled){setUsers([]);setError(loadError instanceof Error?loadError.message:"Applications could not be loaded.");}});
    return ()=>{cancelled=true;};
  },[selected]);
  const replace=(updated:AdminUser)=>{setUsers(list=>list.map(user=>user.id===updated.id?updated:user));setViewing(current=>current&&current.user.id===updated.id?null:current);};
  const viewApplication=async(user:AdminUser)=>{try{setViewing({user,application:await adminApi.application(user.id)});setError("");}catch(viewError){setViewing(null);setError(viewError instanceof Error?viewError.message:"The application could not be loaded.");}};
  const openDocument=async(user:AdminUser,kind:DocumentKind)=>{
    // Opened synchronously so the browser doesn't treat it as a pop-up, then pointed at the file.
    const tab=window.open("","_blank");
    try{const url=URL.createObjectURL(await adminApi.document(user.id,kind));if(tab)tab.location.href=url;else window.location.assign(url);window.setTimeout(()=>URL.revokeObjectURL(url),60_000);setError("");}
    catch(openError){tab?.close();setError(openError instanceof Error?openError.message:"The document could not be opened.");}
  };
  const approve=async(user:AdminUser)=>{try{replace(await adminApi.approve(user.id));setApprovalEmail(user.email);setError("");}catch(actionError){setError(actionError instanceof Error?actionError.message:"The application could not be approved.");}};
  const reject=async(user:AdminUser)=>{const reason=window.prompt(`Reason for rejecting ${user.company||user.name}:`);if(!reason?.trim())return;try{replace(await adminApi.reject(user.id,reason.trim()));setError("");}catch(actionError){setError(actionError instanceof Error?actionError.message:"The application could not be rejected.");}};
  const rows=users.map(user=>[user.id,user.application_reference||(user.application_status?applicationStatusLabels[user.application_status]:"Not started"),user.company||user.name,user.role,localStatus[user.id]||`${adminStatusLabels[user.verification_status]}${user.application_status?` · ${applicationStatusLabels[user.application_status]}`:""}`]);
  return <div className="tx-page tx-admin"><PageHead eyebrow="ADMINISTRATION" title="Tradexa verification operations" sub="Application review workspace"/><div className="tx-overview-cards">{cards.map(([label,value])=><article className="tx-card" key={label}><span>{label}</span><strong>{value}</strong></article>)}</div><section className="tx-card"><div className="tx-admin-tabs">{Object.keys(adminTabs).map(t=><button className={selected===t?"active":""} onClick={()=>setSelected(t)} key={t}>{t}</button>)}</div>{error&&<p className="tx-error">{error}</p>}<div className="tx-table"><div className="tx-table-row head"><b>Application</b><b>Business</b><b>Type</b><b>Status</b><b>Actions</b></div>{rows.map((row,i)=><div className="tx-table-row" key={row[0]}><span>{row[1]}</span><span>{row[2]}</span><span>{row[3]}</span><span>{row[4]}</span><div><button onClick={()=>void viewApplication(users[i])}>View application</button><button onClick={()=>void approve(users[i])}>Approve Application</button><button onClick={()=>void reject(users[i])}>Reject Application</button><button onClick={()=>setLocalStatus(v=>({...v,[users[i].id]:"Additional Information"}))}>Request Additional Information</button></div></div>)}</div></section>{viewing&&(()=>{const a=viewing.application;const agent=a.account_type==="C&F Agent";const date=(v:string|null)=>v?new Date(`${v}T00:00:00`).toLocaleDateString(undefined,{day:"numeric",month:"short",year:"numeric"}):"—";const paid=a.payments.find(p=>p.status==="SUCCEEDED");return <section className="tx-card tx-email-preview"><h3>Application {a.reference??"(not submitted)"} · {applicationStatusLabels[a.status]}</h3><p>{viewing.user.email} · {a.account_type}{a.submitted_at?` · submitted ${new Date(a.submitted_at).toLocaleString()}`:""}</p><div className="tx-review">
      <section><h3>Applicant</h3><dl><dt>Name</dt><dd>{a.contact_name??"—"}</dd><dt>Email</dt><dd>{a.contact_email??"—"}</dd><dt>Mobile</dt><dd>{a.contact_phone??"—"}</dd><dt>Designation</dt><dd>{a.designation??"—"}</dd></dl></section>
      <section><h3>Business & legal</h3><dl><dt>{agent?"C&F agency":"Company"}</dt><dd>{a.company_name??"—"}</dd><dt>{agent?"Registered business name":"Business type"}</dt><dd>{a.business_type??"—"}</dd><dt>Address</dt><dd>{[a.address,a.city,a.district,a.country].filter(Boolean).join(", ")||"—"}</dd>{!agent&&<><dt>Contact number</dt><dd>{a.business_phone??"—"}</dd><dt>Website</dt><dd>{a.website??"—"}</dd></>}<dt>Licence number</dt><dd>{a.licence_number??"—"}</dd>{agent?<><dt>Issuing authority</dt><dd>{a.issuing_authority??"—"}</dd><dt>Licence validity</dt><dd>{date(a.licence_issue_date)} – {date(a.licence_expiry_date)}</dd><dt>Customs station</dt><dd>{a.customs_station??"—"}</dd></>:<><dt>Registered</dt><dd>{date(a.licence_registration_date)}{a.licence_expiry_date?` · expires ${date(a.licence_expiry_date)}`:""}</dd></>}<dt>Trade Licence</dt><dd>{a.trade_licence_number??"—"}</dd><dt>e-TIN</dt><dd>{a.etin_number??"—"}</dd><dt>BIN/VAT</dt><dd>{a.bin_vat_number??"—"}</dd></dl></section>
      <section><h3>Documents & payment</h3>{a.documents.length?a.documents.map(d=><p key={d.kind}>{adminDocumentLabels[d.kind]}: {d.filename} ({(d.size/1024).toFixed(1)} KB) <button type="button" className="tx-link" onClick={()=>void openDocument(viewing.user,d.kind)}>Open</button></p>):<p>No documents uploaded.</p>}<dl><dt>Payment</dt><dd>{paid?`${paid.method} · ৳${(paid.amount/100).toLocaleString("en-US")} ${paid.currency} · ${paid.paid_at?new Date(paid.paid_at).toLocaleString():""}`:a.payments.length?`${a.payments.length} failed attempt(s)`:"Not paid"}</dd>{a.review_note&&<><dt>Review note</dt><dd>{a.review_note}</dd></>}</dl></section>
    </div><button type="button" className="tx-secondary" onClick={()=>setViewing(null)}>Close</button></section>;})()}{approvalEmail&&<section className="tx-card tx-email-preview"><h3>Approval email sent</h3><p><b>Subject:</b> Your Tradexa Business Account Has Been Verified!</p><p>Sent to {approvalEmail}. When they next log in with their password, they'll receive a one-time code by email to finish signing in.</p><small>Requesting additional information is not connected to the server yet.</small></section>}</div>;
}

function PageHead({eyebrow,title,sub}:{eyebrow:string,title:string,sub:string}){return <div className="tx-page-head"><span>{eyebrow}</span><h1>{title}</h1><p>{sub}</p></div>}

export function PendingVerification({ role, email, onLogin }: { role: BusinessRole; email: string; onLogin: () => void }) {
  return <div className="tx-pending-page"><div className="tx-pending-card"><div className="tx-pending-icon">✓</div><span className="tx-pending-kicker">APPLICATION RECEIVED</span><h1>Your application has been submitted successfully!</h1><p>Thank you for registering with Tradexa. Your account is currently under review. Our team will verify your information within 24 hours.</p><dl><dt>Registered email</dt><dd>{email || "Not available"}</dd><dt>Account type</dt><dd>{role}</dd><dt>Verification status</dt><dd>Pending verification</dd></dl><div className="tx-pending-note"><b>Login access will be provided after verification.</b><p>A verification email or mock OTP will be sent to your registered email address. This frontend prototype does not send email or provide server-side route protection.</p></div><button className="tx-primary" onClick={onLogin}>Return to login</button></div></div>;
}

export function MockOTPVerification({ email, rememberMe = false, onVerified, onBack }: { email: string; rememberMe?: boolean; onVerified: () => void; onBack: () => void }) {
  const auth = useAuth();
  const [code,setCode]=useState("");
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const verify=async(event:React.FormEvent)=>{event.preventDefault();if(code.length!==6){setError("Enter the 6-digit code from your email.");return;}setBusy(true);try{await auth.verifyLoginOtp(email,code,rememberMe);setError("");onVerified();}catch(verifyError){setError(verifyError instanceof Error?verifyError.message:"The code could not be verified.");}finally{setBusy(false);}};
  return <div className="tx-mock-otp"><h2>Verify your approved account</h2><p>We sent a 6-digit code to <b>{email}</b>. It expires in 10 minutes.</p><form onSubmit={verify}><label>One-time code<input inputMode="numeric" autoComplete="one-time-code" maxLength={6} value={code} onChange={e=>setCode(e.target.value.replace(/\D/g,""))} placeholder="6-digit code"/></label>{error&&<p className="tx-error">{error}</p>}<button className="tx-primary" type="submit" disabled={busy}>Verify and continue</button><button className="tx-secondary" type="button" onClick={onBack}>Back to login</button></form></div>;
}
