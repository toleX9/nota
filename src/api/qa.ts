/**
 * src/api/qa.ts
 *
 * Typed API helpers for the Q&A endpoints.
 * Uses the same auth token pattern as the rest of your frontend.
 */

const BASE = import.meta.env.VITE_API_URL ?? "http://localhost:8000"

function authHeader(): Record<string, string> {
  const token = localStorage.getItem("token")   // same as your other API calls
  return token ? { Authorization: `Bearer ${token}` } : {}
}

async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    headers: {
      "Content-Type": "application/json",
      ...authHeader(),
      ...(init.headers as Record<string, string> ?? {}),
    },
    ...init,
  })
  if (res.status === 204) return undefined as unknown as T
  const body = await res.json()
  if (!res.ok) throw new Error(body.detail ?? `Request failed (${res.status})`)
  return body as T
}

// ── types ─────────────────────────────────────────────────────────────────────

export interface QAMessage {
  id: string
  role: "user" | "assistant"
  content: string
  created_at: string
}

export interface QASession {
  id: string
  document_id: string
  title: string
  created_at: string
  message_count: number
}

export interface QASessionDetail extends Omit<QASession, "message_count"> {
  messages: QAMessage[]
}

export interface AskResponse {
  session_id: string
  answer: string
  message_id: string
}

// ── API calls ─────────────────────────────────────────────────────────────────

export const qaApi = {
  /** Ask a question. Pass sessionId to continue an existing session. */
  ask(documentId: string, question: string, sessionId: string | null): Promise<AskResponse> {
    return apiFetch("/qa/ask", {
      method: "POST",
      body: JSON.stringify({
        document_id: documentId,
        question,
        session_id: sessionId,
      }),
    })
  },

  /** List sessions for a document (most recent first). */
  listSessions(documentId: string): Promise<QASession[]> {
    return apiFetch(`/qa/sessions?document_id=${documentId}`)
  },

  /** Load a session with all messages. */
  getSession(sessionId: string): Promise<QASessionDetail> {
    return apiFetch(`/qa/sessions/${sessionId}`)
  },

  /** Delete a session permanently. */
  deleteSession(sessionId: string): Promise<void> {
    return apiFetch(`/qa/sessions/${sessionId}`, { method: "DELETE" })
  },
}
