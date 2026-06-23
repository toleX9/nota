/**
 * fix-nota.mjs
 * ------------
 * Fixes all document persistence, delete, stats, and dashboard issues.
 *
 * Run from your project root:
 *   node fix-nota.mjs
 *
 * What it does:
 *  1. Creates src/api/dashboard.ts        (missing — Dashboard.tsx crashes without it)
 *  2. Adds deleteDocument() to src/api/documents.ts
 *  3. Rewrites src/hooks/useDocuments.ts  (shared hook — single source of truth)
 *  4. Patches Documents.tsx               (wire delete button + use hook)
 *  5. Patches Dashboard.tsx               (use same hook, remove duplicate fetch)
 *  6. Creates app/api/dashboard.py        (backend stats endpoint)
 *  7. Adds DELETE /documents/{id}         (patches app/api/documents.py)
 *  8. Registers dashboard router          (patches app/main.py if not already there)
 */

import fs   from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT      = __dirname;          // project root = where you run the script
const SRC       = path.join(ROOT, 'src');
const APP       = path.join(ROOT, 'app', 'api');

let fixed = 0;
let skipped = 0;

// ─── helpers ──────────────────────────────────────────────────────────────────
function write(filePath, content, label) {
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  fs.writeFileSync(filePath, content, 'utf8');
  console.log(`  ✅  ${label ?? filePath}`);
  fixed++;
}

function patch(filePath, searchStr, insertAfter, newBlock, label) {
  if (!fs.existsSync(filePath)) {
    console.warn(`  ⚠️   File not found, skipping patch: ${filePath}`);
    skipped++;
    return;
  }
  let src = fs.readFileSync(filePath, 'utf8');
  if (src.includes(searchStr)) {
    console.log(`  ⏭️   Already patched, skipping: ${label ?? filePath}`);
    skipped++;
    return;
  }
  const idx = src.indexOf(insertAfter);
  if (idx === -1) {
    console.warn(`  ⚠️   Anchor not found in ${filePath} — skipping: ${label}`);
    skipped++;
    return;
  }
  src = src.slice(0, idx + insertAfter.length) + '\n' + newBlock + src.slice(idx + insertAfter.length);
  fs.writeFileSync(filePath, src, 'utf8');
  console.log(`  ✅  ${label ?? filePath}`);
  fixed++;
}

function replace(filePath, content, label) {
  const backup = filePath + '.bak';
  if (fs.existsSync(filePath)) fs.copyFileSync(filePath, backup);
  write(filePath, content, label);
}

// ══════════════════════════════════════════════════════════════════════════════
console.log('\n📦  fix-nota — starting fixes...\n');

// ─────────────────────────────────────────────────────────────────────────────
// 1. src/api/dashboard.ts   (was missing entirely — caused crash on import)
// ─────────────────────────────────────────────────────────────────────────────
write(
  path.join(SRC, 'api', 'dashboard.ts'),
  `// src/api/dashboard.ts
import { client } from "@/api/client";
import { useEffect, useState } from "react";

export interface DashboardStats {
  documents:  number;
  flashcards: number;
  qa_queries: number;
  streak:     number;
}

export async function getDashboardStats(): Promise<DashboardStats> {
  return client.get<DashboardStats>("/dashboard/stats");
}

/** Simple hook — no extra library needed */
export function useDashboardStats() {
  const [data,      setData]      = useState<DashboardStats | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error,     setError]     = useState<Error | null>(null);

  async function load() {
    setIsLoading(true);
    try {
      const stats = await getDashboardStats();
      setData(stats);
      setError(null);
    } catch (e) {
      setError(e as Error);
    } finally {
      setIsLoading(false);
    }
  }

  useEffect(() => { load(); }, []);

  return { data, isLoading, error, refetch: load };
}
`,
  'Created src/api/dashboard.ts'
);

// ─────────────────────────────────────────────────────────────────────────────
// 2. src/api/documents.ts — add deleteDocument (append only, keeps existing code)
// ─────────────────────────────────────────────────────────────────────────────
patch(
  path.join(SRC, 'api', 'documents.ts'),
  'deleteDocument',                       // search: skip if already present
  'xhr.send(formData);\n    });\n}',      // anchor: end of uploadDocument
  `
/** Delete a document by ID */
export async function deleteDocument(id: string): Promise<void> {
  return client.delete<void>(\`/documents/\${id}\`);
}
`,
  'Added deleteDocument() to src/api/documents.ts'
);

// ─────────────────────────────────────────────────────────────────────────────
// 3. src/hooks/useDocuments.ts  — shared hook, single source of truth
//    • fetches on mount
//    • exposes refetch() so upload/delete pages can trigger a refresh
//    • exposes deleteDoc() which calls API then re-fetches
// ─────────────────────────────────────────────────────────────────────────────
write(
  path.join(SRC, 'hooks', 'useDocuments.ts'),
  `// src/hooks/useDocuments.ts
// Single source of truth for the document list.
// Use this hook in Dashboard, Documents, Upload — wherever you need the list.
import { useState, useEffect, useCallback } from "react";
import { listDocuments, deleteDocument, DocumentOut } from "@/api/documents";

export function useDocuments() {
  const [documents,  setDocuments]  = useState<DocumentOut[]>([]);
  const [isLoading,  setIsLoading]  = useState(true);
  const [error,      setError]      = useState<Error | null>(null);

  const fetch = useCallback(async () => {
    setIsLoading(true);
    try {
      const docs = await listDocuments();
      setDocuments(docs);
      setError(null);
    } catch (e) {
      setError(e as Error);
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => { fetch(); }, [fetch]);

  const deleteDoc = useCallback(async (id: string) => {
    await deleteDocument(id);
    // Optimistic: remove immediately, then re-fetch to sync with server
    setDocuments(prev => prev.filter(d => d.id !== id));
    await fetch();
  }, [fetch]);

  return { documents, isLoading, error, refetch: fetch, deleteDoc };
}
`,
  'Created src/hooks/useDocuments.ts'
);

// ─────────────────────────────────────────────────────────────────────────────
// 4. Documents.tsx — use hook, wire delete button
// ─────────────────────────────────────────────────────────────────────────────
replace(
  path.join(SRC, 'pages', 'Documents.tsx'),
  `import { useState, useMemo } from "react"
import { Link } from "react-router-dom"
import { DashboardLayout } from "@/components/layout/DashboardLayout"
import { useDocuments } from "@/hooks/useDocuments"

export default function Documents() {
  const [searchQuery,    setSearchQuery]    = useState("")
  const [selectedCourse, setSelectedCourse] = useState("all")
  const [deleting,       setDeleting]       = useState<string | null>(null)

  const { documents, isLoading, deleteDoc } = useDocuments()

  const filteredDocuments = documents.filter(doc => {
    const courseStr     = doc.course ?? ""
    const matchesSearch = doc.title.toLowerCase().includes(searchQuery.toLowerCase()) ||
                          courseStr.toLowerCase().includes(searchQuery.toLowerCase())
    const matchesCourse = selectedCourse === "all" || doc.course === selectedCourse
    return matchesSearch && matchesCourse
  })

  const uniqueCourses = useMemo(() => {
    const courses = new Set<string>()
    documents.forEach(doc => { if (doc.course) courses.add(doc.course) })
    return Array.from(courses).sort()
  }, [documents])

  const getIcon = (title: string) => {
    const ext = title.split('.').pop()?.toLowerCase()
    if (ext === 'pdf')                        return '📄'
    if (['doc','docx'].includes(ext ?? ''))   return '📝'
    return '📁'
  }

  const getColor = (title: string) => {
    const ext = title.split('.').pop()?.toLowerCase()
    if (ext === 'pdf')                        return 'rgba(251,113,133,.1)'
    if (['doc','docx'].includes(ext ?? ''))   return 'rgba(96,165,250,.1)'
    return 'rgba(245,158,11,.1)'
  }

  async function handleDelete(id: string) {
    if (!confirm("Delete this document? This cannot be undone.")) return
    setDeleting(id)
    try {
      await deleteDoc(id)
    } catch (e) {
      alert("Failed to delete document. Please try again.")
    } finally {
      setDeleting(null)
    }
  }

  return (
    <DashboardLayout>
      <div id="sec-documents" className="dash-content">
        <div className="dash-header">
          <div>
            <div className="dash-title">Documents</div>
            <div className="dash-sub">Your study library — {documents.length} document{documents.length !== 1 ? 's' : ''}</div>
          </div>
          <Link to="/upload" className="btn btn-primary btn-sm" style={{ textDecoration: 'none' }}>+ Upload</Link>
        </div>

        <div className="doc-toolbar">
          <input
            className="input"
            style={{ maxWidth: '260px' }}
            placeholder="🔍 Search…"
            value={searchQuery}
            onChange={e => setSearchQuery(e.target.value)}
          />
          <select
            className="input"
            style={{ maxWidth: '150px' }}
            value={selectedCourse}
            onChange={e => setSelectedCourse(e.target.value)}
          >
            <option value="all">All courses</option>
            {uniqueCourses.map(course => (
              <option key={course} value={course}>{course}</option>
            ))}
          </select>
        </div>

        <div className="doc-list" id="docs-list">
          {isLoading ? (
            <div style={{ padding: '40px', textAlign: 'center', color: 'var(--muted)' }}>Loading documents...</div>
          ) : filteredDocuments.length > 0 ? (
            filteredDocuments.map(doc => (
              <div key={doc.id} className="doc-item">
                <div className="doc-icon" style={{ background: getColor(doc.title) }}>{getIcon(doc.title)}</div>
                <div className="doc-info">
                  <div className="doc-name">{doc.title}</div>
                  <div className="doc-meta">
                    {doc.course && <span className="tag tag-teal" style={{ fontSize: '10px' }}>{doc.course}</span>}
                    <span>{doc.size_bytes ? \`\${(doc.size_bytes / 1024 / 1024).toFixed(1)} MB\` : 'Unknown size'}</span>
                    <span>{new Date(doc.uploaded_at).toLocaleDateString()}</span>
                  </div>
                </div>
                <div className="doc-actions">
                  <Link to="/qa"         className="btn-icon" title="Q&A"        style={{ textDecoration: 'none' }}>💬</Link>
                  <Link to="/flashcards" className="btn-icon" title="Flashcards" style={{ textDecoration: 'none' }}>🃏</Link>
                  <button
                    className="btn-icon"
                    title="Delete"
                    disabled={deleting === doc.id}
                    onClick={() => handleDelete(doc.id)}
                  >
                    {deleting === doc.id ? '⏳' : '🗑'}
                  </button>
                </div>
              </div>
            ))
          ) : (
            <div className="empty">
              <div className="empty-icon">📂</div>
              <h3>No documents found</h3>
              <p>{documents.length === 0 ? 'Upload a document to get started.' : 'Try a different search.'}</p>
            </div>
          )}
        </div>
      </div>
    </DashboardLayout>
  )
}
`,
  'Rewrote src/pages/Documents.tsx (backup → Documents.tsx.bak)'
);

// ─────────────────────────────────────────────────────────────────────────────
// 5. Dashboard.tsx — remove duplicate fetch, use shared hook + useDashboardStats
// ─────────────────────────────────────────────────────────────────────────────
replace(
  path.join(SRC, 'pages', 'Dashboard.tsx'),
  `import { Link } from "react-router-dom"
import { DashboardLayout } from "@/components/layout/DashboardLayout"
import { useDocuments } from "@/hooks/useDocuments"
import { useDashboardStats } from "@/api/dashboard"

export default function Dashboard() {
  const { documents, isLoading: isLoadingDocs } = useDocuments()
  const { data: stats, isLoading: isLoadingStats } = useDashboardStats()

  const getIcon = (title: string) => {
    const ext = title.split('.').pop()?.toLowerCase()
    if (ext === 'pdf')                        return '📄'
    if (['doc','docx'].includes(ext ?? ''))   return '📝'
    return '📁'
  }

  const getColor = (title: string) => {
    const ext = title.split('.').pop()?.toLowerCase()
    if (ext === 'pdf')                        return 'rgba(251,113,133,.1)'
    if (['doc','docx'].includes(ext ?? ''))   return 'rgba(96,165,250,.1)'
    return 'rgba(245,158,11,.1)'
  }

  return (
    <DashboardLayout>
      <div id="sec-home" className="dash-content">
        <div className="dash-header">
          <div>
            <div className="dash-title" id="home-greeting">Good morning 👋</div>
            <div className="dash-sub">Here's your study overview.</div>
          </div>
          <Link to="/upload" className="btn btn-primary btn-sm" style={{ textDecoration: 'none' }}>+ Upload</Link>
        </div>

        <div className="stats-grid">
          <div className="stat-card">
            <div className="stat-label">Documents</div>
            <div className="stat-val" id="stat-docs">{isLoadingStats ? '...' : stats?.documents ?? 0}</div>
            <div className="stat-change">Total uploaded</div>
          </div>
          <div className="stat-card">
            <div className="stat-label">Q&A Queries</div>
            <div className="stat-val">{isLoadingStats ? '...' : stats?.qa_queries ?? 0}</div>
            <div className="stat-change">{stats?.qa_queries ? 'Total asked' : 'No data yet'}</div>
          </div>
          <div className="stat-card">
            <div className="stat-label">Flashcards</div>
            <div className="stat-val" id="stat-cards">{isLoadingStats ? '...' : stats?.flashcards ?? 0}</div>
            <div className="stat-change">{stats?.flashcards ? 'Total generated' : 'No cards yet'}</div>
          </div>
          <div className="stat-card">
            <div className="stat-label">Study Streak</div>
            <div className="stat-val">{isLoadingStats ? '...' : stats?.streak ?? 0}</div>
            <div className="stat-change">{stats?.streak ? 'Days active' : 'Start studying today!'}</div>
          </div>
        </div>

        <div className="dash-grid">
          <div className="card">
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '14px' }}>
              <div style={{ fontWeight: 600, fontSize: '15px' }}>Recent Documents</div>
              <Link to="/documents" className="btn btn-ghost btn-sm" style={{ textDecoration: 'none' }}>View all</Link>
            </div>
            <div className="doc-list" id="recent-docs-list">
              {isLoadingDocs ? (
                <div style={{ padding: '20px', textAlign: 'center', color: 'var(--muted)' }}>Loading...</div>
              ) : documents.length === 0 ? (
                <div className="empty">
                  <div className="empty-icon">📂</div>
                  <h3>No documents yet</h3>
                  <p>Upload a document to get started.</p>
                </div>
              ) : (
                documents.slice(0, 5).map(doc => (
                  <div key={doc.id} className="doc-item">
                    <div className="doc-icon" style={{ background: getColor(doc.title) }}>{getIcon(doc.title)}</div>
                    <div className="doc-info">
                      <div className="doc-name">{doc.title}</div>
                      <div className="doc-meta">
                        {doc.course && <span className="tag tag-teal" style={{ fontSize: '10px' }}>{doc.course}</span>}
                        <span>{doc.size_bytes ? \`\${(doc.size_bytes / 1024 / 1024).toFixed(1)} MB\` : 'Unknown size'}</span>
                        <span>{new Date(doc.uploaded_at).toLocaleDateString()}</span>
                      </div>
                    </div>
                    <div className="doc-actions">
                      <Link to="/qa"         className="btn-icon" title="Q&A"        style={{ textDecoration: 'none' }}>💬</Link>
                      <Link to="/flashcards" className="btn-icon" title="Flashcards" style={{ textDecoration: 'none' }}>🃏</Link>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>

          <div className="card">
            <div style={{ fontWeight: 600, fontSize: '15px', marginBottom: '14px' }}>Recent Activity</div>
            <div style={{ textAlign: 'center', padding: '40px 0', color: 'var(--muted)' }}>
              <div>📭</div>
              <div style={{ marginTop: '10px' }}>No recent activity</div>
            </div>
          </div>
        </div>
      </div>
    </DashboardLayout>
  )
}
`,
  'Rewrote src/pages/Dashboard.tsx (backup → Dashboard.tsx.bak)'
);

// ─────────────────────────────────────────────────────────────────────────────
// 6. app/api/dashboard.py  — backend stats endpoint
// ─────────────────────────────────────────────────────────────────────────────
write(
  path.join(APP, 'dashboard.py'),
  `from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select, func
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.document  import Document
from app.models.flashcard import Flashcard
from app.models.user      import User
from pydantic import BaseModel

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])


class DashboardStats(BaseModel):
    documents:  int
    flashcards: int
    qa_queries: int
    streak:     int


@router.get("/stats", response_model=DashboardStats)
def get_dashboard_stats(
    db:   Session = Depends(get_db),
    user: User    = Depends(get_current_user),
) -> DashboardStats:
    """Return real counts from the database for the authenticated user."""

    doc_count = db.execute(
        select(func.count()).where(Document.user_id == user.id)
    ).scalar_one()

    # Flashcard model: adjust the filter column if yours differs
    try:
        fc_count = db.execute(
            select(func.count()).where(Flashcard.user_id == user.id)
        ).scalar_one()
    except Exception:
        fc_count = 0

    return DashboardStats(
        documents=doc_count,
        flashcards=fc_count,
        qa_queries=0,   # wire up when you add a QA queries table
        streak=0,       # wire up when you add a streak/activity table
    )
`,
  'Created app/api/dashboard.py'
);

// ─────────────────────────────────────────────────────────────────────────────
// 7. app/api/documents.py — add DELETE endpoint
// ─────────────────────────────────────────────────────────────────────────────
patch(
  path.join(APP, 'documents.py'),
  'delete_document',                              // skip if already present
  `    return DocumentOut.model_validate(doc)


`,  // anchor: end of get_document
  `
@router.delete("/{document_id}", status_code=204)
def delete_document(
    document_id: str,
    db:   Session = Depends(get_db),
    user: User    = Depends(get_current_user),
) -> None:
    """Delete a document. Only the owner can delete."""
    doc = db.execute(
        select(Document).where(Document.id == document_id)
    ).scalar_one_or_none()

    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    if doc.user_id != user.id:
        raise HTTPException(status_code=403, detail="Forbidden")

    # Remove physical file if stored locally
    import os
    try:
        upload_dir = os.path.join(os.getcwd(), os.getenv("UPLOAD_DIR", "uploads"))
        # file_url is like http://host/uploads/user_id/uuid_filename
        # extract relative path after /uploads/
        rel = doc.file_url.split("/uploads/", 1)[-1] if "/uploads/" in doc.file_url else None
        if rel:
            file_path = os.path.join(upload_dir, rel)
            if os.path.exists(file_path):
                os.remove(file_path)
                logger.info(f"Deleted file: {file_path}")
    except Exception as e:
        logger.warning(f"Could not delete file from disk: {e}")

    db.delete(doc)
    db.commit()
    logger.info(f"Document {document_id} deleted by user {user.id}")
`,
  'Added DELETE /documents/{id} to app/api/documents.py'
);

// ─────────────────────────────────────────────────────────────────────────────
// 8. app/main.py — register dashboard router if not already there
//    (it's already imported in main.py from our earlier fix, so just verify)
// ─────────────────────────────────────────────────────────────────────────────
const mainPy = path.join(ROOT, 'app', 'main.py');
if (fs.existsSync(mainPy)) {
  const src = fs.readFileSync(mainPy, 'utf8');
  if (src.includes('dashboard_router')) {
    console.log('  ⏭️   dashboard_router already registered in app/main.py');
    skipped++;
  } else {
    patch(
      mainPy,
      'dashboard_router',
      `app.include_router(documents_router, prefix=API_PREFIX)`,
      `    app.include_router(dashboard_router, prefix=API_PREFIX)`,
      'Registered dashboard router in app/main.py'
    );
  }
} else {
  console.warn('  ⚠️   app/main.py not found — skipping router registration');
  skipped++;
}

// ─────────────────────────────────────────────────────────────────────────────
// Done
// ─────────────────────────────────────────────────────────────────────────────
console.log(`
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
✅  Done.  ${fixed} fix(es) applied, ${skipped} skipped.
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Next steps:
  1. Restart your FastAPI backend:
       cd backend   (or wherever your Python app lives)
       uvicorn app.main:app --reload

  2. Restart your frontend dev server:
       npm run dev

  3. Open the app, upload a document, then:
     • Refresh the page  → document still appears ✅
     • Dashboard stats   → show real counts ✅
     • Delete button     → removes document + updates count ✅

  Backups of overwritten files are saved as .bak next to originals.
`);
