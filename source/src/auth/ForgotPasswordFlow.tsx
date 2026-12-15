import { useState } from "react";
import { PasswordField } from "../components/ui";
import { auth, errorMessage } from "../lib/api";

export function ForgotPasswordFlow({ onBack, initialToken = "" }: { onBack: () => void; initialToken?: string }) {
  const [step, setStep] = useState<"email" | "code" | "password" | "done">(initialToken ? "password" : "email");
  const [email, setEmail] = useState("");
  const [code, setCode] = useState(initialToken);
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  const requestReset = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const result = await auth.forgotPassword(email.trim());
      setNotice(result.message);
      setStep("code");
    } catch (requestError) {
      setError(errorMessage(requestError));
    } finally {
      setBusy(false);
    }
  };

  const checkCode = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (code.trim().length < 10) {
      setError("Paste the full reset code from the email.");
      return;
    }
    setError("");
    setStep("password");
  };

  const resetPassword = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (password.length < 8) {
      setError("Your password must be at least 8 characters.");
      return;
    }
    if (password !== confirmPassword) {
      setError("The passwords don't match.");
      return;
    }
    setBusy(true);
    setError("");
    try {
      await auth.resetPassword(code.trim(), password);
      setStep("done");
    } catch (resetError) {
      setError(errorMessage(resetError));
    } finally {
      setBusy(false);
    }
  };

  return <div className="auth-heading reset-flow">
    <span>ACCOUNT RECOVERY</span>
    <h2>{step === "done" ? "Password reset complete" : "Reset your password"}</h2>
    {step === "email" && <>
      <p>Enter the email address you used to create your account.</p>
      <form onSubmit={requestReset}>
        <label>Business email<input type="email" autoComplete="email" value={email} onChange={(event) => setEmail(event.target.value)} required/></label>
        {error && <p className="auth-error" role="alert">{error}</p>}
        <button className="primary auth-submit" type="submit" disabled={busy}>{busy ? "Sending..." : "Continue"} <span>→</span></button>
      </form>
    </>}
    {step === "code" && <>
      <p>Enter the reset code from the email sent to {email}.</p>
      {notice && <p className="prototype-notice">{notice} The code expires in 30 minutes.</p>}
      <form onSubmit={checkCode}>
        <label>Reset code<input autoComplete="one-time-code" value={code} onChange={(event) => setCode(event.target.value)} required/></label>
        {error && <p className="auth-error" role="alert">{error}</p>}
        <button className="primary auth-submit" type="submit">Continue <span>→</span></button>
      </form>
    </>}
    {step === "password" && <>
      <p>Choose a new password for your account.</p>
      <form onSubmit={resetPassword}>
        <PasswordField label="New password" autoComplete="new-password" value={password} onChange={setPassword} minLength={8}/>
        <PasswordField label="Confirm new password" autoComplete="new-password" value={confirmPassword} onChange={setConfirmPassword}/>
        {error && <p className="auth-error" role="alert">{error}</p>}
        <button className="primary auth-submit" type="submit" disabled={busy}>{busy ? "Saving..." : "Reset password"} <span>→</span></button>
      </form>
    </>}
    {step === "done" && <>
      <p>Your password has been changed and other devices have been signed out. Log in with your new password.</p>
      <button className="primary auth-submit" onClick={onBack}>Return to log in <span>→</span></button>
    </>}
    {step !== "done" && <button className="auth-back" onClick={onBack}>← Back to log in</button>}
  </div>;
}
