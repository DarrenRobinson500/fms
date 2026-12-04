import { BrowserRouter, Route, Routes } from 'react-router-dom'
import AppShell, { NoAccess, useMe } from '../../shared/AppShell'

// The operator screen. The live map, missions, robots and alerts arrive with their slices (S5 to S7).
function Home() {
  return (
    <div className="bg-surface border border-border rounded-lg p-6 text-sm text-muted max-w-xl">
      The live map, missions and robots will appear here.
    </div>
  )
}

export default function App() {
  const { user, error } = useMe()
  if (error) return <p role="alert" className="p-6 text-danger">{error}</p>
  if (!user) return <p className="p-6 text-muted">Loading…</p>
  if (!user.apps.includes('operator')) return <NoAccess app="operator" />
  return (
    <BrowserRouter basename="/operator">
      <AppShell app="operator" user={user}>
        <Routes>
          <Route path="*" element={<Home />} />
        </Routes>
      </AppShell>
    </BrowserRouter>
  )
}
