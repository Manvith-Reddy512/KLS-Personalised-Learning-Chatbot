import { SSEParser } from "../lib/sse";
import { ApiError, authenticatedFetch, checkUnauthorized, networkError, parseError, request, url } from "./client";
import type { ChatMessage, ChatRequest, ConversationDetail, ConversationList, Source, StreamEvent, SystemStatus, Conversation } from "./types";

export const listConversations = (p: { limit?: number; offset?: number } = {}, signal?: AbortSignal) =>
  request<ConversationList>(`/api/v1/conversations?limit=${p.limit ?? 30}&offset=${p.offset ?? 0}`, { signal });
export const getConversation = (id: string, signal?: AbortSignal) =>
  request<ConversationDetail>(`/api/v1/conversations/${id}`, { signal });
export const deleteConversation = (id: string) => request<void>(`/api/v1/conversations/${id}`, { method: "DELETE" });
export const updateConversationScope = (id: string, selected_document_ids: string[]) =>
  request<Conversation>(`/api/v1/conversations/${id}/scope`, { method: "PATCH", json: { selected_document_ids } });
export const getSystemStatus = () => request<SystemStatus>("/api/v1/system/status", { auth: false });

export interface StreamMeta {
  conversationId: string;
  sources: Source[];
  grounded: boolean;
  responseMode: "direct" | "rag";
  queryUsed: string;
}

export interface StreamHandlers {
  onMeta(m: StreamMeta): void;
  onToken(text: string): void;
  onDone(message: ChatMessage): void;
}

/** POST /chat/stream and dispatch SSE events. Resolves when the stream finished cleanly; throws ApiError on
 *  HTTP errors, in-band `error` events or a connection that ended without a `done` event. Abort via `signal`. */
export async function streamChat(body: ChatRequest, h: StreamHandlers, signal?: AbortSignal): Promise<void> {
  let res: Response;
  try {
    res = await authenticatedFetch(url("/api/v1/chat/stream"), {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
      body: JSON.stringify(body),
      signal,
    });
  } catch (e) {
    if ((e as Error).name === "AbortError" || e instanceof ApiError) throw e;
    throw networkError();
  }

  if (!res.ok) {
    const err = await parseError(res);
    checkUnauthorized(err, true);
    throw err;
  }
  if (!res.body) throw new ApiError(0, "stream_unsupported", "Streaming is not supported by this browser");

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  const parser = new SSEParser();
  let finished = false;
  let answer = "";
  let meta: Extract<StreamEvent, { type: "meta" }> | null = null;

  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;

      for (const data of parser.push(decoder.decode(value, { stream: true }))) {
        if (data === "[DONE]") continue;

        let evt: StreamEvent;
        try {
          evt = JSON.parse(data) as StreamEvent;
        } catch {
          continue;
        }

        if (evt.type === "meta") {
          meta = evt;
          h.onMeta({
            conversationId: evt.conversation_id,
            sources: evt.sources ?? [],
            grounded: evt.grounded,
            responseMode: evt.response_mode,
            queryUsed: evt.query_used,
          });
        } else if (evt.type === "token") {
          answer += evt.text;
          h.onToken(evt.text);
        } else if (evt.type === "done") {
          finished = true;

          // The backend's done event contains IDs and citation IDs, not a ChatMessage.
          // Build the final UI message from the tokens already streamed plus the meta event.
          const citedIds = new Set(evt.citations ?? []);
          const sources = (meta?.sources ?? []).map((source) => ({
            ...source,
            cited: citedIds.has(source.id),
          }));

          const message: ChatMessage = {
            id: evt.message_id,
            role: "assistant",
            content: answer,
            sources,
            grounded: meta?.grounded ?? sources.length > 0,
            response_mode: meta?.response_mode ?? "rag",
            // The stream's done event has no timestamp; persisted history supplies the server timestamp.
            created_at: new Date().toISOString(),
          };

          h.onDone(message);
        } else if (evt.type === "error") {
          throw new ApiError(502, evt.error.code, evt.error.message);
        }
      }
    }
  } catch (e) {
    if ((e as Error).name === "AbortError" || e instanceof ApiError) throw e;
    throw new ApiError(0, "stream_interrupted", "The connection was interrupted");
  }

  if (!finished) throw new ApiError(0, "stream_interrupted", "The answer was interrupted before it finished");
}
