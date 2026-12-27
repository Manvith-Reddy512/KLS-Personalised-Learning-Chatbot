// Mirrors the backend response models (user-service, document-service, chat-orchestrator-service).
export interface User {
  id: string;
  email: string;
  full_name: string;
  role: "student" | "admin";
  created_at: string;
}

export interface TokenResponse { access_token: string; token_type: "bearer"; expires_in: number; user: User }

export type DocStatus = "uploaded" | "queued" | "processing" | "ready" | "failed";
export interface DocumentOut {
  id: string;
  title: string;
  filename: string;
  content_type: string;
  size_bytes: number;
  description: string | null;
  tags: string[];
  status: DocStatus;
  status_detail: string | null;
  chunk_count: number | null;
  page_count: number | null;
  created_at: string;
  updated_at: string;
  ready_at: string | null;
}
export interface DocumentList { items: DocumentOut[]; total: number; limit: number; offset: number }

export interface Source {
  id: number;
  document_id: string;
  filename: string;
  page: number | null;
  chunk_indices: number[];
  score: number;
  snippet: string;
  text: string;
  cited: boolean;
}
export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  sources: Source[];
  grounded: boolean;
  response_mode?: "direct" | "rag";
  created_at: string;
}

export interface ChatRequest { message: string; conversation_id?: string; document_ids?: string[] }
export interface Conversation { id: string; title: string; selected_document_ids: string[]; message_count: number; created_at: string; updated_at: string }
export interface ConversationList { items: Conversation[]; total: number; limit: number; offset: number }
export interface ConversationDetail { conversation: Conversation; messages: ChatMessage[]; limit: number; offset: number }

// These event shapes intentionally mirror services/chat-orchestrator-service/app/routers/chat.py.
export type StreamEvent =
  | {
      type: "meta";
      conversation_id: string;
      sources: Source[];
      grounded: boolean;
      response_mode: "direct" | "rag";
      query_used: string;
    }
  | { type: "token"; text: string }
  | {
      type: "done";
      message_id: string;
      conversation_id: string;
      citations: number[];
    }
  | { type: "error"; error: { code: string; message: string } };

export interface ServiceStatus { status: "up" | "degraded" | "down" }
export interface SystemStatus { status: "up" | "degraded"; services: Record<string, ServiceStatus> }


export interface LearnerPreferences {
  learning_styles: ("visual" | "auditory" | "reading_writing" | "kinesthetic")[];
  difficulty_level: "beginner" | "intermediate" | "advanced";
  explanation_style: "concise" | "detailed" | "step_by_step" | "analogy_based";
  answer_length: "short" | "medium" | "long";
  preferred_language: string;
  subjects_of_interest: string[];
  learning_goals: string[];
  daily_study_minutes: number;
}
