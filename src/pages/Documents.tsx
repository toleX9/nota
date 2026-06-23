import { useState, useMemo } from "react"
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
                    <span>{doc.size_bytes ? `${(doc.size_bytes / 1024 / 1024).toFixed(1)} MB` : 'Unknown size'}</span>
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
