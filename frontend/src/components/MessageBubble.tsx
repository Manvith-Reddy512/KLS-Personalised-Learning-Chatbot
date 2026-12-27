import { useEffect, useMemo, useState } from "react";
import Markdown from "react-markdown";
import type { ChatMessage } from "../api/types";
import { citeIdFromHref, linkCitations } from "../lib/citations";
import SourceCard from "./SourceCard";

export interface UiMessage extends ChatMessage { streaming?: boolean; error?: string; stopped?: boolean }

export default function MessageBubble({ message: m }: { message: UiMessage }) {
  const [openId, setOpenId] = useState<number | null>(null);
  const sources = m.sources ?? [];
  const content = typeof m.content === "string" ? m.content : "";
  const ids = useMemo(() => sources.map((s) => s.id), [sources]);
  const text = useMemo(() => linkCitations(content, ids), [content, ids]);

  // Clicking a citation chip opens its source card and scrolls it into view.
  useEffect(() => {
    if (openId != null) document.getElementById(`src-${m.id}-${openId}`)?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [openId, m.id]);

  if (m.role === "user") {
    return (
      <div className="flex justify-end">
        <div className="max-w-[85%] whitespace-pre-wrap rounded-2xl rounded-br-sm bg-indigo-600 px-4 py-2.5 text-sm text-white">{m.content}</div>
      </div>
    );
  }

  const cited = sources.filter((s) => s.cited);
  const others = sources.filter((s) => !s.cited);
  const toggle = (id: number) => setOpenId((cur) => (cur === id ? null : id));
  const card = (s: (typeof m.sources)[number]) => (
    <SourceCard key={s.id} source={s} messageId={m.id} open={openId === s.id} onToggle={() => toggle(s.id)} />
  );

  return (
    <div className="flex">
      <div className="max-w-[92%] min-w-0 space-y-3 rounded-2xl rounded-bl-sm border border-slate-200 bg-white px-4 py-3 text-sm shadow-sm">
        {m.content === "" && m.streaming ? (
          <p className="cursor text-slate-400">Preparing your answer…</p>
        ) : m.content === "" ? null : (
          <div className={`md ${m.streaming ? "cursor" : ""}`}>
            <Markdown components={{
              a: ({ href, children }) => {
                const id = citeIdFromHref(href);
                if (id == null) return <a href={href} target="_blank" rel="noreferrer noopener">{children}</a>;
                return (
                  <button type="button" onClick={() => toggle(id)} title={`Show source ${id}`}
                    className="mx-0.5 inline-flex h-4 min-w-4 -translate-y-0.5 items-center justify-center rounded bg-indigo-100 px-1 align-middle text-[11px] font-semibold text-indigo-700 no-underline hover:bg-indigo-200">
                    {id}
                  </button>
                );
              },
            }}>{text}</Markdown>
          </div>
        )}

        {m.stopped && <p className="text-xs text-amber-700">Stopped. This partial answer was not saved to your history.</p>}
        {m.error && <p role="alert" className="rounded-md bg-red-50 px-2.5 py-1.5 text-xs text-red-700">{m.error}</p>}

        {!m.streaming && !m.error && !m.grounded && m.response_mode !== "direct" && (
          <p className="text-xs text-slate-500">No passage in your documents matched this question, so nothing was generated from them.</p>
        )}

        {m.streaming && sources.length > 0 && (
          <p className="text-xs text-slate-400">Using {sources.length} passage{sources.length > 1 ? "s" : ""} from your documents…</p>
        )}

        {!m.streaming && cited.length > 0 && (
          <div className="space-y-1.5">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-400">Sources</h3>
            {cited.map(card)}
          </div>
        )}
        {!m.streaming && others.length > 0 && (
          <details className="group" open={cited.length === 0}>
            <summary className="cursor-pointer text-xs font-medium text-slate-500 hover:text-slate-700">
              {cited.length === 0 ? "Retrieved passages (the answer did not cite them explicitly)" : `Also retrieved (${others.length})`}
            </summary>
            <div className="mt-1.5 space-y-1.5">{others.map(card)}</div>
          </details>
        )}
      </div>
    </div>
  );
}
