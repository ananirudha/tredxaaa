import { useEffect, useState } from "react";
import { Icon } from "../components/Icon";
import { PasswordField } from "../components/ui";
import { auth, errorMessage, type Me } from "../lib/api";
import { ForgotPasswordFlow } from "./ForgotPasswordFlow";

type GoogleIdentityResponse = { credential?: string };
type GoogleIdentityClient = {
  initialize: (options: { client_id: string; callback: (response: GoogleIdentityResponse) => void }) => void;
  prompt: () => void;
};

declare global {
  interface Window {
    google?: { accounts: { id: GoogleIdentityClient } };
  }
}

let googleIdentityScript: Promise<void> | undefined;

function loadGoogleIdentityScript(): Promise<void> {
  if (window.google) return Promise.resolve();
  if (!googleIdentityScript) {
    googleIdentityScript = new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src = "https://accounts.google.com/gsi/client";
      script.async = true;
      script.onload = () => resolve();
      script.onerror = () => {
        googleIdentityScript = undefined;
        reject(new Error("Google sign-in could not be loaded."));
      };
      document.head.appendChild(script);
    });
  }
  return googleIdentityScript.then(() => {
    if (!window.google) {
      googleIdentityScript = undefined;
      throw new Error("Google sign-in did not initialize. Please try again.");
    }
  });
}

type Invitation = { token: string };

function readUrlToken(name: string): string {
  return new URLSearchParams(window.location.search).get(name) ?? "";
}

function clearUrlTokens() {
  const url = new URL(window.location.href);
  url.searchParams.delete("reset_token");
  url.searchParams.delete("invite_token");
  window.history.replaceState(null, "", url.pathname + url.search + url.hash);
}

export function AuthPage({ onSignedIn }: { onSignedIn: (me: Me) => void }) {
  const [resetToken] = useState(() => readUrlToken("reset_token"));
  const [invitation, setInvitation] = useState<Invitation | null>(() => {
    const token = readUrlToken("invite_token");
    return token ? { token } : null;
  });
  const [mode, setMode] = useState<"login" | "register">("login");
  const [showIntro, setShowIntro] = useState(true);
  const [firstName, setFirstName] = useState("");
  const [lastName, setLastName] = useState("");
  const [loginEmail, setLoginEmail] = useState("");
  const [registerEmail, setRegisterEmail] = useState("");
  const [loginPassword, setLoginPassword] = useState("");
  const [registerPassword, setRegisterPassword] = useState("");
  const [rememberMe, setRememberMe] = useState(false);
  const [acceptedTerms, setAcceptedTerms] = useState(false);
  const [formError, setFormError] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [forgotPassword, setForgotPassword] = useState(Boolean(resetToken));
  const [googleError, setGoogleError] = useState("");
  const [googleLoading, setGoogleLoading] = useState(false);
  useEffect(() => {
    const duration = window.matchMedia("(prefers-reduced-motion: reduce)").matches ? 100 : 2200;
    const timer = window.setTimeout(() => setShowIntro(false), duration);
    return () => window.clearTimeout(timer);
  }, []);
  const switchMode = (next: "login" | "register") => {
    setMode(next);
    setFormError("");
  };
  const submit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSubmitting(true);
    setFormError("");
    try {
      const me = invitation
        ? await auth.acceptInvitation({ token: invitation.token, first_name: firstName.trim(), last_name: lastName.trim(), password: registerPassword })
        : mode === "register"
          ? await auth.register({ first_name: firstName.trim(), last_name: lastName.trim(), email: registerEmail.trim(), password: registerPassword, accepted_terms: acceptedTerms })
          : await auth.login(loginEmail.trim(), loginPassword, rememberMe);
      clearUrlTokens();
      onSignedIn(me);
    } catch (signInError) {
      setFormError(errorMessage(signInError));
    } finally {
      setSubmitting(false);
    }
  };
  const authenticateGoogleCredential = async (credential?: string) => {
    if (!credential) {
      setGoogleError("Google did not return an identity credential. Please try again.");
      setGoogleLoading(false);
      return;
    }
    setGoogleLoading(true);
    setGoogleError("");
    try {
      onSignedIn(await auth.google(credential));
    } catch (signInError) {
      setGoogleError(signInError instanceof Error ? signInError.message : "Google sign-in failed.");
    } finally {
      setGoogleLoading(false);
    }
  };
  const startGoogleSignIn = async () => {
    const clientId = import.meta.env.VITE_GOOGLE_CLIENT_ID;
    if (!clientId) {
      setGoogleError("Google sign-in is not configured for this site yet.");
      return;
    }
    setGoogleError("");
    setGoogleLoading(true);
    try {
      await loadGoogleIdentityScript();
      if (!window.google) throw new Error("Google sign-in did not initialize. Please try again.");
      window.google.accounts.id.initialize({
        client_id: clientId,
        callback: (response) => { void authenticateGoogleCredential(response.credential); },
      });
      window.google.accounts.id.prompt();
      setGoogleLoading(false);
    } catch (signInError) {
      setGoogleError(signInError instanceof Error ? signInError.message : "Google sign-in could not be started.");
      setGoogleLoading(false);
    }
  };
  return <div className="auth-page">
    {showIntro && <div className="intro-overlay" role="status" aria-label="Tradexa. Move trade forward with clarity.">
      <div className="intro-content">
        <div className="intro-wordmark"><span className="intro-mark"><i/><i/><i/></span><span>Trade<strong>xa</strong></span></div>
        <div className="intro-rule"/>
        <p>Move trade forward.<br/><em>With clarity.</em></p>
      </div>
    </div>}
    <header className="auth-nav">
      <button className="logo auth-logo"><span className="logo-mark"><span/><span/><span/></span><span>Trade<strong>xa</strong></span></button>
      <div><a href="#platform">Platform</a><a href="#solutions">Solutions</a><a href="#security">Security</a><a href="#contact">Contact</a></div>
      <button className="auth-nav-action" onClick={() => switchMode(mode === "login" ? "register" : "login")}>{mode === "login" ? "Create account" : "Sign in"}</button>
    </header>
    <main className="auth-content">
      <section className="auth-story">
        <div className="auth-kicker"><span/><strong>AI-POWERED INTERNATIONAL TRADE</strong></div>
        <h1>Move trade forward.<br/><em>With clarity.</em></h1>
        <p>One intelligent platform for importers, exporters, and C&F agents to manage documents, customs clearance, partners, and shipments.</p>
        <div className="auth-proof">
          <div><Icon name="sparkle"/><span><strong>AI document checks</strong><small>Completed within minutes</small></span></div>
          <div><Icon name="ship"/><span><strong>Connected shipment tracking</strong><small>From origin to Chattogram</small></span></div>
          <div><Icon name="shield"/><span><strong>Built for Bangladesh trade</strong><small>Clear, structured workflows</small></span></div>
        </div>
        <div className="port-caption"><Icon name="map" size={15}/><span>Chattogram Port, Bangladesh</span></div>
      </section>
      <section className="auth-card">
        {!forgotPassword && !invitation && <div className="auth-tabs"><button className={mode === "login" ? "active" : ""} onClick={() => switchMode("login")}>Log in</button><button className={mode === "register" ? "active" : ""} onClick={() => switchMode("register")}>Register</button></div>}
        {forgotPassword ? <ForgotPasswordFlow initialToken={resetToken} onBack={() => { clearUrlTokens(); setForgotPassword(false); }}/> : invitation ? <>
          <div className="auth-heading"><span>INVITATION</span><h2>Join your Tradexa workspace</h2><p>Set your name and password to accept the invitation.</p></div>
          <form onSubmit={submit}>
            <div className="form-row"><label>First name<input placeholder="First name" autoComplete="given-name" value={firstName} onChange={(event) => setFirstName(event.target.value)} required/></label><label>Last name<input placeholder="Last name" autoComplete="family-name" value={lastName} onChange={(event) => setLastName(event.target.value)} required/></label></div>
            <PasswordField label="Password" placeholder="Minimum 8 characters" autoComplete="new-password" value={registerPassword} onChange={setRegisterPassword} minLength={8}/>
            {formError && <p className="auth-error" role="alert">{formError}</p>}
            <button className="primary auth-submit" type="submit" disabled={submitting}>{submitting ? "Joining..." : "Accept invitation"} <span>→</span></button>
          </form>
          <p className="auth-switch">Not you? <button onClick={() => { clearUrlTokens(); setInvitation(null); }}>Log in instead</button></p>
        </> : mode === "login" ? <>
          <div className="auth-heading"><span>WELCOME BACK</span><h2>Log in to Tradexa</h2><p>Continue managing your global trade operations.</p></div>
          <form onSubmit={submit}>
            <label>Business email<input type="email" placeholder="name@company.com" autoComplete="email" value={loginEmail} onChange={(event) => setLoginEmail(event.target.value)} required/></label>
            <PasswordField label="Password" placeholder="Enter your password" autoComplete="current-password" value={loginPassword} onChange={setLoginPassword}/>
            <div className="auth-options"><label><input type="checkbox" checked={rememberMe} onChange={(event) => setRememberMe(event.target.checked)}/>Keep me signed in</label><button type="button" onClick={() => setForgotPassword(true)}>Forgot password?</button></div>
            {formError && <p className="auth-error" role="alert">{formError}</p>}
            <button className="primary auth-submit" type="submit" disabled={submitting}>{submitting ? "Logging in..." : "Log in to workspace"} <span>→</span></button>
          </form>
          <p className="auth-switch">New to Tradexa? <button onClick={() => switchMode("register")}>Create an account</button></p>
        </> : <>
          <div className="auth-heading"><span>GET STARTED</span><h2>Create your Tradexa account</h2><p>Set up your business workspace in a few steps.</p></div>
          <form onSubmit={submit}>
            <div className="form-row"><label>First name<input placeholder="First name" autoComplete="given-name" value={firstName} onChange={(event) => setFirstName(event.target.value)} required/></label><label>Last name<input placeholder="Last name" autoComplete="family-name" value={lastName} onChange={(event) => setLastName(event.target.value)} required/></label></div>
            <label>Business email<input type="email" placeholder="name@company.com" autoComplete="email" value={registerEmail} onChange={(event) => setRegisterEmail(event.target.value)} required/></label>
            {/* Self-registration creates importer workspaces only. Other account types are added by invitation. */}
            <label>Primary account type<select value="Importer" onChange={() => undefined}><option>Importer</option><option disabled>Exporter</option><option disabled>C&F Agent</option><option disabled>Administrator</option></select></label>
            <PasswordField label="Password" placeholder="Minimum 8 characters" autoComplete="new-password" value={registerPassword} onChange={setRegisterPassword} minLength={8}/>
            <label className="terms"><input type="checkbox" checked={acceptedTerms} onChange={(event) => setAcceptedTerms(event.target.checked)} required/><span>I agree to the Terms of Service and Privacy Policy.</span></label>
            {formError && <p className="auth-error" role="alert">{formError}</p>}
            <button className="primary auth-submit" type="submit" disabled={submitting}>{submitting ? "Creating account..." : "Create account"} <span>→</span></button>
          </form>
          <p className="auth-switch">Already have an account? <button onClick={() => switchMode("login")}>Log in</button></p>
        </>}
        {!forgotPassword && !invitation && <>
          <div className="auth-divider"><span>OR CONTINUE WITH</span></div>
          <button className="business-login" type="button" onClick={() => { void startGoogleSignIn(); }} disabled={googleLoading}><span>G</span>{googleLoading ? "Connecting to Google..." : "Continue with Google"}</button>
          {googleError && <p className="auth-error google-auth-error" role="alert">{googleError}</p>}
        </>}
        <div className="auth-secure"><Icon name="shield" size={14}/>Secure access · Your data is encrypted</div>
      </section>
    </main>
  </div>;
}
