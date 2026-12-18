import { BrowserRouter, NavLink, Navigate, Route, Routes, useLocation } from 'react-router-dom'
import AppShell, { NoAccess, useMe } from '../../shared/AppShell'
import { can } from '../../shared/auth'
import RobotModelsPage from './pages/RobotModelsPage'
import SimulationPage from './pages/SimulationPage'
import SiteHierarchyPage from './pages/SiteHierarchyPage'
import SitesPage from './pages/SitesPage'

// Site setup. The Sites page holds sites, floors and stations, each floor's maps (S2), each site's file and robots
// (S3), and the map changes robots have seen (S9). Robot models (S3) have a page; Simulation (S4) has three views,
// Definition, Run and Results.
const navCls = ({ isActive }) => `text-sm ${isActive ? 'text-primary font-medium' : 'text-muted hover:text-primary'}`

// The pages Simulation replaced: their addresses (and ?name=) still work.
function MovedTo({ to }) {
  const { search } = useLocation()
  return <Navigate to={to + search} replace />
}
export default function App() {
  const { user, error } = useMe()
  if (error) return <p role="alert" className="p-6 text-danger">{error}</p>
  if (!user) return <p className="p-6 text-muted">Loading…</p>
  if (!user.apps.includes('site')) return <NoAccess app="site" />
  const nav = (
    <nav className="flex gap-4">
      <NavLink to="/sites" className={navCls}>Sites</NavLink>
      <NavLink to="/robot-models" className={navCls}>Robot models</NavLink>
      <NavLink to="/simulation" className={navCls}>Simulation</NavLink>
    </nav>
  )
  return (
    <BrowserRouter basename="/site">
      <AppShell app="site" user={user} nav={nav}>
        <Routes>
          <Route path="/sites" element={<SiteHierarchyPage editable={can(user, 'site.sites')} canMap={can(user, 'site.maps')}
            canPublish={can(user, 'site.map_publish')} canClear={can(user, 'site.maps') || can(user, 'operator.mission_control')}
            canSimulate={can(user, 'site.simulations')} canSetStatus={can(user, 'operator.robot_status')}
            canRegister={can(user, 'site.robots')} />} />
          {/* The page the hierarchy replaced, kept for now: not in the menu. */}
          <Route path="/sites-old" element={<SitesPage editable={can(user, 'site.sites')} />} />
          <Route path="/robot-models" element={<RobotModelsPage editable={can(user, 'site.robot_models')} />} />
          <Route path="/simulation/:view?" element={<SimulationPage editable={can(user, 'site.simulations')} />} />
          <Route path="/scenarios" element={<MovedTo to="/simulation/definition" />} />
          <Route path="/simulator" element={<MovedTo to="/simulation/results" />} />
          <Route path="*" element={<Navigate to="/sites" replace />} />
        </Routes>
      </AppShell>
    </BrowserRouter>
  )
}
