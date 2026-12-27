import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { deleteConversation, getConversation, listConversations, streamChat, updateConversationScope } from "../api/chat";
import { errorMessage } from "../api/client";
import { listDocuments } from "../api/documents";
import type { Conversation, DocumentOut } from "../api/types";
import MessageBubble, { type UiMessage } from "../components/MessageBubble";
import ScopePicker from "../components/ScopePicker";
import { Alert, Button, Spinner } from "../components/ui";

const isAbort = (e: unknown) => (e as Error)?.name === "AbortError";

export default function ChatPage() {
  const { conversationId } = useParams();
  const navigate = useNavigate();
  const [params] = useSearchParams();

  const [messages, setMessages] = useState<UiMessage[]>([]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [savingScope, setSavingScope] = useState(false);
  const [loadingConv, setLoadingConv] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [scope, setScope] = useState<string[]>(() => (params.get("doc") ? [params.get("doc")!] : []));
  const [readyDocs, setReadyDocs] = useState<DocumentOut[] | null>(null);
  const [convs, setConvs] = useState<Conversation[]>([]);

  const abortRef = useRef<AbortController | null>(null);
  /** id of a conversation this page just created while streaming: the URL changes to it, but its messages are
   *  already on screen, so the "load conversation" effect must not refetch and overwrite the live answer. */
  const justCreated = useRef<string | null>(null);
  const endRef = useRef<HTMLDivElement>(null);

  const loadConvs = useCallback(() => {
    listConversations({ limit: 50 }).then((r) => setConvs(r.items)).catch(() => { /* sidebar is best-effort */ });
  }, []);

  useEffect(() => { loadConvs(); }, [loadConvs]);
  useEffect(() => {
    listDocuments({ status: "ready", limit: 100 }).then((r) => setReadyDocs(r.items)).catch(() => setReadyDocs([]));
  }, []);

  // Load a conversation when the URL points at one; clear the screen for "new chat".
  useEffect(() => {
    if (conversationId && justCreated.current === conversationId) { justCreated.current = null; return; }
    abortRef.current?.abort(); // navigating away from a conversation cancels its in-flight answer
    setError(null);
    if (!conversationId) { setMessages([]); setScope(params.get("doc") ? [params.get("doc")!] : []); return; }
    const ctrl = new AbortController();
    setLoadingConv(true);
    getConversation(conversationId, ctrl.signal)
      .then((d) => { setMessages(d.messages); setScope(d.conversation.selected_document_ids ?? []); })
      .catch((e) => { if (!isAbort(e)) { setMessages([]); setError(errorMessage(e)); } })
      .finally(() => { if (!ctrl.signal.aborted) setLoadingConv(false); });
    return () => ctrl.abort();
  }, [conversationId, params]);

  useEffect(() => { endRef.current?.scrollIntoView({ block: "end", behavior: sending ? "auto" : "smooth" }); }, [messages, sending]);
  useEffect(() => () => abortRef.current?.abort(), []);

  const send = async () => {
    const text = input.trim();
    if (!text || sending || savingScope) return;
    setError(null);
    setInput("");
    const stamp = Date.now();
    const aId = `pending-${stamp}`;
    const now = new Date().toISOString();
    setMessages((m) => [...m,
      { id: `user-${stamp}`, role: "user", content: text, sources: [], grounded: false, response_mode: "direct", created_at: now },
      { id: aId, role: "assistant", content: "", sources: [], grounded: true, response_mode: "rag", created_at: now, streaming: true },
    ]);
    setSending(true);
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    const patch = (fn: (m: UiMessage) => UiMessage) => setMessages((ms) => ms.map((m) => (m.id === aId ? fn(m) : m)));

    // The server only saves a conversation when the answer completes. The new conversation id is adopted
    // on `done`, never earlier: if generation fails, a retry must start a fresh conversation.
    let newId: string | null = null;
    try {
      await streamChat(
        { message: text, conversation_id: conversationId, document_ids: scope },
        {
          onMeta: (meta) => {
            patch((m) => ({
              ...m,
              sources: meta.sources,
              grounded: meta.grounded,
              response_mode: meta.responseMode,
            }));
            // The backend supplies the generated conversation ID in meta. A missing route ID means this
            // request started a new conversation; no extra is_new flag is sent by the backend.
            if (!conversationId) newId = meta.conversationId;
          },
          onToken: (t) => patch((m) => ({ ...m, content: m.content + t })),
          onDone: (final) => {
            // Merge into the streamed message rather than replacing it with an incomplete event payload.
            patch((m) => ({
              ...m,
              ...final,
              content: final.content || m.content,
              sources: final.sources.length ? final.sources : m.sources,
              grounded: final.grounded,
              response_mode: final.response_mode,
              streaming: false,
            }));
            if (newId) {
              justCreated.current = newId;
              navigate(`/chat/${newId}`, { replace: true });
            }
            loadConvs();
          },
        },
        ctrl.signal,
      );
    } catch (e) {
      if (isAbort(e)) patch((m) => ({ ...m, streaming: false, stopped: true }));
      else {
        patch((m) => ({ ...m, streaming: false, error: errorMessage(e) }));
        setInput((cur) => cur || text); // nothing was answered: give the question back for a retry
      }
    } finally {
      setSending(false);
      abortRef.current = null;
    }
  };

  const changeScope = async (ids: string[]) => {
    if (!conversationId) { setScope(ids); return; }
    setSavingScope(true);
    setError(null);
    try {
      const updated = await updateConversationScope(conversationId, ids);
      setScope(updated.selected_document_ids ?? []);
      loadConvs();
    } catch (e) { setError(errorMessage(e)); }
    finally { setSavingScope(false); }
  };

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void send(); }
  };

  const removeConv = async (c: Conversation) => {
    if (!window.confirm(`Delete the conversation "${c.title}"?`)) return;
    try {
      await deleteConversation(c.id);
      if (c.id === conversationId) navigate("/chat");
      loadConvs();
    } catch (e) { setError(errorMessage(e)); }
  };

  const noDocs = readyDocs !== null && readyDocs.length === 0;

  return (
    <div className="flex h-full">
      <aside className="hidden w-64 shrink-0 flex-col border-r border-slate-200 bg-white md:flex">
        <div className="p-3"><Link to="/chat" className="block rounded-lg bg-indigo-600 px-3 py-2 text-center text-sm font-medium text-white hover:bg-indigo-700">+ New chat</Link></div>
        <ul className="min-h-0 flex-1 space-y-0.5 overflow-y-auto px-2 pb-3">
          {convs.length === 0 && <li className="px-2 py-3 text-xs text-slate-400">No conversations yet</li>}
          {convs.map((c) => (
            <li key={c.id} className={`group flex items-center rounded-lg ${c.id === conversationId ? "bg-indigo-50" : "hover:bg-slate-50"}`}>
              <Link to={`/chat/${c.id}`} className="min-w-0 flex-1 truncate px-2.5 py-2 text-sm text-slate-700" title={c.title}>{c.title}</Link>
              <button type="button" onClick={() => void removeConv(c)} aria-label={`Delete ${c.title}`}
                className="mr-1 hidden rounded px-1.5 text-slate-400 hover:bg-red-50 hover:text-red-600 group-hover:block">✕</button>
            </li>
          ))}
        </ul>
      </aside>

      <section className="flex min-w-0 flex-1 flex-col">
        <div className="min-h-0 flex-1 overflow-y-auto">
          <div className="mx-auto w-full max-w-3xl space-y-4 p-4 sm:p-6">
            {error && <Alert>{error}</Alert>}
            {loadingConv && <div className="flex justify-center py-10"><Spinner /></div>}
            {!loadingConv && messages.length === 0 && !error && (
              <div className="py-16 text-center">
                <p className="text-3xl">💬</p>
                <h1 className="mt-3 text-xl font-semibold">What would you like to learn?</h1>
                <p className="mx-auto mt-1 max-w-md text-sm text-slate-500">Choose documents to ground this conversation, or leave the selection empty to chat with the AI tutor directly.</p>
                {noDocs && <div className="mx-auto mt-4 max-w-md"><Alert kind="info">You can ask general questions now, or <Link to="/documents" className="font-medium underline">upload a document</Link> for document-grounded answers.</Alert></div>}
              </div>
            )}
            {messages.map((m) => <MessageBubble key={m.id} message={m} />)}
            <div ref={endRef} />
          </div>
        </div>

        <div className="shrink-0 border-t border-slate-200 bg-white p-3 sm:p-4">
          <div className="mx-auto max-w-3xl space-y-2">
            <ScopePicker docs={readyDocs ?? []} selected={scope} onChange={(ids) => void changeScope(ids)} disabled={sending || savingScope} />
            {savingScope && <p className="text-xs text-slate-500">Saving this conversation's document scope…</p>}
            <div className="flex items-end gap-2">
              <textarea value={input} onChange={(e) => setInput(e.target.value)} onKeyDown={onKeyDown} rows={2} maxLength={2000}
                placeholder="Ask your study question…  (Enter to send, Shift+Enter for a new line)" aria-label="Your question" disabled={savingScope}
                className="max-h-40 min-h-[2.75rem] flex-1 resize-none rounded-xl border border-slate-300 px-3 py-2 text-sm outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-200" />
              {sending
                ? <Button variant="secondary" onClick={() => abortRef.current?.abort()}>Stop</Button>
                : <Button onClick={() => void send()} disabled={!input.trim() || savingScope}>Send</Button>}
            </div>
          </div>
        </div>
      </section>
    </div>
  );
}
