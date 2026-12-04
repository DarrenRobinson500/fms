import { useEffect, useMemo, useState } from 'react'
import { ErrorText, inputCls } from '../../../shared/AppShell'
import { getCurrentMap, getGraph } from '../api'
import LiveMap from '../components/LiveMap'
import { TONE_CLS, robotState, useFleetFeed } from '../useFleetFeed'

// The live map (build spec S7): one floor at a time, updated over the WebSocket feed. Beside it the floor's
// robots with what each is doing, its battery and mission, and whom it is waiting for; and the open alerts.

export const FLOOR_KEY = 'fleet_floor'

function useFloorMap(floorId) {
  const [map, setMap] = useState({ version: null, graph: null, error: '' })
  useEffect(() => {
    if (!floorId) return undefined
    let live = true
    setMap({ version: null, graph: null, error: '' })
    getCurrentMap(floorId).then(async (res) => {
      if (!live) return
      if (!res.ok) return setMap({ version: null, graph: null, error: res.error })
      const graph = await getGraph(res.data.version.id)
      if (live) setMap({ version: res.data.version, graph: graph.ok ? graph.data : null, error: graph.ok ? '' : graph.error })
    })
    return () => { live = false }
  }, [floorId])
  return map
}

export function FloorPicker({ floors, value, onChange }) {
  return (
    <select aria-label="Floor" className={inputCls} value={value || ''} onChange={e => onChange(Number(e.target.value))}>
      {floors.map(f => <option key={f.id} value={f.id}>{f.name}</option>)}
    </select>
  )
}

function RobotRow({ robot, traffic, mission, selected, onSelect, names }) {
  const state = robotState(robot)
  const waiting = traffic?.waiting_for
  return (
    <li>
      <button onClick={() => onSelect(robot.key)}
        className={`w-full text-left px-3 py-2 rounded border ${selected ? 'border-primary bg-background' : 'border-transparent hover:bg-background'}`}>
        <div className="flex justify-between gap-2">
          <span className="font-medium text-primary">{robot.name}</span>
          <span className={`text-xs ${TONE_CLS[state.tone]}`}>{state.label}</span>
        </div>
        <div className="flex justify-between gap-2 text-xs text-muted">
          <span>{mission ? `Mission ${mission.id}: ${mission.status.replace('_', ' ')}` : traffic?.kind === 'park' ? 'Parking' : 'No mission'}</span>
          <span>{robot.battery != null ? `${Math.round(robot.battery)}%` : ''}</span>
        </div>
        {waiting && traffic.waiting_s >= 5 && (
          <div className="text-xs text-warning">Waiting {Math.round(traffic.waiting_s)} s for {names[waiting] || waiting}</div>
        )}
      </button>
    </li>
  )
}

export default function MapPage({ floors, floorId, onFloor }) {
  const { version, graph, error } = useFloorMap(floorId)
  const feed = useFleetFeed(floorId)
  const [selected, setSelected] = useState(null)
  const names = useMemo(() => Object.fromEntries(feed.robots.map(r => [r.key, r.name])), [feed.robots])
  const missionOf = useMemo(() => {
    const out = {}
    for (const m of feed.missions) {
      if (m.robot && !['closed', 'cancelled', 'failed', 'rejected'].includes(m.status)) out[m.robot] = m
    }
    return out
  }, [feed.missions])
  if (!floors.length) return <p className="text-sm text-muted">No floors yet: set one up in Site setup.</p>
  return (
    <div className="flex flex-col gap-3 h-[calc(100vh-9rem)]">
      <div className="flex items-center gap-3 text-sm">
        <FloorPicker floors={floors} value={floorId} onChange={onFloor} />
        <span className={feed.connected ? 'text-success' : 'text-warning'} data-testid="feed">
          {feed.refused || (feed.connected ? 'Live' : 'Connecting…')}
        </span>
      </div>
      <ErrorText error={error} />
      <div className="flex gap-4 flex-1 min-h-0">
        <div className="flex-1 min-w-0">
          {version
            ? <LiveMap version={version} graph={graph} robots={feed.robots} traffic={feed.traffic}
              selected={selected} onSelect={setSelected} />
            : !error && <p className="text-sm text-muted">Loading the map…</p>}
        </div>
        <aside className="w-80 shrink-0 flex flex-col gap-3 overflow-y-auto">
          <section className="bg-surface border border-border rounded-lg p-2">
            <h2 className="px-2 py-1 text-xs font-semibold text-primary uppercase tracking-wide">Robots ({feed.robots.length})</h2>
            <ul className="text-sm">
              {feed.robots.map(r => (
                <RobotRow key={r.key} robot={r} traffic={feed.traffic[r.key]} mission={missionOf[r.id]} names={names}
                  selected={selected === r.key} onSelect={setSelected} />
              ))}
            </ul>
          </section>
          <section className="bg-surface border border-border rounded-lg p-2">
            <h2 className="px-2 py-1 text-xs font-semibold text-primary uppercase tracking-wide">Alerts ({feed.alerts.length})</h2>
            <ul className="text-sm space-y-1 px-2 pb-1">
              {feed.alerts.length === 0 && <li className="text-muted">None open.</li>}
              {feed.alerts.map(a => (
                <li key={a.id} className={a.severity === 'critical' ? 'text-danger font-medium' : a.severity === 'warning' ? 'text-warning' : 'text-muted'}>
                  {a.message}
                </li>
              ))}
            </ul>
          </section>
        </aside>
      </div>
    </div>
  )
}
