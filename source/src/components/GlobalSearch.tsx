import { useEffect, useRef, useState } from "react";
import { Icon } from "./Icon";
import { notificationsApi, SEARCH_TYPE_LABEL, type SearchResult } from "../lib/notifications";

/** The header search box: finds the company's shipments, orders, requests, documents and clearances. */
export function GlobalSearch({ onOpen }: { onOpen: (result: SearchResult) => void }) {
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<SearchResult[] | null>(null);
  const [active, setActive] = useState(0);
  const [open, setOpen] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const boxRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); inputRef.current?.focus(); }
    };
    const click = (e: MouseEvent) => { if (!boxRef.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("keydown", key);
    document.addEventListener("mousedown", click);
    return () => { document.removeEventListener("keydown", key); document.removeEventListener("mousedown", click); };
  }, []);

  useEffect(() => {
    const term = query.trim();
    if (term.length < 2) { setResults(null); return; }
    let stale = false;
    const timer = window.setTimeout(() => {
      notificationsApi.search(term).then((r) => { if (!stale) { setResults(r.results); setActive(0); } }).catch(() => { if (!stale) setResults([]); });
    }, 200);
    return () => { stale = true; window.clearTimeout(timer); };
  }, [query]);

  const choose = (r: SearchResult) => { setOpen(false); setQuery(""); setResults(null); inputRef.current?.blur(); onOpen(r); };

  return <div className="searchbox search-wrap" ref={boxRef}>
    <Icon name="search" size={17}/>
    <input ref={inputRef} value={query} placeholder="Search shipments, orders, documents..." aria-label="Search" role="combobox" aria-expanded={open && results !== null} aria-controls="search-results"
      onChange={(e) => { setQuery(e.target.value); setOpen(true); }} onFocus={() => setOpen(true)}
      onKeyDown={(e) => {
        if (e.key === "Escape") { setOpen(false); inputRef.current?.blur(); }
        if (!results?.length) return;
        if (e.key === "ArrowDown") { e.preventDefault(); setActive((a) => (a + 1) % results.length); }
        if (e.key === "ArrowUp") { e.preventDefault(); setActive((a) => (a - 1 + results.length) % results.length); }
        if (e.key === "Enter") { e.preventDefault(); choose(results[active]); }
      }}/>
    <kbd>⌘ K</kbd>
    {open && results !== null && <div className="search-results" id="search-results" role="listbox">
      {results.length === 0 ? <p className="search-empty">No matches for “{query.trim()}”.</p>
        : results.map((r, i) => <button key={`${r.type}-${r.id}`} role="option" aria-selected={i === active} className={i === active ? "active" : ""} onMouseEnter={() => setActive(i)} onMouseDown={(e) => e.preventDefault()} onClick={() => choose(r)}>
          <span className="search-type">{SEARCH_TYPE_LABEL[r.type]}</span>
          <div><strong>{r.reference} · {r.title}</strong>{r.subtitle && <p>{r.subtitle}</p>}</div>
        </button>)}
    </div>}
  </div>;
}
