import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { errorMessage } from "../api/client";
import { deleteDocument, downloadDocument, listDocuments, reingestDocument } from "../api/documents";
import type { DocumentList, DocumentOut } from "../api/types";
import StatusBadge from "../components/StatusBadge";
import UploadPanel from "../components/UploadPanel";
import { Alert, Button, Card, PageContainer, Spinner, formatDate } from "../components/ui";
import { formatBytes } from "../lib/validation";

const PAGE = 10;

export default function DocumentsPage() {
  const [data, setData] = useState<DocumentList | null>(null);
  const [offset, setOffset] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const load = useCallback(async (silent = false) => {
    try {
      const res = await listDocuments({ limit: PAGE, offset });
      if (res.items.length === 0 && res.total > 0 && offset > 0) return setOffset(Math.max(0, offset - PAGE)); // page emptied by a delete
      setData(res);
      if (!silent) setError(null);
    } catch (e) { if (!silent) setError(errorMessage(e)); }
  }, [offset]);

  useEffect(() => { void load(); }, [load]);

  // While anything is queued/processing, refresh every 3 s so statuses update without a manual reload.
  const inProgress = data?.items.some((d) => d.status === "queued" || d.status === "processing") ?? false;
  useEffect(() => {
    if (!inProgress) return;
    const t = setInterval(() => void load(true), 3000);
    return () => clearInterval(t);
  }, [inProgress, load]);

  const act = async (doc: DocumentOut, fn: () => Promise<unknown>) => {
    setBusyId(doc.id); setError(null);
    try { await fn(); await load(); } catch (e) { setError(errorMessage(e)); } finally { setBusyId(null); }
  };
  const remove = (d: DocumentOut) => {
    if (window.confirm(`Delete "${d.title}"? Its file and search index are removed permanently.`)) void act(d, () => deleteDocument(d.id));
  };

  return (
    <PageContainer title="Documents" subtitle="Upload study material. Once a document is Ready you can ask questions about it.">
      <Card title="Upload"><UploadPanel onUploaded={() => { setOffset(0); void load(); }} /></Card>
      {error && <Alert>{error}</Alert>}
      <Card title={data ? `Your documents (${data.total})` : "Your documents"}>
        {!data ? <div className="flex justify-center py-8"><Spinner /></div>
          : data.items.length === 0 ? <p className="py-6 text-center text-sm text-slate-500">No documents yet. Upload your first file above.</p>
          : (
            <ul className="divide-y divide-slate-100">
              {data.items.map((d) => (
                <li key={d.id} className="flex flex-wrap items-center gap-x-4 gap-y-2 py-3">
                  <div className="min-w-0 flex-1">
                    <p className="truncate font-medium">{d.title}</p>
                    <p className="truncate text-xs text-slate-500">
                      {d.filename} · {formatBytes(d.size_bytes)} · {formatDate(d.created_at)}
                      {d.status === "ready" && d.chunk_count != null && ` · ${d.chunk_count} chunks${d.page_count ? `, ${d.page_count} pages` : ""}`}
                    </p>
                    {(d.status === "failed" || d.status === "uploaded") && d.status_detail && <p className="mt-0.5 text-xs text-red-600">{d.status_detail}</p>}
                  </div>
                  <StatusBadge status={d.status} />
                  <div className="flex gap-1.5">
                    {d.status === "ready" && <Link to={`/chat?doc=${d.id}`} className="rounded-lg border border-indigo-200 px-2.5 py-1.5 text-xs font-medium text-indigo-700 hover:bg-indigo-50">Ask</Link>}
                    {(d.status === "failed" || d.status === "uploaded") && <Button variant="secondary" className="!px-2.5 !py-1.5 text-xs" disabled={busyId === d.id} onClick={() => void act(d, () => reingestDocument(d.id))}>Retry</Button>}
                    <Button variant="secondary" className="!px-2.5 !py-1.5 text-xs" disabled={busyId === d.id} onClick={() => void act(d, () => downloadDocument(d.id, d.filename))}>Download</Button>
                    <Button variant="danger" className="!px-2.5 !py-1.5 text-xs" loading={busyId === d.id} onClick={() => remove(d)}>Delete</Button>
                  </div>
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
