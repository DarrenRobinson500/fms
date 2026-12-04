import { BrowserRouter, Route, Routes } from 'react-router-dom'
import AppShell, { NoAccess, useMe } from '../../shared/AppShell'
import { can } from '../../shared/auth'
import SitesPage from './pages/SitesPage'

// Site setup: sites, floors and stations now; maps, zones and chargers join as their slices arrive (S2).
export default function App() {
  const { user, error } = useMe()
  if (error) return <p role="alert" className="p-6 text-danger">{error}</p>
  if (!user) return <p className="p-6 text-muted">Loading…</p>
  if (!user.apps.includes('site')) return <NoAccess app="site" />
  return (
    <BrowserRouter basename="/site">
      <AppShell app="site" user={user}>
        <Routes>
          <Route path="*" element={<SitesPage editable={can(user, 'site.sites')} />} />
        </Routes>
      </AppShell>
    </BrowserRouter>
  )
}
