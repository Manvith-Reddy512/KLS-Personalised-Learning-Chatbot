import type { DocStatus } from "../api/types";

const STYLES: Record<DocStatus, { label: string; cls: string }> = {
  uploaded: { label: "Uploaded", cls: "bg-slate-100 text-slate-700" },
  queued: { label: "Queued", cls: "bg-amber-100 text-amber-800" },
  processing: { label: "Processing", cls: "bg-sky-100 text-sky-800" },
  ready: { label: "Ready", cls: "bg-emerald-100 text-emerald-800" },
  failed: { label: "Failed", cls: "bg-red-100 text-red-700" },
};

export default function StatusBadge({ status }: { status: DocStatus }) {
  const s = STYLES[status] ?? STYLES.uploaded;
  const busy = status === "queued" || status === "processing";
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-medium ${s.cls}`}>
      {busy && <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-current" />}
      {s.label}
    </span>
  );
}
