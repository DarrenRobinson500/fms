import { useEffect, useRef, useState } from 'react'
import { Link, NavLink, Navigate, useLocation, useParams } from 'react-router-dom'
import { OPERATOR_BASE, withHandoff } from '../../../shared/auth'
import * as api from '../api'
import ScenariosPage from './ScenariosPage'
import SimulatorPage from './SimulatorPage'

// Simulation (S4): one page, three views. Definition writes and checks a simulation (a scenario: its floor, robots
// and workload; scenario stays its name in the YAML, the files and the code); Run shows the live run going now on
// the operator map, framed in this page; Results lists the runs and how each went.

const VIEWS = [
  { key: 'definition', label: 'Definition' },
  { key: 'run', label: 'Run' },
  { key: 'results', label: 'Results' },
]
const LIVE_CHECK_MS = 2000

const toggleCls = ({ isActive }) => `px-3 py-1 text-sm rounded ${isActive
  ? 'bg-primary text-white font-medium' : 'text-muted hover:text-primary'}`

export default function SimulationPage({ editable }) {
  const { view } = useParams()
  const { search } = useLocation()
  if (!VIEWS.some(v => v.key === view)) return <Navigate to={`/simulation/definition${search}`} replace />
  return (
    <div className="space-y-2">
      <nav aria-label="Simulation" className="inline-flex gap-1 p-0.5 border border-border rounded bg-surface">
        {VIEWS.map(v => <NavLink key={v.key} to={`/simulation/${v.key}`} className={toggleCls}>{v.label}</NavLink>)}
      </nav>
      {view === 'definition' && <ScenariosPage editable={editable} />}
      {view === 'run' && <RunView />}
      {view === 'results' && <SimulatorPage editable={editable} />}
    </div>
  )
}

// The live run going now, on the operator map at its floor (the operator's own screen: its Stop simulation, speed
// and clock work here as there). A run setting up its floor says so; one that has ended says how, and links to
// its results.
export function RunView() {
  const [live, setLive] = useState(undefined)   // undefined until first checked; null when none is going
  const [ended, setEnded] = useState(null)      // the last run seen here, once it has ended
  const watched = useRef(null)
  useEffect(() => {
    let gone = false
    const load = async () => {
      const res = await api.getLiveRun()
      if (gone || !res.ok || !res.data || !('run' in res.data)) return
      const run = res.data.run
      if (watched.current && run?.id !== watched.current) {
        const last = await api.getRun(watched.current)
        if (!gone && last.ok) setEnded(last.data)
      }
      if (run) setEnded(null)
      watched.current = run?.id || null
      setLive(run)
    }
    load()
    const timer = setInterval(load, LIVE_CHECK_MS)
    return () => { gone = true; clearInterval(timer) }
  }, [])

  const floor = live?.location?.floor_id
  // The address is made once per floor: the sign-in it carries (in development) need not change every check.
  const src = useFloorSrc(floor)

  if (live === undefined) return <p className="text-sm text-muted">Checking for a simulation running…</p>
  if (!live) {
    return (
      <section className="bg-surface border border-border rounded-lg p-4 space-y-2 text-sm">
        {ended ? (
          <p role="status">
            Run {ended.id} ({ended.scenario_name}) has {ended.status === 'failed' ? 'failed' : 'ended'}
            {ended.result?.failure ? `: ${ended.result.failure}` : '.'}{' '}
            <Link className="underline text-primary" to="/simulation/results">See its results</Link>
          </p>
        ) : <p className="text-muted">No simulation is running.</p>}
        <p className="text-muted">
          Start one from <Link className="underline text-primary" to="/simulation/definition">Definition</Link>: choose
          it and press Run, and it shows here.
        </p>
      </section>
    )
  }
  return (
    <section className="space-y-1">
      <p className="text-sm text-muted">
        Run {live.id}: <span className="text-primary font-medium">{live.scenario_name}</span>
        {live.location?.site ? ` on ${live.location.site} / ${live.location.floor}` : ''}
        {live.stop_requested ? ', stopping…' : ''}
      </p>
      {src ? (
        <iframe title={`Operator map: run ${live.id}`} src={src}
          className="w-full h-[calc(100vh-12rem)] border border-border rounded bg-background" />
      ) : (
        <p role="status" className="text-sm">Run {live.id} ({live.scenario_name}) is setting up its floor: the map shows here once it is ready.</p>
      )}
    </section>
  )
}

function useFloorSrc(floor) {
  const [src, setSrc] = useState(null)
  useEffect(() => { setSrc(floor ? withHandoff(`${OPERATOR_BASE}map?floor=${floor}`) : null) }, [floor])
  return src
}
