import { useEffect, useState } from 'react'
import { BrowserRouter, NavLink, Navigate, Route, Routes, useLocation, useNavigate, useParams } from 'react-router-dom'
import AppShell, { ErrorText, NoAccess, useMe } from '../../shared/AppShell'
import { can } from '../../shared/auth'
import { documentByRef } from './api'
import DocumentPage from './pages/DocumentPage'
import DocumentsPage from './pages/DocumentsPage'

// Documents (docs/documents-build-plan.md): the list, and each document with its editor and comments.
// A link to a document names it by reference, /docs/ref/DOC-0001 (with #a=key for a line in it).
const navCls = ({ isActive }) => `text-sm ${isActive ? 'text-primary font-medium' : 'text-muted hover:text-primary'}`

// /ref/DOC-0001#a=key: the document's page, the line's key kept.
function RefPage() {
  const { ref } = useParams()
  const { hash } = useLocation()
  const navigate = useNavigate()
  const [error, setError] = useState('')
  useEffect(() => {
    documentByRef(ref).then(res => {
      if (res.ok) navigate(`/documents/${res.data.id}${hash}`, { replace: true })
      else setError(res.status === 404 ? `There is no document ${ref}.` : res.error)
    })
  }, [ref, hash, navigate])
  return error ? <ErrorText error={error} /> : <p className="text-sm text-muted">Opening {ref}…</p>
}

export default function App() {
  const { user, error } = useMe()
  if (error) return <p role="alert" className="p-6 text-danger">{error}</p>
  if (!user) return <p className="p-6 text-muted">Loading…</p>
  if (!user.apps.includes('docs')) return <NoAccess app="docs" />
  const nav = (
    <nav className="flex gap-4">
      <NavLink to="/documents" className={navCls}>Documents</NavLink>
    </nav>
  )
  return (
    <BrowserRouter basename="/docs">
      <AppShell app="docs" user={user} nav={nav}>
        <Routes>
          <Route path="/documents" element={<DocumentsPage canCreate={can(user, 'docs.documents')} />} />
          <Route path="/documents/:id" element={<DocumentPage me={user.id} />} />
          <Route path="/ref/:ref" element={<RefPage />} />
          <Route path="*" element={<Navigate to="/documents" replace />} />
        </Routes>
      </AppShell>
    </BrowserRouter>
  )
}
