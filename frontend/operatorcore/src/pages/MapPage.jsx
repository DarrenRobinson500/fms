import { useEffect, useMemo, useState } from 'react'
import { ErrorText, inputCls, linkButtonCls } from '../../../shared/AppShell'
import useTitle from '../../../shared/useTitle'
import { acknowledgeAlert, getCurrentMap, getGraph, getOpenChanges, getStations } from '../api'
import AskForm from '../components/AskForm'
import CancelAll from '../components/CancelAll'
import LiveMap, { MapKey, robotColour } from '../components/LiveMap'
import RobotCamera, { AlertPicture } from '../components/RobotCamera'
import SetPosition from '../components/SetPosition'
import StopSimulation from '../components/StopSimulation'
import { TONE_CLS, robotState, useFleetFeed } from '../useFleetFeed'

// The live map (build spec S7): one floor at a time, updated over the WebSocket feed. Beside it the floor's
// robots with what each is doing, its battery and mission, and whom it is waiting for; and the open alerts.
// Map changes robots have seen (S9) are drawn on it, with the edges they close; the map itself is checked
// every MAP_POLL_MS, so a newly published version (an approved change) replaces the old one. The open changes
// are fetched every CHANGES_POLL_MS, so one a robot reports shows within the ICD's 5 s (conformance checklist:
// mapChanges; it showed up to 10 s late in WIP-0001 step 7).

export const FLOOR_KEY = 'fleet_floor'
export const MAP_POLL_MS = 10000
export const CHANGES_POLL_MS = 2000

function useFloorMap(floorId) {
  const [map, setMap] = useState({ version: null, graph: null, error: '', changes: [] })
  useEffect(() => {
    if (!floorId) return undefined
    let live = true
    let shown = null
    setMap({ version: null, graph: null, error: '', changes: [] })
    const load = async () => {
      const [res, changes] = await Promise.all([getCurrentMap(floorId), getOpenChanges(floorId)])
      if (!live) return
      const open = changes.ok ? changes.data : []
      if (!res.ok) return setMap({ version: null, graph: null, error: res.error, changes: [] })
      if (res.data.version.id === shown) return setMap(m => ({ ...m, changes: open }))
      const graph = await getGraph(res.data.version.id)
      if (!live) return
      shown = res.data.version.id
      setMap({ version: res.data.version, graph: graph.ok ? graph.data : null, error: graph.ok ? '' : graph.error,
        changes: open })
    }
    const loadChanges = async () => {
      const changes = await getOpenChanges(floorId)
      if (live && changes.ok) setMap(m => ({ ...m, changes: changes.data }))
    }
    load()
    const timer = setInterval(load, MAP_POLL_MS)
    const changesTimer = setInterval(loadChanges, CHANGES_POLL_MS)
    return () => {
      live = false
      clearInterval(timer)
      clearInterval(changesTimer)
    }
  }, [floorId])
  return map
}

// The floors the person works on (the server leaves out the rest), grouped by site when there is more than one.
export function FloorPicker({ floors, value, onChange }) {
  const sites = [...new Set(floors.map(f => f.site_name))]
  const option = f => <option key={f.id} value={f.id}>{f.name}</option>
  return (
    <select aria-label="Floor" className={inputCls} value={value || ''} onChange={e => onChange(Number(e.target.value))}>
      {sites.length > 1
        ? sites.map(site => <optgroup key={site} label={site}>{floors.filter(f => f.site_name === site).map(option)}</optgroup>)
        : floors.map(option)}
    </select>
  )
}

const ENDED = ['closed', 'cancelled', 'failed', 'rejected']
const words = (s) => s.replaceAll('_', ' ')

// Where a mission goes, in a few words: from and to for a transport, the station for a UV clean or a charge.
function missionRoute(m) {
  if (m.kind === 'transport') return `${m.source_name || '?'} → ${m.destination_name || '?'}`
  if (m.kind === 'charge') return `Charging at ${m.destination_name || '?'}`
  return `${words(m.kind).replace('uv', 'UV')} at ${m.destination_name || '?'}`
}

function MissionRow({ mission, robotKey, selected, onSelect }) {
  const urgent = ['emergency', 'high'].includes(mission.priority)
  return (
    <li>
      <button onClick={() => robotKey && onSelect(robotKey)} disabled={!robotKey}
        className={`w-full text-left px-3 py-1.5 rounded border ${selected ? 'border-primary bg-background' : 'border-transparent hover:bg-background'}`}>
        <div className="flex justify-between gap-2">
          <span className="text-primary">{missionRoute(mission)}</span>
          <span className="text-xs text-muted whitespace-nowrap">#{mission.id}</span>
        </div>
        <div className="flex justify-between gap-2 text-xs text-muted">
          <span className="capitalize">{words(mission.status)}{urgent && <span className="text-danger"> · {mission.priority}</span>}</span>
          <span>{mission.robot_name || 'Waiting for a robot'}</span>
        </div>
      </button>
    </li>
  )
}

function RobotRow({ robot, colour, traffic, mission, selected, onSelect, names }) {
  const state = robotState(robot)
  const waiting = traffic?.waiting_for
  return (
    <li>
      <button onClick={() => onSelect(robot.key)}
        className={`w-full text-left px-3 py-2 rounded border ${selected ? 'border-primary bg-background' : 'border-transparent hover:bg-background'}`}>
        <div className="flex justify-between gap-2">
          <span className="flex items-center gap-2 font-medium text-primary">
            <span data-testid={`colour-${robot.name}`} aria-hidden="true" className="inline-block w-3 h-3 rounded-sm shrink-0"
              style={{ backgroundColor: colour }} />
            {robot.name}
          </span>
          <span className={`text-xs ${TONE_CLS[state.tone]}`}>{state.label}</span>
        </div>
        <div className="flex justify-between gap-2 text-xs text-muted">
          <span>{mission ? `Mission ${mission.id}: ${words(mission.status)}` : traffic?.kind === 'park' ? 'Parking' : 'No mission'}</span>
          <span>{robot.battery != null ? `${Math.round(robot.battery)}%` : ''}</span>
        </div>
        {mission && <div className="text-xs text-primary">{missionRoute(mission)}</div>}
        {waiting && traffic.waiting_s >= 5 && (
          <div className="text-xs text-warning">Waiting {Math.round(traffic.waiting_s)} s for {names[waiting] || waiting}</div>
        )}
      </button>
    </li>
  )
}

// The floor's open alerts, each with Acknowledge until someone has. An alert about a condition stays listed
// until the condition ends; one about an event clears when acknowledged. The feed brings the change back
// within a few seconds, so an acknowledged one is marked at once meanwhile.
function AlertsPanel({ alerts, canSeeCamera }) {
  const [done, setDone] = useState({})
  const [error, setError] = useState('')
  const acknowledge = async (id) => {
    const res = await acknowledgeAlert(id)
    if (!res.ok) return setError(res.error)
    setError('')
    setDone(d => ({ ...d, [id]: true }))
  }
  return (
    <section className="bg-surface border border-border rounded-lg p-2">
      <h2 className="px-2 py-1 text-xs font-semibold text-primary uppercase tracking-wide">Alerts ({alerts.length})</h2>
      <ErrorText error={error} />
      <ul className="text-sm space-y-1 px-2 pb-1">
        {alerts.length === 0 && <li className="text-muted">None open.</li>}
        {alerts.map(a => (
          <li key={a.id}>
            <div className="flex justify-between gap-2">
              <span className={a.severity === 'critical' ? 'text-danger font-medium' : a.severity === 'warning' ? 'text-warning' : 'text-muted'}>
                {a.message}
              </span>
              {a.acknowledged_at || done[a.id]
                ? <span className="shrink-0 text-xs text-muted">Acknowledged</span>
                : <button className={`${linkButtonCls} shrink-0`} onClick={() => acknowledge(a.id)}
                  aria-label={`Acknowledge: ${a.message}`}>Acknowledge</button>}
            </div>
            {canSeeCamera && a.picture && <AlertPicture key={a.picture} id={a.picture} name={a.robot_name} />}
          </li>
        ))}
      </ul>
    </section>
  )
}

// The short way to a mission: the Missions page's form, for this floor's stations, opened beside the map. The mission
// then shows in the list below by itself.
function NewMission({ floorId }) {
  const [open, setOpen] = useState(false)
  const [stations, setStations] = useState([])
  const [error, setError] = useState('')
  useEffect(() => {
    if (!open) return undefined
    let live = true
    getStations().then(res => {
      if (!live) return
      setError(res.ok ? '' : res.error)
      if (res.ok) setStations(res.data.filter(s => s.floor === floorId))
    })
    return () => { live = false }
  }, [open, floorId])
  return (
    <div className="px-2 pb-2">
      <button className={linkButtonCls} aria-expanded={open} onClick={() => setOpen(!open)}>{open ? 'Close' : 'New mission'}</button>
      <ErrorText error={error} />
      {open && <AskForm stations={stations} className="pt-2" />}
    </div>
  )
}

export default function MapPage({ floors, floorId, onFloor, canAsk, canCancelAll, canStopSimulation, canSetPosition, canSeeCamera }) {
  useTitle('Map')
  const { version, graph, error, changes } = useFloorMap(floorId)
  const feed = useFleetFeed(floorId)
  const [selected, setSelected] = useState(null)
  // Setting a robot's position: off, place (next click puts it) or face (next click points its heading).
  const [step, setStep] = useState('off')
  const [pose, setPose] = useState(null)
  useEffect(() => setStep('off'), [selected, floorId])
  const pick = (x, y) => {
    if (step === 'place') {
      setPose(p => ({ ...p, x, y }))
      setStep('face')
    } else if (step === 'face') {
      setPose(p => ({ ...p, theta: Math.atan2(y - p.y, x - p.x) }))   // facing the second click
    }
  }
  const chosen = feed.robots.find(r => r.key === selected)
  const names = useMemo(() => Object.fromEntries(feed.robots.map(r => [r.key, r.name])), [feed.robots])
  const missionOf = useMemo(() => {
    const out = {}
    for (const m of feed.missions) {
      if (m.robot && !ENDED.includes(m.status)) out[m.robot] = m
    }
    return out
  }, [feed.missions])
  const keyOf = useMemo(() => Object.fromEntries(feed.robots.map(r => [r.id, r.key])), [feed.robots])
  // Under way first (by id), then those waiting for a robot (oldest first).
  const active = useMemo(() => feed.missions.filter(m => !ENDED.includes(m.status))
    .sort((a, b) => (a.robot ? 0 : 1) - (b.robot ? 0 : 1) || a.id - b.id), [feed.missions])
  if (!floors.length) return <p className="text-sm text-muted">No floors yet: set one up in Site setup.</p>
  return (
    <div className="flex flex-col gap-3 h-[calc(100vh-9rem)]">
      <div className="flex items-center gap-3 text-sm">
        <FloorPicker floors={floors} value={floorId} onChange={onFloor} />
        <span className={feed.connected ? 'text-success' : 'text-warning'} data-testid="feed">
          {feed.refused || (feed.connected ? 'Live' : 'Connecting…')}
        </span>
        {canStopSimulation && <span className="ml-auto"><StopSimulation /></span>}
      </div>
      <ErrorText error={error} />
      <div className="flex gap-4 flex-1 min-h-0">
        <div className="flex-1 min-w-0">
          {version
            ? <LiveMap version={version} graph={graph} robots={feed.robots} traffic={feed.traffic}
              changes={changes} selected={selected} onSelect={setSelected} picking={step !== 'off'} onPick={pick}
              pose={step !== 'off' ? pose : null} />
            : !error && <p className="text-sm text-muted">Loading the map…</p>}
        </div>
        <aside className="w-80 shrink-0 flex flex-col gap-3 overflow-y-auto">
          <section className="bg-surface border border-border rounded-lg p-2">
            <h2 className="px-2 py-1 text-xs font-semibold text-primary uppercase tracking-wide">Robots ({feed.robots.length})</h2>
            <ul className="text-sm">
              {feed.robots.map((r, i) => (
                <RobotRow key={r.key} robot={r} colour={robotColour(r, i)} traffic={feed.traffic[r.key]} mission={missionOf[r.id]} names={names}
                  selected={selected === r.key} onSelect={setSelected} />
              ))}
            </ul>
            {canSeeCamera && chosen && <RobotCamera key={chosen.id} robot={chosen} zones={graph?.zones} />}
            {canSetPosition && (
              <SetPosition robot={chosen} pose={pose} onPose={setPose} step={step}
                onStep={setStep} onDone={() => setStep('off')} />
            )}
          </section>
          <section className="bg-surface border border-border rounded-lg p-2">
            <div className="flex items-center justify-between gap-2">
              <h2 className="px-2 py-1 text-xs font-semibold text-primary uppercase tracking-wide">Missions ({active.length})</h2>
              {canCancelAll && active.length > 0 && <CancelAll floorId={floorId} />}
            </div>
            {canAsk && <NewMission key={floorId} floorId={floorId} />}
            <ul className="text-sm">
              {active.length === 0 && <li className="px-3 py-1 text-muted">None under way or waiting.</li>}
              {active.map(m => (
                <MissionRow key={m.id} mission={m} robotKey={keyOf[m.robot]} selected={selected && selected === keyOf[m.robot]}
                  onSelect={setSelected} />
              ))}
            </ul>
          </section>
          <AlertsPanel alerts={feed.alerts} canSeeCamera={canSeeCamera} />
          <MapKey />
        </aside>
      </div>
    </div>
  )
}
