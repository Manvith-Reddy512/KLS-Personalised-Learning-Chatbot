import { useState } from "react";
import { downloadDocument } from "../api/documents";
import { errorMessage } from "../api/client";
import type { Source } from "../api/types";

interface Props { source: Source; messageId: string; open: boolean; onToggle(): void }

/** One retrieved passage: citation number, file, page, relevance; expands to the exact text given to the model. */
export default function SourceCard({ source: s, messageId, open, onToggle }: Props) {
  const [err, setErr] = useState<string | null>(null);
  const download = async () => {
    setErr(null);
    try { await downloadDocument(s.document_id, s.filename); } catch (e) { setErr(errorMessage(e)); }
  };
  return (
    <div id={`src-${messageId}-${s.id}`} className={`rounded-lg border text-sm ${open ? "border-indigo-300 bg-indigo-50/40" : "border-slate-200 bg-white"}`}>
      <button type="button" onClick={onToggle} aria-expanded={open}
        className="flex w-full items-center gap-2 px-3 py-2 text-left">
        <span className="flex h-5 min-w-5 items-center justify-center rounded bg-indigo-600 px-1 text-xs font-semibold text-white">{s.id}</span>
        <span className="truncate font-medium text-slate-800">{s.filename}</span>
        {s.page != null && <span className="shrink-0 text-xs text-slate-500">page {s.page}</span>}
        <span className="ml-auto shrink-0 text-xs text-slate-400" title="Similarity between the question and this passage">
          {Math.round(s.score * 100)}% match
        </span>
        <span aria-hidden className="text-slate-400">{open ? "▾" : "▸"}</span>
      </button>
      {open ? (
        <div className="space-y-2 border-t border-slate-100 px-3 py-2">
          <p className="whitespace-pre-wrap text-slate-700">{s.text}</p>
          <div className="flex items-center gap-3">
            <button type="button" onClick={download} className="text-xs font-medium text-indigo-600 hover:underline">Download original</button>
            {err && <span className="text-xs text-red-600">{err}</span>}
          </div>
        </div>
      ) : (
        <p className="line-clamp-2 px-3 pb-2 text-xs text-slate-500">{s.snippet}</p>
      )}
    </div>
  );
}
