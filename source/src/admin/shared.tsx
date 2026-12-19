import { useCallback, useEffect, useState } from "react";
import { ApiError } from "../api";
import { Pill } from "../clearanceUi";

/** Load data for an admin page; `forbidden` is true when the API answered 403. */
export function useAdminLoad<T>(load: () => Promise<T>, deps: unknown[]) {
  const [data, setData] = useState<T>();
  const [error, setError] = useState("");
  const [forbidden, setForbidden] = useState(false);
  const [loading, setLoading] = useState(true);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const run = useCallback(load, deps);
  const reload = useCallback(async () => {
    setLoading(true);
    try {
      setData(await run());
      setError("");
      setForbidden(false);
    } catch (loadError) {
      if (loadError instanceof ApiError && loadError.status === 403) setForbidden(true);
      setError(loadError instanceof Error ? loadError.message : "Something went wrong.");
    } finally {
      setLoading(false);
    }
  }, [run]);
  useEffect(() => { void reload(); }, [reload]);
  return { data, setData, error, forbidden, loading, reload };
}

export function AdminOnly() {
  return <section className="panel admin-forbidden" role="alert"><h2>Administrator access only</h2><p>This page is available to Tradexa administrators. Sign in with an administrator account to review applications, users and trades.</p></section>;
}

export function AdminHead({ eyebrow, title, sub, action }: { eyebrow: string; title: string; sub: string; action?: React.ReactNode }) {
  return <div className="page-title"><div><div className="eyebrow">{eyebrow}</div><h1>{title}</h1><p>{sub}</p></div>{action}</div>;
}

export function Pager({ page, size, total, onPage }: { page: number; size: number; total: number; onPage: (page: number) => void }) {
  const pages = Math.max(1, Math.ceil(total / size));
  return <div className="admin-pager"><span>{total.toLocaleString()} result{total === 1 ? "" : "s"}</span>
    <button className="secondary" disabled={page <= 1} onClick={() => onPage(page - 1)}>Previous</button>
    <span>Page {page} of {pages}</span>
    <button className="secondary" disabled={page >= pages} onClick={() => onPage(page + 1)}>Next</button>
  </div>;
}

export function Tabs<T extends string>({ value, options, onChange, counts }: { value: T; options: { value: T; label: string }[]; onChange: (value: T) => void; counts?: Record<string, number> }) {
  return <div className="admin-tabs" role="tablist">{options.map((option) => <button key={option.value} role="tab" aria-selected={value === option.value} className={value === option.value ? "active" : ""} onClick={() => onChange(option.value)}>{option.label}{counts && counts[option.value] !== undefined && <em>{counts[option.value]}</em>}</button>)}</div>;
}

export function Stat({ label, value, note, tone }: { label: string; value: React.ReactNode; note?: React.ReactNode; tone?: string }) {
  return <article className={`admin-stat ${tone ?? ""}`}><span>{label}</span><strong>{value}</strong>{note && <small>{note}</small>}</article>;
}

export function Drawer({ title, kicker, onClose, children }: { title: string; kicker?: string; onClose: () => void; children: React.ReactNode }) {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return <div className="modal-backdrop admin-drawer-backdrop" onClick={onClose}>
    <aside className="admin-drawer" role="dialog" aria-modal="true" aria-label={title} onClick={(event) => event.stopPropagation()}>
      <div className="modal-top"><div>{kicker && <span className="kicker">{kicker}</span>}<h2>{title}</h2></div><button aria-label="Close" onClick={onClose}>×</button></div>
      {children}
    </aside>
  </div>;
}

/** Ask for a reason (min 3 chars) before a consequential action. */
export function ReasonDialog({ title, label, confirm, danger, onCancel, onSubmit }: {
  title: string; label: string; confirm: string; danger?: boolean; onCancel: () => void; onSubmit: (reason: string) => Promise<void>;
}) {
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError("");
    try { await onSubmit(reason.trim()); } catch (submitError) { setError(submitError instanceof Error ? submitError.message : "The action failed."); setBusy(false); }
  };
  return <div className="modal-backdrop" onClick={onCancel}><form className="modal" role="dialog" aria-modal="true" aria-label={title} onClick={(event) => event.stopPropagation()} onSubmit={submit}>
    <div className="modal-top"><div><h2>{title}</h2></div><button type="button" aria-label="Close" onClick={onCancel}>×</button></div>
    <label>{label}<textarea rows={4} value={reason} onChange={(event) => setReason(event.target.value)} minLength={3} maxLength={1000} required autoFocus/></label>
    {error && <p className="auth-error" role="alert">{error}</p>}
    <div className="modal-actions"><button type="button" className="secondary" onClick={onCancel}>Cancel</button><button className={danger ? "primary danger" : "primary"} disabled={busy || reason.trim().length < 3}>{busy ? "Working…" : confirm}</button></div>
  </form></div>;
}

export function StatusPill({ status }: { status: string | null | undefined }) {
  if (!status) return <Pill tone="slate">—</Pill>;
  const tone = ({
    APPROVED: "green", VERIFIED: "green", ACTIVE: "green", COMPLETED: "green", CONFIRMED: "green", PAID: "green", RESOLVED: "green", SUCCEEDED: "green", SUCCESS: "green", ACCEPTED: "green",
    SUBMITTED: "blue", IN_CLEARANCE: "blue", IN_REVIEW: "blue", OPEN: "blue", RUNNING: "blue", QUEUED: "blue", PENDING_VERIFICATION: "amber",
    CHANGES_REQUESTED: "amber", AWAITING_ACCEPTANCE: "amber", PENDING_CONFIRMATION: "amber", TEST_PAID: "purple", SUSPENDED: "amber",
    REJECTED: "red", FAILED: "red", TIMED_OUT: "red", DECLINED: "red", DEACTIVATED: "slate", CANCELLED: "slate", DISMISSED: "slate", UNPAID: "slate", FAILURE: "red", DRAFT: "slate",
  } as Record<string, string>)[status] ?? "slate";
  return <Pill tone={tone}>{humanize(status)}</Pill>;
}

export function humanize(code: string): string {
  return code.replace(/_/g, " ").toLowerCase().replace(/^\w/, (letter) => letter.toUpperCase());
}

export function formatDateTime(value: string | null | undefined): string {
  return value ? new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "—";
}

export function formatDay(value: string | null | undefined): string {
  return value ? new Date(value.length === 10 ? `${value}T00:00:00` : value).toLocaleDateString(undefined, { dateStyle: "medium" }) : "—";
}

export function taka(amount: number | null | undefined): string {
  return amount === null || amount === undefined ? "—" : `৳${amount.toLocaleString(undefined, { maximumFractionDigits: 2 })}`;
}

export function errorOf(error: unknown): string {
  return error instanceof Error && error.message ? error.message : "Something went wrong.";
}

export function DateRange({ from, to, onChange }: { from: string; to: string; onChange: (from: string, to: string) => void }) {
  return <div className="admin-range">
    <label>From<input type="date" value={from} onChange={(event) => onChange(event.target.value, to)}/></label>
    <label>To<input type="date" value={to} onChange={(event) => onChange(from, event.target.value)}/></label>
  </div>;
}

export function KeyValues({ data }: { data: Record<string, unknown> }) {
  return <dl className="admin-kv">{Object.entries(data).map(([key, value]) => <div key={key}><dt>{humanize(key)}</dt><dd>{renderValue(value)}</dd></div>)}</dl>;
}

export function renderValue(value: unknown): React.ReactNode {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "number") return value.toLocaleString();
  if (typeof value === "string") return /^\d{4}-\d{2}-\d{2}T/.test(value) ? formatDateTime(value) : value;
  if (Array.isArray(value)) return value.length === 0 ? "—" : value.map((item) => typeof item === "object" ? JSON.stringify(item) : String(item)).join(", ");
  return JSON.stringify(value);
}
