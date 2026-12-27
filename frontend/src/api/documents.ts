import { ApiError, authHeaders, authenticatedFetch, checkUnauthorized, networkError, parseError, refreshAccessToken, request, url } from "./client";
import type { DocStatus, DocumentList, DocumentOut } from "./types";
import { authProvider } from "../auth/config";

export function listDocuments(p: { status?: DocStatus; limit?: number; offset?: number } = {}, signal?: AbortSignal) {
  const q = new URLSearchParams();
  if (p.status) q.set("status", p.status);
  q.set("limit", String(p.limit ?? 20));
  q.set("offset", String(p.offset ?? 0));
  return request<DocumentList>(`/api/v1/documents?${q}`, { signal });
}

export const deleteDocument = (id: string) => request<void>(`/api/v1/documents/${id}`, { method: "DELETE" });
export const reingestDocument = (id: string) => request<DocumentOut>(`/api/v1/documents/${id}/ingest`, { method: "POST" });

/** XMLHttpRequest keeps upload progress; Cognito sessions refresh once after a 401. */
export async function uploadDocument(file: File, onProgress?: (fraction: number) => void): Promise<DocumentOut> {
  const send = async (headers: Record<string, string>): Promise<{ status: number; body: any }> => new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", url("/api/v1/documents"));
    for (const [k, v] of Object.entries(headers)) xhr.setRequestHeader(k, v);
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress?.(e.loaded / e.total); };
    xhr.onerror = () => reject(networkError());
    xhr.onload = () => {
      let body: any = null;
      try { body = JSON.parse(xhr.responseText); } catch { /* ignore */ }
      resolve({ status: xhr.status, body });
    };
    const form = new FormData();
    form.append("file", file);
    xhr.send(form);
  });
  let headers = await authHeaders();
  let result = await send(headers);
  if (result.status === 401 && authProvider === "cognito") {
    try {
      const refreshed = await refreshAccessToken();
      headers = { Authorization: `Bearer ${refreshed}` };
      result = await send(headers);
    } catch { checkUnauthorized(new ApiError(401, "invalid_token", "Authentication required"), true); }
  }
  if (result.status >= 200 && result.status < 300) return result.body as DocumentOut;
  const err = new ApiError(result.status, result.body?.error?.code ?? "http_error",
    result.body?.error?.message ?? `Upload failed (${result.status})`, result.body?.error?.details ?? []);
  checkUnauthorized(err, true);
  throw err;
}

/** Downloads the original file (needs the bearer token, so a plain <a href> would not work). */
export async function downloadDocument(id: string, filename: string): Promise<void> {
  let res: Response;
  try { res = await authenticatedFetch(url(`/api/v1/documents/${id}/download`)); }
  catch (e) { if (e instanceof ApiError) throw e; throw networkError(); }
  if (!res.ok) { const err = await parseError(res); checkUnauthorized(err, true); throw err; }
  const blobUrl = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = blobUrl;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(blobUrl);
}
