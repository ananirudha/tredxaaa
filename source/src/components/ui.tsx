import type React from "react";
import { useState } from "react";

export function Badge({ tone = "blue", children }: { tone?: string; children: React.ReactNode }) {
  return <span className={`badge ${tone}`}><span className="badge-dot"/>{children}</span>;
}

export function PageTitle({ eyebrow, title, sub, action }: { eyebrow?: string; title: string; sub: string; action?: React.ReactNode }) {
  return <div className="page-title"><div>{eyebrow && <div className="eyebrow">{eyebrow}</div>}<h1>{title}</h1><p>{sub}</p></div>{action}</div>;
}

export function PasswordField({ label, value, onChange, placeholder, autoComplete, minLength }: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  autoComplete?: string;
  minLength?: number;
}) {
  const [visible, setVisible] = useState(false);
  return <label>{label}<div className="password-input">
    <input type={visible ? "text" : "password"} value={value} onChange={(event) => onChange(event.target.value)} placeholder={placeholder} autoComplete={autoComplete} minLength={minLength} required/>
    <button type="button" onClick={() => setVisible(!visible)} aria-label={visible ? "Hide password" : "Show password"} aria-pressed={visible}>{visible ? "Hide" : "Show"}</button>
  </div></label>;
}
