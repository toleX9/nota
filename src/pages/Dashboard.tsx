import { Link } from "react-router-dom"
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
                        <span>{doc.size_bytes ? `${(doc.size_bytes / 1024 / 1024).toFixed(1)} MB` : 'Unknown size'}</span>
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
