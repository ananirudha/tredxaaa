import { useEffect, useState } from "react";
import { downloadBlob } from "./tradeApi";

export function Pill({ tone = "blue", children }: { tone?: string; children: React.ReactNode }) {
  return <span className={`badge ${tone}`}><span className="badge-dot"/>{children}</span>;
}

const paths: Record<string, React.ReactNode> = {
  file: <><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8Z"/><path d="M14 2v6h6M8 13h8M8 17h5"/></>,
  sparkle: <><path d="m12 3 1.4 4.1L17.5 8.5l-4.1 1.4L12 14l-1.4-4.1-4.1-1.4 4.1-1.4L12 3Z"/><path d="m19 15 .7 2.3L22 18l-2.3.7L19 21l-.7-2.3L16 18l2.3-.7L19 15Z"/></>,
  check: <path d="m5 12 4 4L19 6"/>,
  alert: <><path d="M12 9v4M12 17h.01"/><path d="M10.3 3.4 2.5 17a2 2 0 0 0 1.7 3h15.6a2 2 0 0 0 1.7-3L13.7 3.4a2 2 0 0 0-3.4 0Z"/></>,
  shield: <><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10Z"/><path d="m9 12 2 2 4-4"/></>,
  upload: <><path d="M12 16V4M7 9l5-5 5 5"/><path d="M20 15v5H4v-5"/></>,
  users: <><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75"/></>,
  edit: <><path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/></>,
};

export function Glyph({ name, size = 16 }: { name: keyof typeof paths | string; size?: number }) {
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{paths[name]}</svg>;
}

/** Badge colour for a verification result code (VERIFIED, ISSUES_FOUND, ...). */
export function verificationTone(status: string | null | undefined): string {
  return status === "VERIFIED" ? "green" : status === "ISSUES_FOUND" || status === "FAILED" ? "red" : status === "PROCESSING" ? "blue" : "amber";
}

/** One-time notice for trade data saved by the old in-browser version of these pages. */
export function LegacyDataNotice({ onDismiss }: { onDismiss: () => void }) {
  return <div className="cf-pending" role="status"><Glyph name="alert"/><div>
    <strong>Your trade data is now saved on Tradexa</strong>
    <p>Documents and assignments you saved in this browser before this update stay on this device and are not moved to your account. Upload the files you still need again so your C&amp;F agent can see them.</p>
    <button className="secondary" onClick={onDismiss}>Got it</button>
  </div></div>;
}

/** In-page preview of a stored PDF or image, with download. */
export function FilePreview({ file, name, onClose }: { file: Blob; name: string; onClose: () => void }) {
  const [url, setUrl] = useState("");
  useEffect(() => {
    const objectUrl = URL.createObjectURL(file);
    setUrl(objectUrl);
    return () => URL.revokeObjectURL(objectUrl);
  }, [file]);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  const isImage = file.type.startsWith("image/");
  return <div className="modal-backdrop" onClick={onClose}>
    <section className="modal cf-preview-modal" role="dialog" aria-modal="true" aria-label={`Preview of ${name}`} onClick={(event) => event.stopPropagation()}>
      <div className="modal-top"><div><span className="kicker">DOCUMENT PREVIEW</span><h2>{name}</h2></div><button aria-label="Close preview" onClick={onClose}>×</button></div>
      <div className="cf-preview-frame">
        {!url ? <p className="verification-empty" role="status">Loading preview…</p>
          : isImage ? <img src={url} alt={name}/>
          : <iframe src={url} title={name}/>}
      </div>
      <div className="modal-actions"><button className="secondary" onClick={onClose}>Close</button><button className="primary" onClick={() => downloadBlob(file, name)}>Download</button></div>
    </section>
  </div>;
}
