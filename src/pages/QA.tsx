/**
 * src/pages/QA.tsx
 *
 * AI Chat with source citations.
 * Each AI answer shows collapsible "Sources" cards revealing
 * the exact document excerpts Gemini used to form its answer.
 */
import { useState, useRef, useEffect, useCallback } from "react"
import ReactMarkdown from "react-markdown"
import { DashboardLayout } from "@/components/layout/DashboardLayout"
import { listDocuments, DocumentOut } from "@/api/documents"

// ── types ─────────────────────────────────────────────────────────────────────

interface SourceChunk {
  chunk_index: number
  text: string
  score: number          // 0–1, higher = more relevant
  document_id: string
  document_title: string
}

interface Message {
  id: string
  role: "user" | "ai"
  content: string
  sources?: SourceChunk[]   // only on AI messages
}

interface QASession {
  id: string
  document_id: string
  title: string
  created_at: string
  message_count: number
}

// ── API ───────────────────────────────────────────────────────────────────────

const BASE = (import.meta as any).env?.VITE_API_URL ?? "http://localhost:8000"

function authHeader(): Record<string, string> {
  const token = localStorage.getItem("token")
  return token ? { Authorization: `Bearer ${token}` } : {}
}

async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    headers: { "Content-Type": "application/json", ...authHeader(), ...((init.headers ?? {}) as any) },
    ...init,
  })
  if (res.status === 204) return undefined as unknown as T
  const body = await res.json()
  if (!res.ok) throw new Error(body.detail ?? `Request failed (${res.status})`)
  return body as T
}

const qaApi = {
  ask: (documentId: string, question: string, sessionId: string | null) =>
    apiFetch<{ session_id: string; answer: string; message_id: string; sources: SourceChunk[] }>("/api/qa/ask", {
      method: "POST",
      body: JSON.stringify({ document_id: documentId, question, session_id: sessionId }),
    }),
  listSessions: (documentId: string) =>
    apiFetch<QASession[]>(`/api/qa/sessions?document_id=${documentId}`),
  getSession: (sessionId: string) =>
    apiFetch<{ id: string; messages: { id: string; role: string; content: string }[] }>(`/api/qa/sessions/${sessionId}`),
  deleteSession: (sessionId: string) =>
    apiFetch<void>(`/api/qa/sessions/${sessionId}`, { method: "DELETE" }),
}

// ── SourceCard component ──────────────────────────────────────────────────────

function SourceCard({ source, index }: { source: SourceChunk; index: number }) {
  const [expanded, setExpanded] = useState(false)
  const pct = Math.round(source.score * 100)

  const barColor =
    pct >= 70 ? "var(--green, #3fb950)" :
    pct >= 40 ? "var(--yellow, #d29922)" :
                "var(--muted, #8b949e)"

  return (
    <div
      style={{
        border: "1px solid var(--border, #30363d)",
        borderRadius: 6,
        overflow: "hidden",
        fontSize: 12,
        background: "var(--surface, #161b22)",
      }}
    >
      {/* Header row — always visible */}
      <div
        onClick={() => setExpanded(e => !e)}
        style={{
          display: "flex",
          alignItems: "center",
          gap: 8,
          padding: "6px 10px",
          cursor: "pointer",
          userSelect: "none",
        }}
      >
        {/* Relevance badge */}
        <div style={{
          display: "flex",
          alignItems: "center",
          gap: 4,
          flexShrink: 0,
        }}>
          <div style={{
            width: 32,
            height: 4,
            borderRadius: 2,
            background: "var(--border, #30363d)",
            overflow: "hidden",
          }}>
            <div style={{ width: `${pct}%`, height: "100%", background: barColor, borderRadius: 2 }} />
          </div>
          <span style={{ color: barColor, fontWeight: 700, fontSize: 10 }}>{pct}%</span>
        </div>

        {/* Excerpt preview */}
        <span style={{
          flex: 1,
          color: "var(--muted, #8b949e)",
          overflow: "hidden",
          textOverflow: "ellipsis",
          whiteSpace: "nowrap",
        }}>
          {source.text.slice(0, 80)}…
        </span>

        {/* Toggle arrow */}
        <span style={{ color: "var(--muted, #8b949e)", flexShrink: 0, fontSize: 10 }}>
          {expanded ? "▲" : "▼"}
        </span>
      </div>

      {/* Expanded content */}
      {expanded && (
        <div style={{
          borderTop: "1px solid var(--border, #30363d)",
          padding: "10px 12px",
          color: "var(--text, #e6edf3)",
          lineHeight: 1.65,
          whiteSpace: "pre-wrap",
          maxHeight: 240,
          overflowY: "auto",
          fontSize: 12,
        }}>
          {source.text}
        </div>
      )}
    </div>
  )
}

// ── SourcePanel component ─────────────────────────────────────────────────────

function SourcePanel({ sources }: { sources: SourceChunk[] }) {
  const [open, setOpen] = useState(false)
  if (!sources || sources.length === 0) return null

  // Sort by score descending for display
  const sorted = [...sources].sort((a, b) => b.score - a.score)

  return (
    <div style={{ marginTop: 8 }}>
      <button
        onClick={() => setOpen(o => !o)}
        style={{
          display: "flex",
          alignItems: "center",
          gap: 6,
          background: "none",
          border: "1px solid var(--border, #30363d)",
          borderRadius: 6,
          padding: "4px 10px",
          cursor: "pointer",
          fontSize: 11,
          color: "var(--muted, #8b949e)",
          fontFamily: "inherit",
        }}
      >
        <span>📎</span>
        <span>{sources.length} source{sources.length !== 1 ? "s" : ""} used</span>
        <span style={{ fontSize: 9 }}>{open ? "▲" : "▼"}</span>
      </button>

      {open && (
        <div style={{ marginTop: 6, display: "flex", flexDirection: "column", gap: 6 }}>
          {sorted.map((src, i) => (
            <SourceCard key={`${src.document_id}-${src.chunk_index}`} source={src} index={i} />
          ))}
        </div>
      )}
    </div>
  )
}

// ── Message bubble ────────────────────────────────────────────────────────────

function AiMessage({ msg }: { msg: Message }) {
  return (
    <div className="chat-msg ai">
      <div className="avatar" style={{ width: "26px", height: "26px", fontSize: "10px", flexShrink: 0 }}>AI</div>
      <div style={{ display: "flex", flexDirection: "column", flex: 1, minWidth: 0 }}>
        <div className="msg-bubble">
          <ReactMarkdown
            components={{
              p:    ({ children }) => <p style={{ margin: "3px 0" }}>{children}</p>,
              ul:   ({ children }) => <ul style={{ paddingLeft: 18, margin: "5px 0" }}>{children}</ul>,
              ol:   ({ children }) => <ol style={{ paddingLeft: 18, margin: "5px 0" }}>{children}</ol>,
              code: ({ children }) => (
                <code style={{ background: "rgba(0,0,0,0.15)", padding: "1px 5px", borderRadius: 3, fontSize: 12 }}>
                  {children}
                </code>
              ),
            }}
          >
            {msg.content}
          </ReactMarkdown>
        </div>

        {/* Source citations panel */}
        {msg.sources && msg.sources.length > 0 && (
          <SourcePanel sources={msg.sources} />
        )}
      </div>
    </div>
  )
}

// ── Main component ────────────────────────────────────────────────────────────

export default function QA() {
  const [docs, setDocs]                   = useState<DocumentOut[]>([])
  const [isLoadingDocs, setIsLoadingDocs] = useState(true)
  const [selectedDoc, setSelectedDoc]     = useState<string | null>(null)
  const [sessions, setSessions]           = useState<QASession[]>([])
  const [sessionId, setSessionId]         = useState<string | null>(null)
  const [messages, setMessages]           = useState<Message[]>([
    { id: "welcome", role: "ai", content: "Hello! Select a document on the left and ask me anything." }
  ])
  const [inputMessage, setInputMessage]   = useState("")
  const [isSending, setIsSending]         = useState(false)
  const [error, setError]                 = useState<string | null>(null)
  const messagesEndRef                    = useRef<HTMLDivElement>(null)

  const scrollToBottom = () => messagesEndRef.current?.scrollIntoView({ behavior: "smooth" })
  useEffect(scrollToBottom, [messages, isSending])

  useEffect(() => {
    listDocuments()
      .then(setDocs)
      .catch(() => setError("Failed to load documents."))
      .finally(() => setIsLoadingDocs(false))
  }, [])

  const loadSessions = useCallback(async (docId: string) => {
    try { setSessions(await qaApi.listSessions(docId)) } catch { /* non-fatal */ }
  }, [])

  async function selectDocument(docId: string) {
    setSelectedDoc(docId); setSessionId(null); setError(null)
    setMessages([{ id: "doc-sel", role: "ai", content: "Document loaded! Ask me anything about it." }])
    await loadSessions(docId)
  }

  async function openSession(id: string) {
    try {
      const data = await qaApi.getSession(id)
      setSessionId(data.id)
      setMessages(data.messages.map(m => ({
        id: m.id, role: m.role === "user" ? "user" : "ai", content: m.content,
        // Historical messages don't have sources stored — that's fine
      })))
    } catch (e: any) { setError(`Could not load session: ${e.message}`) }
  }

  function newSession() {
    setSessionId(null); setError(null)
    setMessages([{ id: "new-sess", role: "ai", content: "New session started. Ask me anything!" }])
  }

  async function deleteSession(id: string, e: React.MouseEvent) {
    e.stopPropagation()
    if (!window.confirm("Delete this session?")) return
    await qaApi.deleteSession(id)
    if (id === sessionId) newSession()
    if (selectedDoc) loadSessions(selectedDoc)
  }

  async function handleSend() {
    const q = inputMessage.trim()
    if (!q || !selectedDoc || isSending) return

    setError(null); setInputMessage("")
    const tempId = `temp-${Date.now()}`
    setMessages(prev => [...prev, { id: tempId, role: "user", content: q }])
    setIsSending(true)

    try {
      const res = await qaApi.ask(selectedDoc, q, sessionId)
      setSessionId(res.session_id)
      setMessages(prev => [
        ...prev,
        {
          id:      res.message_id,
          role:    "ai",
          content: res.answer,
          sources: res.sources ?? [],   // ← attach sources to the message
        },
      ])
      if (selectedDoc) loadSessions(selectedDoc)
    } catch (e: any) {
      setError(e.message)
      setMessages(prev => prev.filter(m => m.id !== tempId))
      setInputMessage(q)
    } finally {
      setIsSending(false)
    }
  }

  function handleKeyDown(e: React.KeyboardEvent) {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); handleSend() }
  }

  const currentDocName = docs.find(d => d.id === selectedDoc)?.title ?? "Select a document"

  return (
    <DashboardLayout>
      <div id="sec-qa" className="dash-content">
        <div className="dash-header">
          <div>
            <div className="dash-title">Ask AI</div>
            <div className="dash-sub">Chat with your documents</div>
          </div>
        </div>

        <div className="qa-layout">
          {/* ── left panel ── */}
          <div>
            <div style={{ fontSize: "11px", fontWeight: 700, textTransform: "uppercase", letterSpacing: "1px", color: "var(--dim)", marginBottom: "8px" }}>
              Select Document
            </div>
            <div className="qa-docs">
              {isLoadingDocs ? (
                <div style={{ padding: "10px", fontSize: "13px", color: "var(--muted)" }}>Loading documents...</div>
              ) : docs.length === 0 ? (
                <div style={{ padding: "10px", fontSize: "13px", color: "var(--muted)" }}>No documents available.</div>
              ) : docs.map(doc => (
                <div key={doc.id} className={`qa-doc-item ${selectedDoc === doc.id ? "active" : ""}`} onClick={() => selectDocument(doc.id)}>
                  <div className="qa-doc-icon">📄</div>
                  <div className="qa-doc-name">{doc.title}</div>
                </div>
              ))}
            </div>

            {selectedDoc && (
              <div style={{ marginTop: 20 }}>
                <div style={{ fontSize: "11px", fontWeight: 700, textTransform: "uppercase", letterSpacing: "1px", color: "var(--dim)", marginBottom: "8px" }}>
                  Past Sessions
                </div>
                {sessions.length === 0
                  ? <div style={{ padding: "10px", fontSize: "12px", color: "var(--muted)" }}>No sessions yet.</div>
                  : sessions.map(s => (
                    <div key={s.id} className={`qa-doc-item ${s.id === sessionId ? "active" : ""}`} onClick={() => openSession(s.id)} style={{ fontSize: 12 }}>
                      <div className="qa-doc-icon" style={{ fontSize: 11 }}>💬</div>
                      <div className="qa-doc-name" style={{ flex: 1, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{s.title}</div>
                      <span onClick={e => deleteSession(s.id, e)} style={{ opacity: 0.4, cursor: "pointer", paddingLeft: 6 }}>×</span>
                    </div>
                  ))
                }
                <div className="qa-doc-item" onClick={newSession} style={{ marginTop: 6, opacity: 0.6 }}>
                  <div className="qa-doc-icon">＋</div>
                  <div className="qa-doc-name">New session</div>
                </div>
              </div>
            )}
          </div>

          {/* ── chat panel ── */}
          <div className="chat-box">
            <div className="chat-header">💬 {currentDocName}</div>

            <div className="chat-messages">
              {messages.map(msg => (
                msg.role === "ai"
                  ? <AiMessage key={msg.id} msg={msg} />
                  : (
                    <div key={msg.id} className="chat-msg user">
                      <div className="msg-bubble">{msg.content}</div>
                    </div>
                  )
              ))}

              {isSending && (
                <div className="chat-msg ai">
                  <div className="avatar" style={{ width: 26, height: 26, fontSize: 10, flexShrink: 0 }}>AI</div>
                  <div className="msg-bubble" style={{ display: "flex", gap: 4, alignItems: "center", padding: "10px 14px" }}>
                    <style>{`@keyframes qa-blink{0%,100%{opacity:.2}50%{opacity:1}}`}</style>
                    {[0,1,2].map(i => (
                      <span key={i} style={{ display: "inline-block", width: 6, height: 6, borderRadius: "50%", background: "currentColor", animation: `qa-blink 1.2s ${i*0.2}s infinite` }} />
                    ))}
                  </div>
                </div>
              )}

              <div ref={messagesEndRef} />
            </div>

            {error && (
              <div style={{ margin: "0 12px 8px", padding: "8px 12px", background: "rgba(220,38,38,0.1)", border: "1px solid rgba(220,38,38,0.3)", borderRadius: 6, fontSize: 12, color: "#f87171" }}>
                ⚠ {error}
              </div>
            )}

            <div className="chat-input-bar">
              <input
                className="input"
                placeholder={selectedDoc ? "Ask a question…" : "Select a document first..."}
                value={inputMessage}
                onChange={e => setInputMessage(e.target.value)}
                onKeyDown={handleKeyDown}
                disabled={!selectedDoc || isSending}
              />
              <button
                className="btn btn-primary btn-sm"
                onClick={handleSend}
                disabled={!selectedDoc || !inputMessage.trim() || isSending}
              >
                {isSending ? "…" : "Send"}
              </button>
            </div>
          </div>
        </div>
      </div>
    </DashboardLayout>
  )
}
