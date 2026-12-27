import { useEffect, useRef, useState } from "react";
import type { DocumentOut } from "../api/types";

/** Conversation-scoped document allow-list. Empty selection means LLM-only and grants no document access. */
export default function ScopePicker({ docs, selected, onChange, disabled }: { docs: DocumentOut[]; selected: string[]; onChange(ids: string[]): void; disabled?: boolean }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const close = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, []);

  const label = selected.length === 0 ? "LLM only" : selected.length === 1
    ? (docs.find((d) => d.id === selected[0])?.title ?? "1 document") : `${selected.length} documents`;
  const toggle = (id: string) => onChange(selected.includes(id) ? selected.filter((x) => x !== id) : [...selected, id]);

  return (
    <div className="relative" ref={ref}>
      <button type="button" disabled={disabled} onClick={() => setOpen((o) => !o)} aria-haspopup="listbox" aria-expanded={open}
        className="flex max-w-56 items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-50 disabled:opacity-50">
        <span aria-hidden>🔎</span><span className="truncate">Search in: {label}</span><span aria-hidden>▾</span>
      </button>
      {open && (
        <div className="absolute bottom-full left-0 z-10 mb-1 max-h-64 w-72 overflow-y-auto rounded-lg border border-slate-200 bg-white p-1.5 shadow-lg">
          <button type="button" onClick={() => onChange([])} className="w-full rounded px-2 py-1.5 text-left text-xs font-medium text-indigo-600 hover:bg-slate-50">
            No documents (LLM only) — clear selection
          </button>
          {docs.length === 0 && <p className="px-2 py-2 text-xs text-slate-500">No ready documents yet.</p>}
          {docs.map((d) => (
            <label key={d.id} className="flex cursor-pointer items-center gap-2 rounded px-2 py-1.5 text-xs hover:bg-slate-50">
              <input type="checkbox" checked={selected.includes(d.id)} onChange={() => toggle(d.id)} />
              <span className="truncate">{d.title}</span>
            </label>
          ))}
        </div>
      )}
    </div>
  );
}
