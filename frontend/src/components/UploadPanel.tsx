import { useRef, useState, type DragEvent } from "react";
import { errorMessage } from "../api/client";
import { uploadDocument } from "../api/documents";
import { ALLOWED_EXTENSIONS, MAX_UPLOAD_MB, MAX_IMAGE_UPLOAD_MB, formatBytes, validateUpload } from "../lib/validation";

interface Item { key: number; name: string; size: number; progress: number; state: "uploading" | "done" | "error"; error?: string }

/** Drag-and-drop / file picker. Files upload one after another; each gets its own progress bar and error. */
export default function UploadPanel({ onUploaded }: { onUploaded(): void }) {
  const [items, setItems] = useState<Item[]>([]);
  const [dragging, setDragging] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const counter = useRef(0);
  const busy = useRef(false);
  const queue = useRef<{ key: number; file: File }[]>([]);

  const patch = (key: number, p: Partial<Item>) => setItems((xs) => xs.map((x) => (x.key === key ? { ...x, ...p } : x)));

  const drain = async () => {
    if (busy.current) return;
    busy.current = true;
    for (let next = queue.current.shift(); next; next = queue.current.shift()) {
      try {
        await uploadDocument(next.file, (f) => patch(next!.key, { progress: f }));
        patch(next.key, { state: "done", progress: 1 });
        onUploaded();
      } catch (e) {
        patch(next.key, { state: "error", error: errorMessage(e) });
      }
    }
    busy.current = false;
  };

  const add = (files: FileList | File[]) => {
    const added: Item[] = [];
    for (const file of Array.from(files)) {
      const key = ++counter.current;
      const problem = validateUpload(file);
      added.push({ key, name: file.name, size: file.size, progress: 0, state: problem ? "error" : "uploading", error: problem ?? undefined });
      if (!problem) queue.current.push({ key, file });
    }
    setItems((xs) => [...added, ...xs].slice(0, 8));
    void drain();
  };

  const onDrop = (e: DragEvent) => { e.preventDefault(); setDragging(false); if (e.dataTransfer.files.length) add(e.dataTransfer.files); };

  return (
    <div className="space-y-3">
      <div onDragOver={(e) => { e.preventDefault(); setDragging(true); }} onDragLeave={() => setDragging(false)} onDrop={onDrop}
        onClick={() => input.current?.click()} role="button" tabIndex={0}
        onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") input.current?.click(); }}
        className={`flex cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed px-4 py-8 text-center transition-colors ${dragging ? "border-indigo-500 bg-indigo-50" : "border-slate-300 hover:border-indigo-400 hover:bg-slate-50"}`}>
        <span className="text-2xl">📄</span>
        <p className="mt-2 text-sm font-medium text-slate-700">Drop files here or click to browse</p>
        <p className="mt-1 text-xs text-slate-500">{ALLOWED_EXTENSIONS.map((e) => e.slice(1).toUpperCase()).join(", ")} · docs {MAX_UPLOAD_MB} MB, images {MAX_IMAGE_UPLOAD_MB} MB</p>
        <input ref={input} type="file" multiple hidden accept={ALLOWED_EXTENSIONS.join(",")}
          onChange={(e) => { if (e.target.files?.length) add(e.target.files); e.target.value = ""; }} />
      </div>
      {items.length > 0 && (
        <ul className="space-y-2">
          {items.map((it) => (
            <li key={it.key} className="rounded-lg border border-slate-200 px-3 py-2 text-sm">
              <div className="flex items-center justify-between gap-2">
                <span className="truncate font-medium">{it.name}</span>
                <span className="shrink-0 text-xs text-slate-500">{formatBytes(it.size)}</span>
              </div>
              {it.state === "uploading" && (
                <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-slate-100">
                  <div className="h-full bg-indigo-500 transition-all" style={{ width: `${Math.round(it.progress * 100)}%` }} />
                </div>
              )}
              {it.state === "done" && <p className="mt-1 text-xs text-emerald-700">Uploaded. Processing has started.</p>}
              {it.state === "error" && <p role="alert" className="mt-1 text-xs text-red-600">{it.error}</p>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
