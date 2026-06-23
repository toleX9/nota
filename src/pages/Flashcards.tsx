/**
 * src/pages/Flashcards.tsx  — Phase 2
 *
 * Tabs: Browse | Study (SM-2) | Quiz | Progress
 * All rating buttons call POST /flashcards/{id}/review with SM-2 rating.
 * Quiz mode: multiple-choice generated from card pool.
 * Progress tab: real stats from GET /flashcards/stats.
 */
import { useState, useEffect } from "react"
import { DashboardLayout } from "@/components/layout/DashboardLayout"
import {
  useFlashcards, useGenerateFlashcards, useDeleteFlashcard,
  useReviewFlashcard, useDueFlashcards, useFlashcardStats,
  Flashcard,
} from "@/api/flashcards"
import { useDocuments } from "@/hooks/useDocuments"
import { toast } from "sonner"
import { Link } from "react-router-dom"

// ── SM-2 rating labels ────────────────────────────────────────────────────────
const RATINGS = [
  { value: 0, emoji: "😰", label: "Again",   sub: "Didn't know",  cls: "r-again" },
  { value: 1, emoji: "😅", label: "Hard",    sub: "Struggled",    cls: "r-hard"  },
  { value: 2, emoji: "🙂", label: "Good",    sub: "Knew it",      cls: "r-good"  },
  { value: 3, emoji: "😎", label: "Easy",    sub: "Too easy!",    cls: "r-easy"  },
]

// ── Quiz helpers ──────────────────────────────────────────────────────────────
function buildChoices(correct: Flashcard, pool: Flashcard[]): string[] {
  const wrong = pool
    .filter(c => c.id !== correct.id)
    .sort(() => Math.random() - 0.5)
    .slice(0, 3)
    .map(c => c.answer)
  return [...wrong, correct.answer].sort(() => Math.random() - 0.5)
}

// ── component ─────────────────────────────────────────────────────────────────
export default function Flashcards() {
  type Tab = "browse" | "study" | "quiz" | "progress"
  const [tab,            setTab]            = useState<Tab>("browse")
  const [showGenSelect,  setShowGenSelect]  = useState(false)

  // Study mode state
  const [studyQueue,     setStudyQueue]     = useState<Flashcard[]>([])
  const [studyIndex,     setStudyIndex]     = useState(0)
  const [studyRevealed,  setStudyRevealed]  = useState(false)
  const [studyAnswer,    setStudyAnswer]    = useState("")
  const [studyDone,      setStudyDone]      = useState(false)
  const [studyScores,    setStudyScores]    = useState({ again: 0, hard: 0, good: 0, easy: 0 })

  // Quiz mode state
  const [quizQueue,      setQuizQueue]      = useState<Flashcard[]>([])
  const [quizIndex,      setQuizIndex]      = useState(0)
  const [quizChoices,    setQuizChoices]    = useState<string[]>([])
  const [quizSelected,   setQuizSelected]   = useState<string | null>(null)
  const [quizCorrect,    setQuizCorrect]    = useState(0)
  const [quizDone,       setQuizDone]       = useState(false)

  // Data
  const { data: allCards    = [], isLoading,           refetch: refetchCards } = useFlashcards()
  const { data: dueCards    = [],                      refetch: refetchDue   } = useDueFlashcards()
  const { data: stats,        isLoading: statsLoading, refetch: refetchStats } = useFlashcardStats()
  const { documents }                                                           = useDocuments()
  const generateMutation   = useGenerateFlashcards()
  const deleteMutation     = useDeleteFlashcard()
  const reviewMutation     = useReviewFlashcard()

  // ── Study mode init ──────────────────────────────────────────────────────
  function startStudy(cards: Flashcard[]) {
    setStudyQueue([...cards].sort(() => Math.random() - 0.5))
    setStudyIndex(0)
    setStudyRevealed(false)
    setStudyAnswer("")
    setStudyDone(false)
    setStudyScores({ again: 0, hard: 0, good: 0, easy: 0 })
    setTab("study")
  }

  // ── Quiz mode init ────────────────────────────────────────────────────────
  function startQuiz(cards: Flashcard[]) {
    const shuffled = [...cards].sort(() => Math.random() - 0.5).slice(0, 10)
    setQuizQueue(shuffled)
    setQuizIndex(0)
    setQuizCorrect(0)
    setQuizDone(false)
    if (shuffled.length > 0) {
      setQuizChoices(buildChoices(shuffled[0], cards))
    }
    setQuizSelected(null)
    setTab("quiz")
  }

  // ── SM-2 review ───────────────────────────────────────────────────────────
  async function handleRate(rating: number) {
    const card = studyQueue[studyIndex]
    if (!card) return
    const key = ["again","hard","good","easy"][rating] as keyof typeof studyScores
    setStudyScores(prev => ({ ...prev, [key]: prev[key] + 1 }))

    try {
      await reviewMutation.mutateAsync({ id: card.id, rating })
    } catch {
      toast.error("Failed to save review — progress not lost, continuing...")
    }

    if (studyIndex < studyQueue.length - 1) {
      setStudyIndex(studyIndex + 1)
      setStudyRevealed(false)
      setStudyAnswer("")
    } else {
      setStudyDone(true)
      refetchDue()
      refetchStats()
    }
  }

  // ── Quiz answer ────────────────────────────────────────────────────────────
  function handleQuizAnswer(choice: string) {
    if (quizSelected) return   // already answered
    const correct = quizQueue[quizIndex]?.answer
    setQuizSelected(choice)
    if (choice === correct) {
      setQuizCorrect(prev => prev + 1)
      // SM-2: correct = Good (2)
      reviewMutation.mutate({ id: quizQueue[quizIndex].id, rating: 2 })
    } else {
      // SM-2: wrong = Again (0)
      reviewMutation.mutate({ id: quizQueue[quizIndex].id, rating: 0 })
    }
  }

  function nextQuizCard() {
    if (quizIndex < quizQueue.length - 1) {
      const nextIdx = quizIndex + 1
      setQuizIndex(nextIdx)
      setQuizSelected(null)
      setQuizChoices(buildChoices(quizQueue[nextIdx], allCards))
    } else {
      setQuizDone(true)
      refetchDue()
      refetchStats()
    }
  }

  // ── Generate ──────────────────────────────────────────────────────────────
  async function handleGenerate(docId: string) {
    setShowGenSelect(false)
    toast.promise(generateMutation.mutateAsync({ docId }), {
      loading: "Generating flashcards with AI...",
      success: (data) => `Generated ${data.length} flashcards!`,
      error:   (err)  => err?.data?.detail || err?.message || "Generation failed",
    })
  }

  // ── Delete ─────────────────────────────────────────────────────────────────
  async function handleDelete(id: string, e: React.MouseEvent) {
    e.stopPropagation()
    if (!confirm("Delete this flashcard?")) return
    await deleteMutation.mutateAsync(id)
    toast.success("Card deleted")
  }

  if (isLoading) {
    return (
      <DashboardLayout>
        <div style={{ padding: "40px", textAlign: "center", color: "var(--muted)" }}>
          Loading flashcards...
        </div>
      </DashboardLayout>
    )
  }

  const currentStudyCard = studyQueue[studyIndex]
  const currentQuizCard  = quizQueue[quizIndex]

  return (
    <DashboardLayout>
      <div id="sec-flashcards" className="dash-content">

        {/* ── Header ── */}
        <div className="dash-header">
          <div>
            <div className="dash-title">Flashcards</div>
            <div className="dash-sub">
              {allCards.length} total
              {stats && stats.due_today > 0 && (
                <span className="tag tag-amber" style={{ marginLeft: "10px", fontSize: "11px" }}>
                  {stats.due_today} due today
                </span>
              )}
            </div>
          </div>
          <div style={{ display: "flex", gap: "8px", alignItems: "center", position: "relative" }}>
            {dueCards.length > 0 && (
              <button className="btn btn-ghost btn-sm" onClick={() => startStudy(dueCards)}>
                📅 Study Due ({dueCards.length})
              </button>
            )}
            <button className="btn btn-primary btn-sm" onClick={() => setShowGenSelect(!showGenSelect)}>
              ✨ Generate
            </button>
            {showGenSelect && (
              <div className="card" style={{
                position: "absolute", top: "100%", right: 0, zIndex: 100,
                width: "280px", marginTop: "10px", padding: "12px",
                boxShadow: "var(--shadow-lg)",
              }}>
                <div style={{ fontWeight: 600, fontSize: "13px", marginBottom: "10px" }}>
                  Select a document:
                </div>
                {documents.length === 0 ? (
                  <div style={{ fontSize: "12px", color: "var(--muted)" }}>
                    No documents. <Link to="/upload" style={{ color: "var(--amber)" }}>Upload one</Link> first.
                  </div>
                ) : (
                  <div style={{ display: "flex", flexDirection: "column", gap: "4px" }}>
                    {documents.map(doc => (
                      <button
                        key={doc.id}
                        className="btn btn-ghost btn-sm"
                        style={{ textAlign: "left", justifyContent: "flex-start", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}
                        onClick={() => handleGenerate(doc.id)}
                      >
                        📄 {doc.title}
                      </button>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
        </div>

        {/* ── Tabs ── */}
        <div className="fc-view-tabs">
          {(["browse","study","quiz","progress"] as Tab[]).map(t => (
            <div
              key={t}
              className={`fc-tab ${tab === t ? "active" : ""}`}
              onClick={() => {
                if (t === "study" && allCards.length > 0) { startStudy(allCards); return }
                if (t === "quiz"  && allCards.length > 0) { startQuiz(allCards);  return }
                setTab(t)
              }}
            >
              {{ browse: "🗂 Browse", study: "📖 Study", quiz: "🎯 Quiz", progress: "📊 Progress" }[t]}
            </div>
          ))}
        </div>

        {allCards.length === 0 ? (
          <div className="empty" style={{ marginTop: "40px" }}>
            <div className="empty-icon">🃏</div>
            <h3>No flashcards yet</h3>
            <p>Generate flashcards from your documents to start studying.</p>
          </div>
        ) : (

          <>
            {/* ═══════════════════════════════════════════
                BROWSE TAB
            ═══════════════════════════════════════════ */}
            {tab === "browse" && (
              <div>
                <div className="fc-filter-row" style={{ marginBottom: "14px" }}>
                  <div style={{ fontSize: "13px", color: "var(--muted)" }}>
                    {allCards.length} cards
                  </div>
                  <div style={{ display: "flex", gap: "8px" }}>
                    <button className="btn btn-ghost btn-sm" onClick={() => startStudy(allCards)}>📖 Study all</button>
                    <button className="btn btn-ghost btn-sm" onClick={() => startQuiz(allCards)}>🎯 Quiz me</button>
                  </div>
                </div>
                <div className="fc-grid">
                  {allCards.map(card => (
                    <div
                      key={card.id}
                      id={`fc-${card.id}`}
                      className="fc-card"
                      onClick={() => document.getElementById(`fc-${card.id}`)?.classList.toggle("flipped")}
                    >
                      <div className="fc-inner">
                        <div className="fc-front">
                          <div className="fc-q">{card.question}</div>
                          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: "10px" }}>
                            <span className={`tag tag-${card.difficulty === "easy" ? "teal" : card.difficulty === "hard" ? "rose" : "amber"}`} style={{ fontSize: "10px" }}>
                              {card.difficulty || "medium"}
                            </span>
                            <div style={{ display: "flex", gap: "6px", alignItems: "center" }}>
                              {card.status === "mastered" && <span title="Mastered" style={{ fontSize: "12px" }}>⭐</span>}
                              {card.status === "learning" && <span title="Learning" style={{ fontSize: "12px" }}>🔄</span>}
                              <button
                                className="btn-icon"
                                style={{ fontSize: "12px", opacity: 0.5, padding: "2px" }}
                                title="Delete"
                                onClick={e => handleDelete(card.id, e)}
                              >🗑</button>
                            </div>
                          </div>
                        </div>
                        <div className="fc-back">
                          <div className="fc-a">{card.answer}</div>
                          <div className="fc-hint" style={{ marginTop: "10px", textAlign: "right", fontSize: "10px" }}>
                            {card.repetitions > 0 ? `Reviewed ${card.repetitions}×` : "Not yet reviewed"}
                          </div>
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* ═══════════════════════════════════════════
                STUDY TAB  (SM-2)
            ═══════════════════════════════════════════ */}
            {tab === "study" && (
              <div className="fc-study-view active">
                {studyDone ? (
                  // Session complete summary
                  <div className="card" style={{ maxWidth: "500px", margin: "40px auto", textAlign: "center", padding: "36px" }}>
                    <div style={{ fontSize: "48px", marginBottom: "12px" }}>🎉</div>
                    <h2 style={{ fontSize: "20px", fontWeight: 700, marginBottom: "8px" }}>Session complete!</h2>
                    <p style={{ color: "var(--muted)", marginBottom: "24px" }}>
                      You reviewed {studyQueue.length} card{studyQueue.length !== 1 ? "s" : ""}
                    </p>
                    <div style={{ display: "grid", gridTemplateColumns: "repeat(4,1fr)", gap: "10px", marginBottom: "24px" }}>
                      {RATINGS.map(r => (
                        <div key={r.value} className="card" style={{ padding: "12px", textAlign: "center" }}>
                          <div style={{ fontSize: "20px" }}>{r.emoji}</div>
                          <div style={{ fontSize: "11px", color: "var(--muted)", marginTop: "4px" }}>{r.label}</div>
                          <div style={{ fontSize: "20px", fontWeight: 700 }}>
                            {studyScores[r.label.toLowerCase() as keyof typeof studyScores]}
                          </div>
                        </div>
                      ))}
                    </div>
                    <div style={{ display: "flex", gap: "10px", justifyContent: "center" }}>
                      <button className="btn btn-primary" onClick={() => startStudy(allCards)}>Study again</button>
                      <button className="btn btn-ghost"   onClick={() => setTab("browse")}>Browse cards</button>
                    </div>
                  </div>
                ) : currentStudyCard ? (
                  <>
                    {/* Progress bar */}
                    <div className="study-header">
                      <div className="study-progress-wrap" style={{ flex: 1 }}>
                        <div className="study-progress-label">
                          Card {studyIndex + 1} of {studyQueue.length}
                        </div>
                        <div className="study-progress-bar">
                          <div
                            className="study-progress-fill"
                            style={{ width: `${((studyIndex + 1) / studyQueue.length) * 100}%` }}
                          />
                        </div>
                      </div>
                      <button
                        className="btn-icon btn-sm"
                        title="Restart"
                        onClick={() => startStudy(allCards)}
                        style={{ fontSize: "13px" }}
                      >↺</button>
                    </div>

                    <div className="study-card-wrap">
                      <div className="study-question-box">
                        <div className="study-topic-tag">
                          <span className={`tag tag-${currentStudyCard.difficulty === "easy" ? "teal" : currentStudyCard.difficulty === "hard" ? "rose" : "amber"}`}>
                            {currentStudyCard.difficulty || "medium"}
                          </span>
                          {currentStudyCard.repetitions > 0 && (
                            <span style={{ fontSize: "11px", color: "var(--muted)", marginLeft: "8px" }}>
                              reviewed {currentStudyCard.repetitions}×
                            </span>
                          )}
                        </div>
                        <div className="study-question">{currentStudyCard.question}</div>
                      </div>

                      {!studyRevealed ? (
                        <div className="study-answer-area">
                          <label className="label" style={{ marginBottom: "8px" }}>
                            Your answer <span style={{ color: "var(--dim)", fontWeight: 400 }}>(optional)</span>
                          </label>
                          <textarea
                            className="study-answer-input"
                            placeholder="Type your answer before revealing..."
                            rows={4}
                            value={studyAnswer}
                            onChange={e => setStudyAnswer(e.target.value)}
                          />
                          <div style={{ display: "flex", justifyContent: "flex-end", marginTop: "10px", gap: "10px" }}>
                            <button className="btn btn-ghost btn-sm" onClick={() => handleRate(0)}>Skip (Again)</button>
                            <button className="btn btn-primary" onClick={() => setStudyRevealed(true)}>Reveal Answer →</button>
                          </div>
                        </div>
                      ) : (
                        <>
                          <div className="study-reveal-panel show">
                            <div className="reveal-label">✓ Correct Answer</div>
                            <div className="reveal-answer">{currentStudyCard.answer}</div>
                          </div>

                          {studyAnswer && (
                            <div className="study-compare show">
                              <div className="compare-row">
                                <div className="compare-box compare-yours">
                                  <div className="compare-label">Your answer</div>
                                  <div className="compare-text">{studyAnswer}</div>
                                </div>
                                <div className="compare-box compare-correct">
                                  <div className="compare-label">Correct answer</div>
                                  <div className="compare-text">{currentStudyCard.answer}</div>
                                </div>
                              </div>
                            </div>
                          )}

                          {/* SM-2 rating buttons */}
                          <div className="rating-row show">
                            {RATINGS.map(r => (
                              <button
                                key={r.value}
                                className={`rating-btn ${r.cls}`}
                                onClick={() => handleRate(r.value)}
                                disabled={reviewMutation.isPending}
                              >
                                <span className="r-emoji">{r.emoji}</span>
                                <span className="r-label">{r.label}</span>
                                <span className="r-sub">{r.sub}</span>
                              </button>
                            ))}
                          </div>
                        </>
                      )}
                    </div>
                  </>
                ) : null}
              </div>
            )}

            {/* ═══════════════════════════════════════════
                QUIZ TAB  (multiple choice)
            ═══════════════════════════════════════════ */}
            {tab === "quiz" && (
              <div style={{ maxWidth: "600px", margin: "0 auto" }}>
                {quizDone ? (
                  <div className="card" style={{ textAlign: "center", padding: "36px", marginTop: "30px" }}>
                    <div style={{ fontSize: "48px", marginBottom: "12px" }}>
                      {quizCorrect / quizQueue.length >= 0.8 ? "🏆" : quizCorrect / quizQueue.length >= 0.5 ? "👍" : "📚"}
                    </div>
                    <h2 style={{ fontSize: "22px", fontWeight: 700, marginBottom: "8px" }}>Quiz complete!</h2>
                    <p style={{ color: "var(--muted)", fontSize: "15px", marginBottom: "6px" }}>
                      You got <strong>{quizCorrect}</strong> out of <strong>{quizQueue.length}</strong> correct
                    </p>
                    <div style={{
                      fontSize: "28px", fontWeight: 800, color: "var(--amber)",
                      margin: "16px 0 24px",
                    }}>
                      {Math.round((quizCorrect / quizQueue.length) * 100)}%
                    </div>
                    {/* Score bar */}
                    <div style={{ background: "var(--border)", borderRadius: "99px", height: "10px", marginBottom: "28px" }}>
                      <div style={{
                        width: `${(quizCorrect / quizQueue.length) * 100}%`,
                        height: "100%", borderRadius: "99px",
                        background: quizCorrect / quizQueue.length >= 0.8
                          ? "var(--teal)" : quizCorrect / quizQueue.length >= 0.5
                          ? "var(--amber)" : "var(--rose)",
                        transition: "width 0.6s ease",
                      }} />
                    </div>
                    <div style={{ display: "flex", gap: "10px", justifyContent: "center" }}>
                      <button className="btn btn-primary" onClick={() => startQuiz(allCards)}>Retake quiz</button>
                      <button className="btn btn-ghost"   onClick={() => setTab("browse")}>Browse cards</button>
                    </div>
                  </div>
                ) : currentQuizCard ? (
                  <div style={{ marginTop: "10px" }}>
                    {/* Progress */}
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "16px" }}>
                      <div style={{ fontSize: "13px", color: "var(--muted)" }}>
                        Question {quizIndex + 1} / {quizQueue.length}
                      </div>
                      <div style={{ fontSize: "13px", color: "var(--teal)", fontWeight: 600 }}>
                        ✓ {quizCorrect} correct
                      </div>
                    </div>
                    <div style={{ background: "var(--border)", borderRadius: "99px", height: "4px", marginBottom: "20px" }}>
                      <div style={{
                        width: `${((quizIndex + 1) / quizQueue.length) * 100}%`,
                        height: "100%", borderRadius: "99px", background: "var(--amber)",
                      }} />
                    </div>

                    {/* Question */}
                    <div className="card" style={{ padding: "24px", marginBottom: "16px" }}>
                      <div style={{ fontSize: "11px", color: "var(--dim)", textTransform: "uppercase", letterSpacing: "1px", marginBottom: "10px" }}>
                        Question
                      </div>
                      <div style={{ fontSize: "17px", fontWeight: 600, lineHeight: 1.5 }}>
                        {currentQuizCard.question}
                      </div>
                    </div>

                    {/* Choices */}
                    <div style={{ display: "flex", flexDirection: "column", gap: "10px", marginBottom: "16px" }}>
                      {quizChoices.map((choice, i) => {
                        const isCorrect  = choice === currentQuizCard.answer
                        const isSelected = choice === quizSelected
                        let bg    = "var(--card)"
                        let border = "var(--border)"
                        if (quizSelected) {
                          if (isCorrect)             { bg = "rgba(45,212,191,0.15)"; border = "var(--teal)" }
                          else if (isSelected)       { bg = "rgba(251,113,133,0.15)"; border = "var(--rose)" }
                        }
                        return (
                          <button
                            key={i}
                            onClick={() => handleQuizAnswer(choice)}
                            disabled={!!quizSelected}
                            style={{
                              background: bg, border: `1.5px solid ${border}`,
                              borderRadius: "10px", padding: "14px 18px",
                              textAlign: "left", cursor: quizSelected ? "default" : "pointer",
                              fontSize: "14px", fontWeight: 500, transition: "all 0.15s",
                              display: "flex", alignItems: "center", gap: "10px",
                            }}
                          >
                            <span style={{
                              width: "24px", height: "24px", borderRadius: "50%",
                              background: "var(--border)", display: "flex", alignItems: "center",
                              justifyContent: "center", fontSize: "12px", fontWeight: 700, flexShrink: 0,
                            }}>
                              {String.fromCharCode(65 + i)}
                            </span>
                            {choice}
                            {quizSelected && isCorrect  && <span style={{ marginLeft: "auto", color: "var(--teal)" }}>✓</span>}
                            {quizSelected && isSelected && !isCorrect && <span style={{ marginLeft: "auto", color: "var(--rose)" }}>✗</span>}
                          </button>
                        )
                      })}
                    </div>

                    {quizSelected && (
                      <div style={{ display: "flex", justifyContent: "flex-end" }}>
                        <button className="btn btn-primary" onClick={nextQuizCard}>
                          {quizIndex < quizQueue.length - 1 ? "Next question →" : "See results"}
                        </button>
                      </div>
                    )}
                  </div>
                ) : null}
              </div>
            )}

            {/* ═══════════════════════════════════════════
                PROGRESS TAB
            ═══════════════════════════════════════════ */}
            {tab === "progress" && (
              <div style={{ maxWidth: "640px" }}>
                {statsLoading ? (
                  <div style={{ padding: "40px", textAlign: "center", color: "var(--muted)" }}>Loading stats...</div>
                ) : stats ? (
                  <>
                    {/* Top stat row */}
                    <div className="stats-grid" style={{ marginBottom: "20px" }}>
                      {[
                        { label: "Total Cards",  val: stats.total,     icon: "🃏", cls: "" },
                        { label: "Due Today",    val: stats.due_today, icon: "📅", cls: stats.due_today > 0 ? "tag-amber" : "" },
                        { label: "Mastered",     val: stats.mastered,  icon: "⭐", cls: "tag-teal" },
                        { label: "Learning",     val: stats.learning,  icon: "🔄", cls: "" },
                      ].map(s => (
                        <div key={s.label} className="stat-card">
                          <div className="stat-label">{s.icon} {s.label}</div>
                          <div className="stat-val">{s.val}</div>
                        </div>
                      ))}
                    </div>

                    {/* Mastery breakdown bar */}
                    <div className="card" style={{ padding: "22px", marginBottom: "16px" }}>
                      <div style={{ fontWeight: 600, fontSize: "14px", marginBottom: "14px" }}>Mastery breakdown</div>
                      {stats.total > 0 ? (
                        <>
                          <div style={{ display: "flex", height: "16px", borderRadius: "8px", overflow: "hidden", marginBottom: "12px" }}>
                            {[
                              { pct: (stats.mastered / stats.total) * 100, color: "var(--teal)"  },
                              { pct: (stats.learning / stats.total) * 100, color: "var(--amber)" },
                              { pct: (stats.new      / stats.total) * 100, color: "var(--border)"},
                            ].map((seg, i) => (
                              <div key={i} style={{ width: `${seg.pct}%`, background: seg.color, transition: "width 0.5s" }} />
                            ))}
                          </div>
                          <div style={{ display: "flex", gap: "16px", fontSize: "12px" }}>
                            <span style={{ color: "var(--teal)"  }}>⭐ Mastered: {stats.mastered}</span>
                            <span style={{ color: "var(--amber)" }}>🔄 Learning: {stats.learning}</span>
                            <span style={{ color: "var(--muted)" }}>🆕 New: {stats.new}</span>
                          </div>
                        </>
                      ) : (
                        <div style={{ color: "var(--muted)", fontSize: "13px" }}>Start studying to see your progress here.</div>
                      )}
                    </div>

                    {/* Call to action */}
                    {stats.due_today > 0 && (
                      <div className="card" style={{
                        padding: "18px 22px", display: "flex", alignItems: "center",
                        justifyContent: "space-between", gap: "12px",
                        border: "1.5px solid var(--amber)",
                      }}>
                        <div>
                          <div style={{ fontWeight: 600, fontSize: "14px" }}>
                            📅 {stats.due_today} card{stats.due_today !== 1 ? "s" : ""} due for review
                          </div>
                          <div style={{ fontSize: "12px", color: "var(--muted)", marginTop: "3px" }}>
                            Keep your streak going — review now!
                          </div>
                        </div>
                        <button className="btn btn-primary btn-sm" onClick={() => startStudy(dueCards)}>
                          Study now
                        </button>
                      </div>
                    )}
                  </>
                ) : (
                  <div style={{ color: "var(--muted)", padding: "40px", textAlign: "center" }}>
                    Could not load stats.
                  </div>
                )}
              </div>
            )}
          </>
        )}
      </div>
    </DashboardLayout>
  )
}
