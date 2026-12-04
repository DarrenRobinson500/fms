import { useCallback, useEffect, useState } from 'react'
import { ErrorText, buttonCls, inputCls, linkButtonCls } from '../../../shared/AppShell'
import * as api from '../api'

// Robots: registered by manufacturer and serial (as on their VDA 5050 topic), with what each is saying now.
// Live state is refreshed every second; a robot silent for more than 2.5 s shows offline (build spec rule 3).
// Maintenance takes a robot out of allocation and traffic but keeps it on the map (FMS-FLT-03).

export const REFRESH_MS = 1000

const EMPTY = { name: '', manufacturer: '', serial: '', model: '', is_virtual: false }

function Connection({ live }) {
  if (live.online) return <span className="text-success font-medium">Online</span>
  const silent = live.silent_for_s == null ? 'never seen' : `silent ${live.silent_for_s} s`
  return <span className="text-danger font-medium">Offline <span className="text-muted font-normal">({silent})</span></span>
}

function Errors({ errors }) {
  if (!errors?.length) return <span className="text-muted">None</span>
  return <span className="text-danger">{errors.map(e => `${e.type} (${e.level.toLowerCase()})`).join(', ')}</span>
}

function MaintenanceButton({ robot, onDone }) {
  const [reason, setReason] = useState('')
  const [open, setOpen] = useState(false)
  const [error, setError] = useState('')
  const entering = robot.status !== 'maintenance'
  const submit = async (e) => {
    e.preventDefault()
    const res = await api.setMaintenance(robot.id, entering, reason)
    if (!res.ok) return setError(res.error)
    setOpen(false)
    setReason('')
    setError('')
    onDone()
  }
  if (!open) {
    return <button className={linkButtonCls} onClick={() => setOpen(true)}>{entering ? 'Maintenance' : 'Return to service'}</button>
  }
  return (
    <form onSubmit={submit} className="flex gap-1 items-center">
      <input aria-label={`Reason for ${robot.name}`} className={`${inputCls} w-36`} placeholder="Why" required
        value={reason} onChange={e => setReason(e.target.value)} />
      <button type="submit" className={linkButtonCls}>{entering ? 'Start' : 'Return'}</button>
      <button type="button" className={linkButtonCls} onClick={() => setOpen(false)}>Cancel</button>
      <ErrorText error={error} />
    </form>
  )
}

function RegisterForm({ models, initial, onDone }) {
  const [values, setValues] = useState({ ...EMPTY, ...initial })
  const [error, setError] = useState('')
  useEffect(() => { setValues(v => ({ ...v, ...initial })) }, [initial])
  const set = (k) => (e) => setValues({ ...values, [k]: e.target.type === 'checkbox' ? e.target.checked : e.target.value })
  const submit = async (e) => {
    e.preventDefault()
    const res = await api.registerRobot({ ...values, model: Number(values.model) })
    if (!res.ok) return setError(res.error)
    setValues(EMPTY)
    setError('')
    onDone()
  }
  return (
    <form onSubmit={submit} className="flex flex-wrap items-end gap-2 border-t border-border pt-3 text-sm text-muted">
      {[['name', 'Name'], ['manufacturer', 'Manufacturer'], ['serial', 'Serial number']].map(([k, l]) => (
        <label key={k} className="flex flex-col">{l}
          <input aria-label={l} className={`${inputCls} w-36`} required value={values[k]} onChange={set(k)} />
        </label>
      ))}
      <label className="flex flex-col">Model
        <select aria-label="Model" className={inputCls} required value={values.model} onChange={set('model')}>
          <option value="">Choose…</option>
          {models.map(m => <option key={m.id} value={m.id}>{m.name}</option>)}
        </select>
      </label>
      <label className="flex items-center gap-1">
        <input type="checkbox" checked={values.is_virtual} onChange={set('is_virtual')} />Virtual (for reports only)
      </label>
      <button type="submit" className={buttonCls}>Register robot</button>
      <ErrorText error={error} />
    </form>
  )
}

export default function RobotsPage({ canRegister, canSetStatus }) {
  const [robots, setRobots] = useState([])
  const [models, setModels] = useState([])
  const [unregistered, setUnregistered] = useState([])
  const [prefill, setPrefill] = useState({})
  const [error, setError] = useState('')

  const load = useCallback(async () => {
    const [r, u] = await Promise.all([api.getRobots(), api.getUnregistered()])
    if (!r.ok) return setError(r.error)
    setError('')
    setRobots(r.data)
    if (u.ok) setUnregistered(u.data)
  }, [])
  useEffect(() => {
    load()
    api.getRobotModels().then(res => res.ok && setModels(res.data))
    const timer = setInterval(load, REFRESH_MS)
    return () => clearInterval(timer)
  }, [load])

  const pose = (live) => (live.x == null ? '–' : `${live.x.toFixed(2)}, ${live.y.toFixed(2)} (${live.map_id})`)

  return (
    <section className="bg-surface border border-border rounded-lg p-4 space-y-3">
      <h2 className="text-sm font-semibold text-primary uppercase tracking-wide">Robots</h2>
      <ErrorText error={error} />
      <table className="w-full text-sm text-primary">
        <thead className="text-left text-muted">
          <tr><th>Name</th><th>Model</th><th>Topic id</th><th>Status</th><th>Connection</th><th>Battery</th>
            <th>Position (m)</th><th>Mode</th><th>Errors</th><th /></tr>
        </thead>
        <tbody>
          {robots.map(r => (
            <tr key={r.id} className="align-top">
              <td className="py-1">{r.name}{r.is_virtual && <span className="text-muted"> (virtual)</span>}</td>
              <td>{r.model_name}</td>
              <td className="text-muted">{r.manufacturer}/{r.serial}</td>
              <td>{r.status === 'maintenance' ? <span className="text-warning">Maintenance</span> : 'Active'}</td>
              <td><Connection live={r.live} /></td>
              <td>{r.live.battery == null ? '–' : `${r.live.battery}%${r.live.charging ? ' charging' : ''}`}</td>
              <td>{pose(r.live)}</td>
              <td>{r.live.operating_mode || '–'}{r.live.e_stop && r.live.e_stop !== 'NONE' ? ` · e-stop ${r.live.e_stop}` : ''}</td>
              <td><Errors errors={r.live.errors} /></td>
              <td>{canSetStatus && <MaintenanceButton robot={r} onDone={load} />}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {!robots.length && <p className="text-sm text-muted">No robots registered yet.</p>}
      {unregistered.length > 0 && (
        <div className="text-sm space-y-1">
          <p className="text-warning">Talking on the broker but not registered (their messages are dropped):</p>
          <ul>
            {unregistered.map(u => (
              <li key={u.key} className="flex gap-3">
                <span>{u.key}</span>
                {canRegister && (
                  <button className={linkButtonCls} onClick={() => {
                    const [manufacturer, ...rest] = u.key.split('/')
                    setPrefill({ manufacturer, serial: rest.join('/') })
                  }}>Register</button>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
      {canRegister && <RegisterForm models={models} initial={prefill} onDone={load} />}
    </section>
  )
}
