/**
 * src/hooks/useStreamingChat.ts
 *
 * React hook that calls POST /api/qa/stream and streams
 * the Gemini response token-by-token into a state string.
 *
 * Usage in QA.tsx:
 *
 *   import { useStreamingChat } from "@/hooks/useStreamingChat"
 *
 *   const { send, isStreaming, streamingText, error } = useStreamingChat()
 *
 *   // Replace your handleSend with:
 *   await send({
 *     documentId: selectedDoc,
 *     question: inputMessage,
 *     sessionId,
 *     onSessionId: (id) => setSessionId(id),
 *     onDone: (messageId, fullText) => {
 *       setMessages(prev => [...prev, { id: messageId, role: "ai", content: fullText }])
 *     },
 *   })
 */

import { useState, useRef } from "react"

const BASE = (import.meta as any).env?.VITE_API_URL ?? "http://localhost:8000"

function authHeader(): Record<string, string> {
  const token = localStorage.getItem("token")
  return token ? { Authorization: `Bearer ${token}` } : {}
}

interface SendOptions {
  documentId: string
  question: string
  sessionId: string | null
  onSessionId?: (id: string) => void
  onToken?: (token: string) => void
  onDone?: (messageId: string, fullText: string) => void
  onError?: (msg: string) => void
}

export function useStreamingChat() {
  const [isStreaming, setIsStreaming]   = useState(false)
  const [streamingText, setStreamingText] = useState("")
  const [error, setError]               = useState<string | null>(null)
  const abortRef                        = useRef<AbortController | null>(null)

  async function send(opts: SendOptions) {
    if (isStreaming) return
    setIsStreaming(true)
    setStreamingText("")
    setError(null)

    abortRef.current = new AbortController()
    let fullText = ""

    try {
      const res = await fetch(`${BASE}/api/qa/stream`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeader() },
        body: JSON.stringify({
          document_id: opts.documentId,
          question: opts.question,
          session_id: opts.sessionId,
        }),
        signal: abortRef.current.signal,
      })

      if (!res.ok) {
        const body = await res.json().catch(() => ({}))
        throw new Error(body.detail ?? `Request failed (${res.status})`)
      }

      const reader  = res.body!.getReader()
      const decoder = new TextDecoder()

      while (true) {
        const { done, value } = await reader.read()
        if (done) break

        const raw = decoder.decode(value, { stream: true })
        // SSE format: each line is "data: {...}

"
        for (const line of raw.split("\n")) {
          if (!line.startsWith("data: ")) continue
          try {
            const payload = JSON.parse(line.slice(6))

            if (payload.error) {
              setError(payload.error)
              opts.onError?.(payload.error)
              return
            }
            if (payload.session_id) {
              opts.onSessionId?.(payload.session_id)
            }
            if (payload.token) {
              fullText += payload.token
              setStreamingText(fullText)
              opts.onToken?.(payload.token)
            }
            if (payload.done) {
              opts.onDone?.(payload.message_id, fullText)
            }
          } catch { /* partial chunk — ignore */ }
        }
      }
    } catch (e: any) {
      if (e.name !== "AbortError") {
        setError(e.message)
        opts.onError?.(e.message)
      }
    } finally {
      setIsStreaming(false)
    }
  }

  function cancel() {
    abortRef.current?.abort()
    setIsStreaming(false)
  }

  return { send, cancel, isStreaming, streamingText, error }
}
