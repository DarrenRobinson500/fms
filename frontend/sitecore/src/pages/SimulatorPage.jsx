import { useCallback, useEffect, useState } from 'react'
import { ErrorText, buttonCls, linkButtonCls } from '../../../shared/AppShell'
import * as api from '../api'

// Results (FMS-DEV-05): the simulator's runs, started from the Scenarios page (Run) or the command line (run_sim).
// Live, a run's virtual robots talk VDA 5050 to this FMS over the broker; headless, the simulator runs alone as fast
// as it can (for checking a scenario, and that a seed repeats: same seed, same trace). A run going can be stopped
// here, and one that has ended deleted.
// Each live run shows how it went, for choosing a layout and fleet size: robots, time simulated, missions
// closed, and how efficient the loaded trips were against an empty floor (apps.sim.report). Choosing a run
// shows each path: its trips' shortest, average and longest times and the time lost to congestion.

export const REFRESH_MS = 2000

function Result({ run }) {
  const r = run.result || {}
  if (r.failure) return <span className="text-danger">{r.failure}</span>
  if (r.sim_seconds == null) return <span className="text-muted">–</span>
  return (
    <span>
      {r.robots} robots, {r.sim_seconds} s simulated in {r.wall_seconds} s ({r.speed_achieved}×)
      <span className="text-muted" title={r.trace_sha256}> · trace {r.trace_sha256?.slice(0, 12)}</span>
    </span>
  )
}

// 75 → "1:15", 4000 → "1:06:40".
const clock = (s) => {
  if (s == null) return '–'
  const t = Math.round(s)
  const h = Math.floor(t / 3600)
  const m = Math.floor((t % 3600) / 60)
  const sec = String(t % 60).padStart(2, '0')
  return h ? `${h}:${String(m).padStart(2, '0')}:${sec}` : `${m}:${sec}`
}
const pct = (x) => (x == null ? '–' : `${Math.round(x * 100)}%`)
const secs = (s) => (s == null ? '–' : `${s.toFixed(1)} s`)
const EFFICIENCY_HELP = 'Time the loaded trips would take with each robot alone on an empty floor, over the time they took. 100% means nothing was lost to congestion.'

function Report({ run, onClose }) {
  const [report, setReport] = useState(null)
  const [error, setError] = useState('')
  const active = ['requested', 'running'].includes(run.status)
  useEffect(() => {
    let live = true
    const load = () => api.getRunReport(run.id).then(res => {
      if (!live) return
      if (!res.ok) return setError(res.error)
      setError('')
      setReport(res.data)
    })
    load()
    const timer = active ? setInterval(load, 10000) : null
    return () => {
      live = false
      if (timer) clearInterval(timer)
    }
  }, [run.id, active])
  return (
    <section className="border border-border rounded-lg p-3 space-y-2" data-testid="run-report">
      <div className="flex items-baseline justify-between">
        <h3 className="text-sm font-semibold text-primary">Run {run.id}: {run.scenario_name}, by path</h3>
        <button className={linkButtonCls} onClick={onClose}>Close</button>
      </div>
      <ErrorText error={error} />
      {!report ? <p className="text-sm text-muted">Working it out…</p> : !report.paths?.length ? (
        <p className="text-sm text-muted">No loaded trips finished in this run{run.mode === 'headless' ? ' (headless runs ask for no missions)' : ''}.</p>
      ) : (
        <>
          <p className="text-sm text-primary">
            {report.trips} loaded trip(s): {clock(report.actual_s)} driving against {clock(report.empty_floor_s)} on an
            empty floor, so {clock(report.lost_s)} lost to congestion (<span title={EFFICIENCY_HELP}>{pct(report.efficiency)} efficient</span>).
            On average a mission waited {secs(report.wait_for_robot_s)} for a robot, and the robot took {secs(report.to_source_s)} to reach the pick-up.
          </p>
          <table className="w-full text-sm text-primary">
            <thead className="text-left text-muted">
              <tr>
                <th>From</th><th>To</th><th className="text-right">Trips</th><th className="text-right">Shortest</th>
                <th className="text-right">Average</th><th className="text-right">Longest</th>
                <th className="text-right" title="One robot alone on the quickest route">Empty floor</th>
                <th className="text-right">Lost per trip</th><th className="text-right">Lost in all</th>
                <th className="text-right" title={EFFICIENCY_HELP}>Efficiency</th>
              </tr>
            </thead>
            <tbody>
              {report.paths.map(p => (
                <tr key={`${p.source}>${p.destination}`}>
                  <td>{p.source}</td><td>{p.destination}</td><td className="text-right">{p.trips}</td>
                  <td className="text-right">{secs(p.shortest_s)}</td><td className="text-right">{secs(p.average_s)}</td>
                  <td className="text-right">{secs(p.longest_s)}</td><td className="text-right">{secs(p.empty_floor_s)}</td>
                  <td className="text-right">{secs(p.lost_average_s)}</td><td className="text-right">{clock(p.lost_total_s)}</td>
                  <td className="text-right">{pct(p.efficiency)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="text-xs text-muted">
            Times are for the loaded trip, from leaving the pick-up to reaching the drop-off. Worst paths first, by
            time lost in all. Times come from fleetcore&apos;s one-second tick, so a single trip can read a second out.
          </p>
        </>
      )}
    </section>
  )
}

// What a run changed of its scenario.
const optionsText = (o) => [o?.robots && `${o.robots} robot(s)`, o?.rate && o.rate !== 1 && `missions ×${o.rate}`]
  .filter(Boolean).join(', ')

// Runs side by side: their totals, then each path's average and time lost per trip in each.
function Compare({ runs, onClose }) {
  const [reports, setReports] = useState({})
  useEffect(() => {
    let live = true
    Promise.all(runs.map(r => api.getRunReport(r.id))).then(results => {
      if (!live) return
      setReports(Object.fromEntries(results.map((res, i) => [runs[i].id, res.ok ? res.data : null])))
    })
    return () => { live = false }
  }, [runs])
  const paths = []
  for (const r of runs) {
    for (const p of reports[r.id]?.paths || []) {
      const key = `${p.source} → ${p.destination}`
      if (!paths.includes(key)) paths.push(key)
    }
  }
  const path = (run, key) => (reports[run.id]?.paths || []).find(p => `${p.source} → ${p.destination}` === key)
  const rows = [
    ['Scenario', r => r.scenario_name + (optionsText(r.options) ? ` (${optionsText(r.options)})` : '')],
    ['Robots', r => r.summary?.robots ?? '–'],
    ['Time', r => clock(r.summary?.sim_seconds)],
    ['Missions closed', r => (r.summary ? `${r.summary.closed} / ${r.summary.missions}` : '–')],
    ['Efficiency', r => pct(reports[r.id]?.efficiency ?? r.summary?.efficiency)],
    ['Lost to congestion', r => (reports[r.id] ? clock(reports[r.id].lost_s) : '–')],
    ['Wait for a robot', r => (reports[r.id] ? secs(reports[r.id].wait_for_robot_s) : '–')],
  ]
  return (
    <section className="border border-border rounded-lg p-3 space-y-2" data-testid="run-compare">
      <div className="flex items-baseline justify-between">
        <h3 className="text-sm font-semibold text-primary">Comparing runs {runs.map(r => r.id).join(', ')}</h3>
        <button className={linkButtonCls} onClick={onClose}>Close</button>
      </div>
      <table className="w-full text-sm text-primary">
        <thead className="text-left text-muted">
          <tr><th /> {runs.map(r => <th key={r.id} className="text-right">Run {r.id}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map(([label, value]) => (
            <tr key={label}><th className="text-left text-muted font-normal">{label}</th>
              {runs.map(r => <td key={r.id} className="text-right">{value(r)}</td>)}</tr>
          ))}
          {paths.length > 0 && (
            <tr><th className="text-left text-muted font-normal pt-2" colSpan={runs.length + 1}>
              Each path: average loaded trip, and time lost per trip</th></tr>
          )}
          {paths.map(key => (
            <tr key={key}><th className="text-left font-normal">{key}</th>
              {runs.map(r => {
                const p = path(r, key)
                return <td key={r.id} className="text-right">{p ? `${secs(p.average_s)} (${secs(p.lost_average_s)} lost)` : '–'}</td>
              })}</tr>
          ))}
        </tbody>
      </table>
    </section>
  )
}

export default function SimulatorPage({ editable }) {
  const [runs, setRuns] = useState([])
  const [comparing, setComparing] = useState([])   // runs ticked to compare
  const [showCompare, setShowCompare] = useState(false)
  const [error, setError] = useState('')
  const [deleting, setDeleting] = useState(null)   // the run whose delete awaits Yes or No
  const [clearing, setClearing] = useState(false)   // Clear all awaits Yes or No
  const [chosenRun, setChosenRun] = useState(null)   // the run whose paths are shown

  const loadRuns = useCallback(async () => {
    const res = await api.getRuns()
    if (res.ok) setRuns(res.data)
  }, [])
  useEffect(() => {
    loadRuns()
    const timer = setInterval(loadRuns, REFRESH_MS)
    return () => clearInterval(timer)
  }, [loadRuns])

  const stop = async (id) => {
    const res = await api.stopRun(id)
    if (!res.ok) return setError(res.error)
    loadRuns()
  }
  const remove = async (id) => {
    setDeleting(null)
    const res = await api.deleteRun(id)
    if (!res.ok) return setError(res.error)
    setError('')
    setRuns(rs => rs.filter(r => r.id !== id))
  }
  const ended = runs.filter(r => !['requested', 'running'].includes(r.status)).length
  const clearAll = async () => {
    setClearing(false)
    const res = await api.clearRuns()
    if (!res.ok) return setError(res.error)
    setError('')
    loadRuns()
  }

  return (
    <section className="bg-surface border border-border rounded-lg p-4 space-y-3">
      <h2 className="text-sm font-semibold text-primary uppercase tracking-wide">Results</h2>
      <ErrorText error={error} />
      {comparing.length > 0 && (
        <div className="flex gap-2 items-center text-sm">
          <button className={buttonCls} disabled={comparing.length < 2} onClick={() => setShowCompare(true)}>
            Compare {comparing.length} run(s)
          </button>
          <button className={linkButtonCls} onClick={() => { setComparing([]); setShowCompare(false) }}>Clear</button>
        </div>
      )}
      {editable && ended > 0 && (
        <div className="flex justify-end text-sm">
          {clearing ? (
            <span>Delete every run that has ended? Runs still going stay.{' '}
              <button className={linkButtonCls} onClick={clearAll}>Yes</button>{' '}
              <button className={linkButtonCls} onClick={() => setClearing(false)}>No</button>
            </span>
          ) : (
            <button className={linkButtonCls} onClick={() => setClearing(true)}>Clear all</button>
          )}
        </div>
      )}
      <table className="w-full text-sm text-primary">
        <thead className="text-left text-muted">
          <tr>
            <th title="Tick runs to compare them">Compare</th><th>Run</th><th>Scenario</th><th title="Choose this floor on the operator map">Location</th><th>Mode</th>
            <th>Seed</th><th>Speed</th><th>Status</th><th className="text-right">Robots</th>
            <th className="text-right" title="Simulated time">Time</th>
            <th className="text-right" title="Missions closed, of those asked for">Missions</th>
            <th className="text-right" title={EFFICIENCY_HELP}>Efficiency</th>
            <th className="text-right" title="Driving time lost to congestion on loaded trips">Congestion</th>
            <th className="pl-4">Result</th><th />
          </tr>
        </thead>
        <tbody>
          {runs.map(run => (
            <tr key={run.id} className={`align-top ${chosenRun === run.id ? 'bg-background' : ''}`}>
              <td>
                <input type="checkbox" aria-label={`Compare run ${run.id}`} checked={comparing.includes(run.id)}
                  onChange={e => setComparing(c => (e.target.checked ? [...c, run.id] : c.filter(id => id !== run.id)))} />
              </td>
              <td className="py-1">
                <button className={linkButtonCls} title="Show each path" onClick={() => setChosenRun(chosenRun === run.id ? null : run.id)}>
                  {run.id}
                </button>
              </td>
              <td>
                {run.scenario_name}
                {run.parts?.scenario?.version ? ` v${run.parts.scenario.version}` : ''}
                {run.on_draft && (
                  <span className="ml-1 rounded border border-warning px-1 text-xs text-warning"
                    title="The scenario, its floor or a robot model was a draft: the run kept exactly what it ran, but the draft may have changed since">
                    draft
                  </span>
                )}
                {optionsText(run.options) && <span className="block text-xs text-muted">{optionsText(run.options)}</span>}
              </td>
              <td>{run.location ? `${run.location.site}: ${run.location.floor}` : ''}</td>
              <td>{run.mode}</td>
              <td>{run.seed}</td>
              <td>{run.speed}×</td>
              <td>{run.status}{run.stop_requested && run.status === 'running' ? ' (stopping)' : ''}</td>
              <td className="text-right">{run.summary?.robots ?? '–'}</td>
              <td className="text-right">{clock(run.summary?.sim_seconds)}</td>
              <td className="text-right">{run.mode === 'live' && run.summary ? `${run.summary.closed} / ${run.summary.missions}` : '–'}</td>
              <td className="text-right">{pct(run.summary?.efficiency)}</td>
              <td className="text-right">{run.summary?.lost_s == null ? '–' : clock(run.summary.lost_s)}</td>
              <td className="pl-4"><Result run={run} /></td>
              <td className="whitespace-nowrap">
                {editable && ['requested', 'running'].includes(run.status) && !run.stop_requested && (
                  <button className={linkButtonCls} onClick={() => stop(run.id)}>Stop</button>
                )}
                {editable && !['requested', 'running'].includes(run.status) && (deleting === run.id ? (
                  <span className="text-xs">Delete run {run.id}?{' '}
                    <button className={linkButtonCls} onClick={() => remove(run.id)}>Yes</button>{' '}
                    <button className={linkButtonCls} onClick={() => setDeleting(null)}>No</button>
                  </span>
                ) : (
                  <button className={linkButtonCls} onClick={() => setDeleting(run.id)}>Delete</button>
                ))}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {!runs.length && <p className="text-sm text-muted">No runs yet.</p>}
      {showCompare && comparing.length > 1 && (
        <Compare runs={runs.filter(r => comparing.includes(r.id))} onClose={() => setShowCompare(false)} />
      )}
      {runs.find(r => r.id === chosenRun) && (
        <Report run={runs.find(r => r.id === chosenRun)} onClose={() => setChosenRun(null)} />
      )}
    </section>
  )
}
