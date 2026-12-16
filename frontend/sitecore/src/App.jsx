import { BrowserRouter, NavLink, Navigate, Route, Routes } from 'react-router-dom'
import AppShell, { NoAccess, useMe } from '../../shared/AppShell'
import { can } from '../../shared/auth'
import MapChangesPage from './pages/MapChangesPage'
import MapsPage from './pages/MapsPage'
import RobotModelsPage from './pages/RobotModelsPage'
import RobotsPage from './pages/RobotsPage'
import ScenariosPage from './pages/ScenariosPage'
import SiteFilesPage from './pages/SiteFilesPage'
import SimulatorPage from './pages/SimulatorPage'
import SiteHierarchyPage from './pages/SiteHierarchyPage'
import SitesPage from './pages/SitesPage'

// Site setup: sites, floors and stations; maps (S2); robots with their live state, and robot models (S3);
// the simulator (S4) and its scenarios; map changes robots have seen (S9).
// Zones and chargers join as their slices arrive.
const navCls = ({ isActive }) => `text-sm ${isActive ? 'text-primary font-medium' : 'text-muted hover:text-primary'}`

export default function App() {
  const { user, error } = useMe()
  if (error) return <p role="alert" className="p-6 text-danger">{error}</p>
  if (!user) return <p className="p-6 text-muted">Loading…</p>
  if (!user.apps.includes('site')) return <NoAccess app="site" />
  const nav = (
    <nav className="flex gap-4">
      <NavLink to="/sites" className={navCls}>Sites</NavLink>
      <NavLink to="/maps" className={navCls}>Maps</NavLink>
      <NavLink to="/site-files" className={navCls}>Site files</NavLink>
      <NavLink to="/map-changes" className={navCls}>Map changes</NavLink>
      <NavLink to="/robots" className={navCls}>Robots</NavLink>
      <NavLink to="/robot-models" className={navCls}>Robot models</NavLink>
      <NavLink to="/simulator" className={navCls}>Simulator</NavLink>
      <NavLink to="/scenarios" className={navCls}>Scenarios</NavLink>
    </nav>
  )
  return (
    <BrowserRouter basename="/site">
      <AppShell app="site" user={user} nav={nav}>
        <Routes>
          <Route path="/sites" element={<SiteHierarchyPage editable={can(user, 'site.sites')} canMap={can(user, 'site.maps')}
            canPublish={can(user, 'site.map_publish')} />} />
          {/* The page the hierarchy replaced, kept for now: not in the menu. */}
          <Route path="/sites-old" element={<SitesPage editable={can(user, 'site.sites')} />} />
          <Route path="/maps" element={<MapsPage canEdit={can(user, 'site.maps')} canPublish={can(user, 'site.map_publish')}
            canSimulate={can(user, 'site.simulations')} />} />
          <Route path="/map-changes" element={<MapChangesPage canPublish={can(user, 'site.map_publish')}
            canClear={can(user, 'site.maps') || can(user, 'operator.mission_control')} />} />
          <Route path="/robots" element={<RobotsPage canRegister={can(user, 'site.robots')} canSetStatus={can(user, 'operator.robot_status')} />} />
          <Route path="/robot-models" element={<RobotModelsPage editable={can(user, 'site.robot_models')} />} />
          <Route path="/site-files" element={<SiteFilesPage editable={can(user, 'site.sites')} />} />
          <Route path="/scenarios" element={<ScenariosPage editable={can(user, 'site.simulations')} />} />
          <Route path="/simulator" element={<SimulatorPage editable={can(user, 'site.simulations')} />} />
          <Route path="*" element={<Navigate to="/sites" replace />} />
        </Routes>
      </AppShell>
    </BrowserRouter>
  )
}
