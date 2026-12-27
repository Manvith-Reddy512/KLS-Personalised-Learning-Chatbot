import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { getSystemStatus, listConversations } from "../api/chat";
import { errorMessage } from "../api/client";
import { listDocuments } from "../api/documents";
import type { Conversation, DocumentOut, SystemStatus } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import StatusBadge from "../components/StatusBadge";
import { Alert, Card, PageContainer, Spinner, formatDate } from "../components/ui";

interface Summary { total: number; ready: number; failed: number; recentDocs: DocumentOut[]; conversations: Conversation[]; conversationTotal: number }

export default function DashboardPage() {
  const { user } = useAuth();
  const [s, setS] = useState<Summary | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [system, setSystem] = useState<SystemStatus | null | "unavailable">(null);

  useEffect(() => {
    const ctrl = new AbortController();
    // No aggregate endpoint exists, so counts come from `total` of status-filtered, 1-item list calls.
    Promise.all([
      listDocuments({ limit: 5 }, ctrl.signal),
      listDocuments({ status: "ready", limit: 1 }, ctrl.signal),
      listDocuments({ status: "failed", limit: 1 }, ctrl.signal),
      listConversations({ limit: 5 }, ctrl.signal),
    ]).then(([all, ready, failed, convs]) =>
      setS({ total: all.total, ready: ready.total, failed: failed.total, recentDocs: all.items, conversations: convs.items, conversationTotal: convs.total }))
      .catch((e) => { if ((e as Error).name !== "AbortError") setError(errorMessage(e)); });
    getSystemStatus().then(setSystem).catch(() => setSystem("unavailable"));
    return () => ctrl.abort();
  }, []);

  const inProgress = s ? s.total - s.ready - s.failed : 0;
  const stats = s ? [
    { label: "Documents", value: s.total, tone: "text-slate-900" },
    { label: "Ready to query", value: s.ready, tone: "text-emerald-600" },
    { label: "Processing", value: inProgress, tone: "text-sky-600" },
    { label: "Failed", value: s.failed, tone: s.failed ? "text-red-600" : "text-slate-400" },
    { label: "Conversations", value: s.conversationTotal, tone: "text-indigo-600" },
  ] : [];

  return (
    <PageContainer title={`Hello, ${user?.full_name.split(" ")[0] ?? "there"} 👋`} subtitle="Your documents, your questions, grounded answers with sources.">
      {error && <Alert>{error}</Alert>}
      {!s && !error && <div className="flex justify-center py-10"><Spinner /></div>}
      {s && (
        <>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
            {stats.map((x) => (
              <div key={x.label} className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
                <p className={`text-2xl font-semibold ${x.tone}`}>{x.value}</p>
                <p className="mt-1 text-xs text-slate-500">{x.label}</p>
              </div>
            ))}
          </div>

          {s.total === 0 ? (
            <Card><div className="py-4 text-center">
              <p className="font-medium">Start by uploading a document</p>
              <p className="mt-1 text-sm text-slate-500">PDF, DOCX, PPTX, TXT or PNG/JPEG images (OCR). After processing you can chat with it.</p>
              <Link to="/documents" className="mt-3 inline-block rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700">Upload a document</Link>
            </div></Card>
          ) : (
            <div className="flex flex-wrap gap-2">
              <Link to="/chat" className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700">Ask a question</Link>
              <Link to="/documents" className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50">Upload more</Link>
            </div>
          )}

          <div className="grid gap-5 md:grid-cols-2">
            <Card title="Recent documents" action={<Link to="/documents" className="text-xs font-medium text-indigo-600 hover:underline">View all</Link>}>
              {s.recentDocs.length === 0 ? <p className="text-sm text-slate-500">Nothing here yet.</p> : (
                <ul className="divide-y divide-slate-100">
                  {s.recentDocs.map((d) => (
                    <li key={d.id} className="flex items-center justify-between gap-3 py-2">
                      <span className="truncate text-sm">{d.title}</span><StatusBadge status={d.status} />
                    </li>
                  ))}
                </ul>
              )}
            </Card>
            <Card title="Recent conversations" action={<Link to="/history" className="text-xs font-medium text-indigo-600 hover:underline">View all</Link>}>
              {s.conversations.length === 0 ? <p className="text-sm text-slate-500">No conversations yet.</p> : (
                <ul className="divide-y divide-slate-100">
                  {s.conversations.map((c) => (
                    <li key={c.id} className="py-2">
                      <Link to={`/chat/${c.id}`} className="block hover:text-indigo-700">
                        <p className="truncate text-sm">{c.title}</p>
                        <p className="text-xs text-slate-500">{formatDate(c.updated_at)}</p>
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          </div>
        </>
      )}

      <Card title="System status">
        {system === null ? <Spinner /> : system === "unavailable" ? <p className="text-sm text-slate-500">Status is unavailable (the chat service is not reachable).</p> : (
          <ul className="flex flex-wrap gap-x-5 gap-y-1.5 text-sm">
            {Object.entries(system.services).map(([name, v]) => (
              <li key={name} className="flex items-center gap-1.5">
                <span className={`h-2 w-2 rounded-full ${v.status === "up" ? "bg-emerald-500" : v.status === "degraded" ? "bg-amber-500" : "bg-red-500"}`} />
                <span className="text-slate-600">{name}</span>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </PageContainer>
  );
}
