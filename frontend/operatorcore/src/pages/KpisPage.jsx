import { useCallback, useEffect, useState } from 'react'
import { ErrorText, buttonCls, inputCls } from '../../../shared/AppShell'
import { computeKpis, getExports, getKpis } from '../api'
import { FloorPicker } from './MapPage'

// Daily KPIs per floor (S10, FMS spec 14.2): one column per day, grouped by area. They are worked out each night
// for the day before, from the FMS's own records; "Work out again" redoes a day now. Below: the nightly exports.

const DAY_MS = 86400000
const iso = (d) => d.toISOString().slice(0, 10)
const daysAgo = (n) => iso(new Date(Date.now() - n * DAY_MS))

export function formatValue(value, unit) {
  if (value === null || value === undefined) return '–'
  if (unit === '%') return `${value.toFixed(1)}%`
  if (unit === 's') return value >= 120 ? `${(value / 60).toFixed(1)} min` : `${Math.round(value)} s`
  if (unit === 'count' || unit === 'per day') return String(Math.round(value))
  if (unit === 'h') return `${value.toFixed(1)} h`
  if (unit === 'km') return `${value.toFixed(2)} km`
  if (unit === 'min') return `${value.toFixed(0)} min`
  return value.toFixed(2)
}

const EXPORT_CLS = { loaded: 'text-success', exported: 'text-muted', failed: 'text-danger', running: 'text-warning' }

function Exports() {
  const [exports, setExports] = useState([])
  useEffect(() => { getExports().then(res => res.ok && Array.isArray(res.data) && setExports(res.data)) }, [])
  if (!exports.length) return <p className="text-xs text-muted">No nightly export has run yet.</p>
  return (
    <ul className="text-xs space-y-1" aria-label="Exports">
      {exports.slice(0, 7).map(e => (
        <li key={e.id}>
          <span className="text-primary">{e.date}</span>{' '}
          <span className={EXPORT_CLS[e.status]}>
            {e.status === 'loaded' ? 'loaded into Snowflake' : e.status === 'exported' ? 'files written (Snowflake not set up)'
              : e.status === 'failed' ? `failed: ${e.error}` : 'running'}
          </span>
          {e.files?.length ? <span className="text-muted">; {e.files.reduce((n, f) => n + f.rows, 0)} rows</span> : null}
        </li>
      ))}
    </ul>
  )
}

export default function KpisPage({ floors, floorId, onFloor }) {
  const [from, setFrom] = useState(daysAgo(14))
  const [to, setTo] = useState(daysAgo(1))
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [redo, setRedo] = useState(daysAgo(1))
  const [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    if (!floorId) return
    const res = await getKpis(floorId, from, to)
    if (!res.ok) return setError(res.error)
    setError('')
    setData(res.data)
  }, [floorId, from, to])
  useEffect(() => { load() }, [load])

  const workOut = async () => {
    setBusy(true)
    const res = await computeKpis(floorId, redo)
    setBusy(false)
    if (!res.ok) return setError(res.error)
    load()
  }

  const areas = data ? [...new Set(data.kpis.map(k => k.area))] : []
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-end gap-3 text-sm">
        <FloorPicker floors={floors} value={floorId} onChange={onFloor} />
        <label className="flex flex-col text-xs text-muted">From
          <input type="date" aria-label="From" className={inputCls} value={from} onChange={e => setFrom(e.target.value)} />
        </label>
        <label className="flex flex-col text-xs text-muted">To
          <input type="date" aria-label="To" className={inputCls} value={to} onChange={e => setTo(e.target.value)} />
        </label>
        <span className="ml-auto flex items-end gap-2">
          <input type="date" aria-label="Day to work out" className={inputCls} value={redo} onChange={e => setRedo(e.target.value)} />
          <button className={buttonCls} onClick={workOut} disabled={busy || !floorId}>{busy ? 'Working out…' : 'Work out again'}</button>
        </span>
      </div>
      <ErrorText error={error} />
      {data && data.days.length === 0 && (
        <p className="text-sm text-muted">No KPIs for these days yet. They are worked out each night for the day before; use Work out again for a day now.</p>
      )}
      {data && data.days.length > 0 && (
        <div className="bg-surface border border-border rounded-lg overflow-x-auto">
          <table className="text-sm w-full" aria-label="KPIs">
            <thead>
              <tr className="text-left text-xs text-muted">
                <th className="p-2 font-medium">KPI</th>
                {data.days.map(d => <th key={d.date} className="p-2 font-medium text-right whitespace-nowrap">{d.date}</th>)}
              </tr>
            </thead>
            {areas.map(area => (
              <tbody key={area} className="border-t border-border">
                <tr><th colSpan={data.days.length + 1} className="p-2 text-left text-xs uppercase tracking-wide text-primary">{area}</th></tr>
                {data.kpis.filter(k => k.area === area).map(k => (
                  <tr key={k.name}>
                    <td className="px-2 py-1 text-primary">{k.label}{k.snapshot ? <span className="text-muted" title="Measured as the day ended"> *</span> : null}</td>
                    {data.days.map(d => (
                      <td key={d.date} className="px-2 py-1 text-right tabular-nums" title={JSON.stringify(d.details[k.name] || {})}>
                        {formatValue(d.values[k.name], k.unit)}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            ))}
          </table>
        </div>
      )}
      <p className="text-xs text-muted">* measured as the day ended. A dash: nothing to measure that day.</p>
      <section className="space-y-1">
        <h2 className="text-sm font-medium text-primary">Nightly exports</h2>
        <Exports />
      </section>
    </div>
  )
}
