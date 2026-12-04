import { useEffect, useState } from 'react'
import { BrowserRouter, NavLink, Navigate, Route, Routes } from 'react-router-dom'
import AppShell, { NoAccess, useMe } from '../../shared/AppShell'
import { can } from '../../shared/auth'
import { getFloors } from './api'
import { StopBanner, StopButton, useFleetStatus } from './components/FleetStop'
import AlertsPage from './pages/AlertsPage'
import MapPage, { FLOOR_KEY } from './pages/MapPage'
import MissionsPage from './pages/MissionsPage'
import RobotsPage from './pages/RobotsPage'

// The operator screen (S7): the live map, missions, robots and alerts; the fleet stop on every page.
const navCls = ({ isActive }) => `text-sm ${isActive ? 'text-primary font-medium' : 'text-muted hover:text-primary'}`

function Operator({ user }) {
  const [floors, setFloors] = useState([])
  const [floorId, setFloorId] = useState(() => Number(localStorage.getItem(FLOOR_KEY)) || null)
  const [status, reloadStatus] = useFleetStatus()
  useEffect(() => {
    getFloors().then(res => {
      if (!res.ok || !Array.isArray(res.data)) return
      setFloors(res.data)
      setFloorId(current => (res.data.some(f => f.id === current) ? current : res.data[0]?.id ?? null))
    })
  }, [])
  const chooseFloor = (id) => {
    localStorage.setItem(FLOOR_KEY, String(id))
    setFloorId(id)
  }
  const canStop = can(user, 'operator.fleet_stop')
  const canResume = can(user, 'operator.fleet_resume')
  const alertsLabel = status.alerts_open ? `Alerts (${status.alerts_open})` : 'Alerts'
  const nav = (
    <nav className="flex items-center gap-4">
      <NavLink to="/map" className={navCls}>Map</NavLink>
      <NavLink to="/missions" className={navCls}>Missions</NavLink>
      <NavLink to="/robots" className={navCls}>Robots</NavLink>
      <NavLink to="/alerts" className={navCls}>
        <span className={status.alerts_critical ? 'text-danger font-medium' : ''}>{alertsLabel}</span>
      </NavLink>
      {canStop && <StopButton onStopped={reloadStatus} />}
    </nav>
  )
  return (
    <AppShell app="operator" user={user} nav={nav}>
      <StopBanner status={status} floors={floors} canResume={canResume} onChange={reloadStatus} />
      <Routes>
        <Route path="/map" element={<MapPage floors={floors} floorId={floorId} onFloor={chooseFloor} />} />
        <Route path="/missions" element={<MissionsPage floorId={floorId} canAsk={can(user, 'operator.missions')} />} />
        <Route path="/robots" element={<RobotsPage status={status} canResume={canResume} onChange={reloadStatus} />} />
        <Route path="/alerts" element={<AlertsPage onChange={reloadStatus} />} />
        <Route path="*" element={<Navigate to="/map" replace />} />
      </Routes>
    </AppShell>
  )
}

export default function App() {
  const { user, error } = useMe()
  if (error) return <p role="alert" className="p-6 text-danger">{error}</p>
  if (!user) return <p className="p-6 text-muted">Loading…</p>
  if (!user.apps.includes('operator')) return <NoAccess app="operator" />
  return (
    <BrowserRouter basename="/operator">
      <Operator user={user} />
    </BrowserRouter>
  )
}
