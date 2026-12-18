import { useEffect, useState } from 'react'
import { ErrorText, buttonCls, inputCls, linkButtonCls } from '../../../shared/AppShell'
import * as api from '../api'

// The robots of a site, shown on the Sites page when its Robots row (first under the site) is selected: each robot is on the floor of the map version it runs on
// (robot.floor). A click on a robot selects that floor and shows where the robot is on it. Maintenance takes a robot
// out of allocation and traffic but keeps it on the map (FMS-FLT-03); it needs operator.robot_status. Registering a
// robot (by manufacturer and serial, as on its VDA 5050 topic) needs site.robots; a robot is on no floor, so on no
// site's list, until it is given a map.

const EMPTY = { name: '', manufacturer: '', serial: '', model: '', is_virtual: false }

export function MaintenanceButton({ robot, onDone }) {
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

function RegisterForm({ initial, onDone }) {
  const [models, setModels] = useState([])
  const [values, setValues] = useState({ ...EMPTY, ...initial })
  const [error, setError] = useState('')
  useEffect(() => { api.getRobotModels().then(res => res.ok && setModels(res.data)) }, [])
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
    <form onSubmit={submit} aria-label="Register a robot" className="flex flex-wrap items-end gap-2 text-sm text-muted">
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

// robots: the site's. floors: the site's, to name each robot's. onSelect(robot): shows it on its floor. onChanged():
// read the robots again.
export default function SiteRobots({ robots, floors, canSetStatus, canRegister, onSelect, onChanged }) {
  const [unregistered, setUnregistered] = useState([])
  const [prefill, setPrefill] = useState({})
  const [registering, setRegistering] = useState(false)
  useEffect(() => {
    if (!canRegister) return
    api.getUnregistered().then(res => res.ok && setUnregistered(res.data))
  }, [canRegister])
  const floorName = (id) => floors.find(f => f.id === id)?.name || '–'
  return (
    <section aria-label="Robots" className="space-y-2">
      {robots.length ? (
        <table className="w-full text-sm text-primary">
          <thead className="text-left text-muted"><tr><th>Name</th><th>Model</th><th>Current floor</th><th /></tr></thead>
          <tbody>
            {robots.map(r => (
              <tr key={r.id}>
                <td className="py-1">
                  <button className="text-accent hover:underline" onClick={() => onSelect(r)}
                    title="Show where it is on its floor">{r.name}</button>
                  {r.status === 'maintenance' && <span className="text-warning"> (maintenance)</span>}
                </td>
                <td>{r.model_name}</td>
                <td>{floorName(r.floor)}</td>
                <td className="text-right">{canSetStatus && <MaintenanceButton robot={r} onDone={onChanged} />}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : <p className="text-sm text-muted">No robots on this site&apos;s floors.</p>}
      {canRegister && unregistered.length > 0 && (
        <div className="text-sm space-y-1">
          <p className="text-warning">Talking on the broker but not registered (their messages are dropped):</p>
          <ul>
            {unregistered.map(u => (
              <li key={u.key} className="flex gap-3">
                <span>{u.key}</span>
                <button className={linkButtonCls} onClick={() => {
                  const [manufacturer, ...rest] = u.key.split('/')
                  setPrefill({ manufacturer, serial: rest.join('/') })
                  setRegistering(true)
                }}>Register</button>
              </li>
            ))}
          </ul>
        </div>
      )}
      {canRegister && (registering
        ? <RegisterForm initial={prefill} onDone={() => { setRegistering(false); onChanged() }} />
        : <button className={`${linkButtonCls} py-1`} onClick={() => setRegistering(true)}>+ Register a robot</button>)}
    </section>
  )
}
