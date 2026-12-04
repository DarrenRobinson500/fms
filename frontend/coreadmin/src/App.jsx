import { BrowserRouter, NavLink, Navigate, Route, Routes } from 'react-router-dom'
import AppShell, { NoAccess, useMe } from '../../shared/AppShell'
import AuditPage from './pages/AuditPage'
import FunctionsPage from './pages/FunctionsPage'
import PeoplePage from './pages/PeoplePage'

// People: who can sign in and what their functions let them do, as blue's CoreAdmin. The audit log is
// here too, for administrators.
const navCls = ({ isActive }) => `text-sm ${isActive ? 'text-primary font-medium' : 'text-muted hover:text-primary'}`

export default function App() {
  const { user, error } = useMe()
  if (error) return <p role="alert" className="p-6 text-danger">{error}</p>
  if (!user) return <p className="p-6 text-muted">Loading…</p>
  if (!user.apps.includes('people')) return <NoAccess app="people" />
  const nav = (
    <nav className="flex gap-4">
      <NavLink to="/people" className={navCls}>People</NavLink>
      <NavLink to="/functions" className={navCls}>Functions</NavLink>
      {user.is_admin && <NavLink to="/audit" className={navCls}>Audit log</NavLink>}
    </nav>
  )
  return (
    <BrowserRouter basename="/coreadmin">
      <AppShell app="people" user={user} nav={nav}>
        <Routes>
          <Route path="/people" element={<PeoplePage me={user} />} />
          <Route path="/functions" element={<FunctionsPage me={user} />} />
          {user.is_admin && <Route path="/audit" element={<AuditPage />} />}
          <Route path="*" element={<Navigate to="/people" replace />} />
        </Routes>
      </AppShell>
    </BrowserRouter>
  )
}
