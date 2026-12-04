import { useCallback, useEffect, useState } from 'react'
import { ErrorText, buttonCls, inputCls, linkButtonCls } from '../../../shared/AppShell'
import * as api from '../api'

// Simulator (FMS-DEV-05): runs a scenario from scenarios/. Live, its virtual robots talk VDA 5050 to this FMS
// over the broker and appear on the Robots page; headless, the simulator runs alone as fast as it can
// (for checking a scenario, and that a seed repeats: same seed, same trace).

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

export default function SimulatorPage({ editable }) {
  const [scenarios, setScenarios] = useState([])
  const [problems, setProblems] = useState({})
  const [runs, setRuns] = useState([])
  const [values, setValues] = useState({ scenario: '', seed: '', speed: '', duration_s: '', mode: 'live' })
  const [error, setError] = useState('')
  const [deleting, setDeleting] = useState(null)   // the run whose delete awaits Yes or No

  const loadRuns = useCallback(async () => {
    const res = await api.getRuns()
    if (res.ok) setRuns(res.data)
  }, [])
  useEffect(() => {
    api.getScenarios().then(res => {
      if (!res.ok) return setError(res.error)
      setScenarios(res.data.scenarios)
      setProblems(res.data.problems)
    })
    loadRuns()
    const timer = setInterval(loadRuns, REFRESH_MS)
    return () => clearInterval(timer)
  }, [loadRuns])

  const chosen = scenarios.find(s => s.name === values.scenario)
  const set = (k) => (e) => setValues({ ...values, [k]: e.target.value })
  const start = async (e) => {
    e.preventDefault()
    const payload = { scenario: values.scenario, mode: values.mode }
    for (const k of ['seed', 'speed', 'duration_s']) if (values[k] !== '') payload[k] = Number(values[k])
    const res = await api.startRun(payload)
    if (!res.ok) return setError(res.error)
    setError('')
    loadRuns()
  }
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

  return (
    <section className="bg-surface border border-border rounded-lg p-4 space-y-3">
      <h2 className="text-sm font-semibold text-primary uppercase tracking-wide">Simulator</h2>
      <ErrorText error={error} />
      {Object.entries(problems).map(([name, problem]) => (
        <p key={name} className="text-sm text-warning">{name}.yaml cannot be used: {problem}</p>
      ))}
      {editable && (
        <form onSubmit={start} className="flex flex-wrap items-end gap-2 text-sm text-muted">
          <label className="flex flex-col">Scenario
            <select aria-label="Scenario" className={inputCls} required value={values.scenario} onChange={set('scenario')}>
              <option value="">Choose…</option>
              {scenarios.map(s => <option key={s.name} value={s.name}>{s.name}</option>)}
            </select>
          </label>
          <label className="flex flex-col">Seed
            <input aria-label="Seed" type="number" className={`${inputCls} w-24`} value={values.seed} onChange={set('seed')}
              placeholder="default" />
          </label>
          <label className="flex flex-col">Speed (×)
            <input aria-label="Speed" type="number" step="any" min="0.01" max="50" className={`${inputCls} w-24`}
              value={values.speed} onChange={set('speed')} placeholder="default" />
          </label>
          <label className="flex flex-col">Duration (s)
            <input aria-label="Duration" type="number" min="1" className={`${inputCls} w-24`} value={values.duration_s}
              onChange={set('duration_s')} placeholder="default" />
          </label>
          <label className="flex flex-col">Mode
            <select aria-label="Mode" className={inputCls} value={values.mode} onChange={set('mode')}>
              <option value="live">Live (robots talk to this FMS)</option>
              <option value="headless">Headless (simulator alone)</option>
            </select>
          </label>
          <button type="submit" className={buttonCls}>Start run</button>
        </form>
      )}
      {chosen && <p className="text-sm text-muted">{chosen.description}</p>}
      <table className="w-full text-sm text-primary">
        <thead className="text-left text-muted">
          <tr><th>Run</th><th>Scenario</th><th title="Choose this floor on the operator map">Location</th><th>Mode</th><th>Seed</th><th>Speed</th><th>Status</th><th>Result</th><th /></tr>
        </thead>
        <tbody>
          {runs.map(run => (
            <tr key={run.id} className="align-top">
              <td className="py-1">{run.id}</td>
              <td>{run.scenario_name}</td>
              <td>{run.location ? `${run.location.site}: ${run.location.floor}` : ''}</td>
              <td>{run.mode}</td>
              <td>{run.seed}</td>
              <td>{run.speed}×</td>
              <td>{run.status}{run.stop_requested && run.status === 'running' ? ' (stopping)' : ''}</td>
              <td><Result run={run} /></td>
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
    </section>
  )
}
