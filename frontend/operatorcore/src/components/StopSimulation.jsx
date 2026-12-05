import { useCallback, useEffect, useState } from 'react'
import { linkButtonCls } from '../../../shared/AppShell'
import { getLiveRun, setSimSpeed, stopSimRun } from '../api'
import { STATUS_REFRESH_MS } from './FleetStop'

// Stop simulation: shown while a live simulator run is going (development and the simulation environment), for
// someone who may run simulations. Stopping asks first, then says it is stopping until the run has ended.
// Beside it, the run's speed (times real time), which can be changed while it runs where the simulator keeps
// the FMS's clock (FLEET_CLOCK=shared): time goes on from where it is, faster or slower. And how far it has
// got: simulated minutes so far, of its length.

const minutes = (seconds) => `${Math.floor(seconds / 60)} min`

const SPEEDS = [0.5, 1, 2, 5, 10, 20, 50]

export default function StopSimulation() {
  const [run, setRun] = useState(null)
  const [asking, setAsking] = useState(false)
  const [error, setError] = useState('')
  const [changing, setChanging] = useState(false)
  const load = useCallback(async () => {
    const res = await getLiveRun()
    if (res.ok && res.data && 'run' in res.data) setRun(res.data.run)
  }, [])
  useEffect(() => {
    load()
    const timer = setInterval(load, STATUS_REFRESH_MS)
    return () => clearInterval(timer)
  }, [load])
  if (!run) return null
  const stop = async () => {
    setAsking(false)
    const res = await stopSimRun(run.id)
    if (!res.ok && res.status !== 409) return setError(res.error)   // 409: it ended meanwhile
    setError('')
    setRun({ ...run, stop_requested: true })
    load()
  }
  const changeSpeed = async (speed) => {
    setChanging(true)
    const res = await setSimSpeed(run.id, speed)
    setChanging(false)
    if (!res.ok) return setError(res.error)
    setError('')
    setRun((now) => (now && now.id === run.id ? { ...now, speed } : now))
  }
  const label = `run ${run.id}, ${run.scenario_name}`
  const speeds = SPEEDS.includes(run.speed) ? SPEEDS : [...SPEEDS, run.speed].sort((a, b) => a - b)
  return (
    <span className="flex items-center gap-2 text-sm">
      {run.elapsed_s != null && run.duration_s != null && (
        <span className="text-muted tabular-nums" title="Simulated time so far, of the run's length">
          {minutes(run.elapsed_s)} / {minutes(run.duration_s)}
        </span>
      )}
      {run.speed_changeable && !run.stop_requested && (
        <label className="flex items-center gap-1 text-muted" title="How fast the simulation runs: times real time">
          Speed
          <select value={run.speed} disabled={changing} onChange={(e) => changeSpeed(Number(e.target.value))}
            className="border border-gray-300 rounded px-1 py-0.5 text-primary">
            {speeds.map((s) => <option key={s} value={s}>{s}×</option>)}
          </select>
        </label>
      )}
      {run.stop_requested ? (
        <span role="status" className="text-muted">Stopping the simulation ({label})…</span>
      ) : asking ? (
        <span>Stop the simulation ({label})?{' '}
          <button className={linkButtonCls} onClick={stop}>Yes</button>{' '}
          <button className={linkButtonCls} onClick={() => setAsking(false)}>No</button>
        </span>
      ) : (
        <button onClick={() => setAsking(true)} title={`Stop ${label}: its robots go offline`}
          className="border-2 border-danger text-danger rounded px-3 py-1 font-semibold hover:bg-red-50">
          ■ Stop simulation
        </button>
      )}
      {error && <span className="text-xs text-danger">{error}</span>}
    </span>
  )
}
