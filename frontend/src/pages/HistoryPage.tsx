import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { deleteConversation, listConversations } from "../api/chat";
import { errorMessage } from "../api/client";
import type { ConversationList } from "../api/types";
import { Alert, Button, Card, PageContainer, Spinner, formatDate } from "../components/ui";

const PAGE = 15;

export default function HistoryPage() {
  const [data, setData] = useState<ConversationList | null>(null);
  const [offset, setOffset] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const res = await listConversations({ limit: PAGE, offset });
      if (res.items.length === 0 && res.total > 0 && offset > 0) return setOffset(Math.max(0, offset - PAGE));
      setData(res); setError(null);
    } catch (e) { setError(errorMessage(e)); }
  }, [offset]);
  useEffect(() => { void load(); }, [load]);

  const remove = async (id: string, title: string) => {
    if (!window.confirm(`Delete the conversation "${title}"?`)) return;
    setBusyId(id);
    try { await deleteConversation(id); await load(); } catch (e) { setError(errorMessage(e)); } finally { setBusyId(null); }
  };

  return (
    <PageContainer title="Chat history" subtitle="Your previous conversations, most recent first."
      actions={<Link to="/chat" className="rounded-lg bg-indigo-600 px-3.5 py-2 text-sm font-medium text-white hover:bg-indigo-700">New chat</Link>}>
      {error && <Alert>{error}</Alert>}
      <Card>
        {!data ? <div className="flex justify-center py-8"><Spinner /></div>
          : data.items.length === 0 ? <p className="py-6 text-center text-sm text-slate-500">No conversations yet. Ask your first question in Chat.</p>
          : (
            <ul className="divide-y divide-slate-100">
              {data.items.map((c) => (
                <li key={c.id} className="flex items-center gap-3 py-3">
                  <Link to={`/chat/${c.id}`} className="min-w-0 flex-1 hover:text-indigo-700">
                    <p className="truncate font-medium">{c.title}</p>
                    <p className="text-xs text-slate-500">{Math.ceil(c.message_count / 2)} exchange{c.message_count > 2 ? "s" : ""} · {formatDate(c.updated_at)}</p>
                  </Link>
                  <Button variant="danger" className="!px-2.5 !py-1.5 text-xs" loading={busyId === c.id} onClick={() => void remove(c.id, c.title)}>Delete</Button>
                </li>
              ))}
            </ul>
          )}
        {data && data.total > PAGE && (
          <div className="mt-3 flex items-center justify-between border-t border-slate-100 pt-3 text-sm text-slate-500">
            <Button variant="secondary" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>Previous</Button>
            <span>{offset + 1}–{Math.min(offset + PAGE, data.total)} of {data.total}</span>
            <Button variant="secondary" disabled={offset + PAGE >= data.total} onClick={() => setOffset(offset + PAGE)}>Next</Button>
          </div>
        )}
      </Card>
    </PageContainer>
  );
}
