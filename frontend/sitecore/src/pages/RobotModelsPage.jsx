import { useCallback, useEffect, useState } from 'react'
import { ErrorText, buttonCls, inputCls } from '../../../shared/AppShell'
import * as api from '../api'

// Robot models and what each can traverse (FMS-MAP-06). The map checks use min run width to find stations
// a model cannot reach. Models are never deleted: robots and plans will refer to them.
// Each model's battery and power draw predict what a mission costs (FMS-NRG-01), and its charge levels
// decide when its robots charge (FMS-NRG-02, 03). With several compartments a robot can carry several missions
// from one source in one trip (CONVENTIONS 116, 117).

const FIELDS = [
  ['name', 'Name', 'text'],
  ['footprint_length_m', 'Length (m)', 'number'],
  ['footprint_width_m', 'Width (m)', 'number'],
  ['min_run_width_m', 'Min run width (m)', 'number'],
  ['max_speed_mps', 'Max speed (m/s)', 'number'],
  ['payload_kg', 'Payload (kg)', 'number'],
  ['compartments', 'Compartments', 'number'],
]
const ENERGY = [
  ['battery_capacity_wh', 'Battery (Wh)', '1000'],
  ['power_idle_w', 'Idle draw (W)', '20'],
  ['power_drive_w', 'Driving draw (W)', '150'],
  ['power_lamp_w', 'Lamp draw (W)', '0'],
  ['charge_power_w', 'Charging rate (W)', '500'],
]
const LEVELS = [
  ['charge_opportunistic_pct', 'Charge when idle below (%)', '60'],
  ['charge_must_pct', 'Must charge below (%)', '25'],
  ['charge_critical_pct', 'Critical below (%)', '15'],
  ['charge_reserve_pct', 'Reserve at the charger (%)', '15'],
]
const DEFAULTS = Object.fromEntries([...ENERGY, ...LEVELS].map(([k, , v]) => [k, v]))
const CAPABILITIES = [['transport', 'Transport'], ['uv_surface', 'UV surface'], ['uv_air', 'UV air']]
const EMPTY = { name: '', footprint_length_m: '', footprint_width_m: '', min_run_width_m: '', max_speed_mps: '',
  payload_kg: '0', compartments: '1', compartments_lock: false, capabilities: [], ...DEFAULTS }

function LevelsEditor({ model, onDone }) {
  const [open, setOpen] = useState(false)
  const [values, setValues] = useState({})
  const [error, setError] = useState('')
  if (!open) {
    return <button className="text-accent hover:underline text-sm" onClick={() => {
      setValues(Object.fromEntries(LEVELS.map(([k]) => [k, String(model[k])])))
      setOpen(true)
    }}>Charge levels</button>
  }
  const save = async (e) => {
    e.preventDefault()
    const res = await api.updateRobotModel(model.id, Object.fromEntries(LEVELS.map(([k]) => [k, Number(values[k])])))
    if (!res.ok) return setError(res.error)
    setOpen(false)
    onDone()
  }
  return (
    <form onSubmit={save} className="flex flex-wrap items-end gap-2 text-sm text-muted py-2">
      {LEVELS.map(([k, l]) => (
        <label key={k} className="flex flex-col">{l}
          <input aria-label={`${model.name}: ${l}`} className={`${inputCls} w-24`} type="number" step="any" min="0"
            max="100" required value={values[k]} onChange={e => setValues({ ...values, [k]: e.target.value })} />
        </label>
      ))}
      <button type="submit" className={buttonCls}>Save levels</button>
      <ErrorText error={error} />
    </form>
  )
}

export default function RobotModelsPage({ editable }) {
  const [models, setModels] = useState([])
  const [values, setValues] = useState(EMPTY)
  const [error, setError] = useState('')

  const load = useCallback(async () => {
    const res = await api.getRobotModels()
    if (res.ok) setModels(res.data)
    else setError(res.error)
  }, [])
  useEffect(() => { load() }, [load])

  const submit = async (e) => {
    e.preventDefault()
    const payload = { ...values }
    for (const [k, , type] of FIELDS) if (type === 'number') payload[k] = Number(values[k])
    for (const [k] of [...ENERGY, ...LEVELS]) payload[k] = Number(values[k])
    const res = await api.createRobotModel(payload)
    if (!res.ok) return setError(res.error)
    setError('')
    setValues(EMPTY)
    load()
  }
  const toggle = (cap) => setValues(v => ({
    ...v, capabilities: v.capabilities.includes(cap) ? v.capabilities.filter(c => c !== cap) : [...v.capabilities, cap],
  }))

  return (
    <section className="bg-surface border border-border rounded-lg p-4 space-y-3">
      <h2 className="text-sm font-semibold text-primary uppercase tracking-wide">Robot models</h2>
      <table className="w-full text-sm text-primary">
        <thead className="text-left text-muted">
          <tr>{FIELDS.map(([k, l]) => <th key={k}>{l}</th>)}<th>Locks</th><th>Can do</th><th>Battery</th><th>Charge levels</th><th /></tr>
        </thead>
        <tbody>
          {models.map(m => (
            <tr key={m.id}>
              {FIELDS.map(([k]) => <td key={k} className="py-1">{m[k]}</td>)}
              <td>{m.compartments_lock ? 'yes' : 'no'}</td>
              <td>{m.capabilities.join(', ')}</td>
              <td>{m.battery_capacity_wh} Wh</td>
              <td title="Idle below, must charge below, critical below; reserve at the charger">
                {m.charge_opportunistic_pct} / {m.charge_must_pct} / {m.charge_critical_pct}% (reserve {m.charge_reserve_pct}%)
              </td>
              <td>{editable && <LevelsEditor model={m} onDone={load} />}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {!models.length && <p className="text-sm text-muted">No robot models yet.</p>}
      {editable && (
        <form onSubmit={submit} className="flex flex-wrap items-end gap-2 border-t border-border pt-3 text-sm text-muted">
          {FIELDS.map(([k, l, type]) => (
            <label key={k} className="flex flex-col">{l}
              <input aria-label={l} className={`${inputCls} w-32`} type={type} step="any" required value={values[k]}
                onChange={e => setValues({ ...values, [k]: e.target.value })} />
            </label>
          ))}
          {[...ENERGY, ...LEVELS].map(([k, l]) => (
            <label key={k} className="flex flex-col">{l}
              <input aria-label={l} className={`${inputCls} w-32`} type="number" step="any" min="0" required
                value={values[k]} onChange={e => setValues({ ...values, [k]: e.target.value })} />
            </label>
          ))}
          <label className="flex items-center gap-1">
            <input type="checkbox" checked={values.compartments_lock}
              onChange={() => setValues(v => ({ ...v, compartments_lock: !v.compartments_lock }))} />Compartments lock
          </label>
          {CAPABILITIES.map(([k, l]) => (
            <label key={k} className="flex items-center gap-1">
              <input type="checkbox" checked={values.capabilities.includes(k)} onChange={() => toggle(k)} />{l}
            </label>
          ))}
          <button type="submit" className={buttonCls}>Add model</button>
        </form>
      )}
      <ErrorText error={error} />
    </section>
  )
}
