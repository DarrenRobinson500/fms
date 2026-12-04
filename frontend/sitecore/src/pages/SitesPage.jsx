import { useCallback, useEffect, useState } from 'react'
import { ErrorText, buttonCls, inputCls, linkButtonCls } from '../../../shared/AppShell'
import * as api from '../api'

// Sites, their floors, and each floor's stations, side by side: pick a site, then a floor. Records are
// added and changed here, never deleted (a station no longer used is made inactive). Those without the
// site.sites permission see everything read-only.

function Column({ title, children }) {
  return (
    <section className="bg-surface border border-border rounded-lg p-4 space-y-3">
      <h2 className="text-sm font-semibold text-primary uppercase tracking-wide">{title}</h2>
      {children}
    </section>
  )
}

function Pick({ items, selected, onPick, label }) {
  if (!items.length) return <p className="text-sm text-muted">None yet.</p>
  return (
    <ul className="space-y-1">
      {items.map(item => (
        <li key={item.id}>
          <button onClick={() => onPick(item.id)}
            className={`w-full text-left px-2 py-1 rounded text-sm ${item.id === selected ? 'bg-primary text-white' : 'text-primary hover:bg-background'}`}>
            {label(item)}
          </button>
        </li>
      ))}
    </ul>
  )
}

// A small form whose fields are [name, label, type]. Clears itself after a successful save.
function AddForm({ fields, initial, onSave, submitLabel }) {
  const [values, setValues] = useState(initial)
  const [error, setError] = useState('')
  const submit = async (e) => {
    e.preventDefault()
    const res = await onSave(values)
    if (res.ok) {
      setValues(initial)
      setError('')
    } else {
      setError(res.error)
    }
  }
  return (
    <form onSubmit={submit} className="space-y-2 border-t border-border pt-3">
      {fields.map(([name, label, type, options]) => (
        <label key={name} className="flex items-center justify-between gap-2 text-sm text-muted">
          {label}
          {options ? (
            <select aria-label={label} className={inputCls} value={values[name]}
              onChange={e => setValues({ ...values, [name]: e.target.value })}>
              {options.map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
          ) : (
            <input aria-label={label} className={`${inputCls} w-40`} type={type} step="any" value={values[name]}
              onChange={e => setValues({ ...values, [name]: e.target.value })} required={type !== 'text-optional'} />
          )}
        </label>
      ))}
      <ErrorText error={error} />
      <button type="submit" className={buttonCls}>{submitLabel}</button>
    </form>
  )
}

const num = (v) => (v === '' || v === null ? null : Number(v))

function StationRow({ station, editable, onSaved }) {
  const [editing, setEditing] = useState(false)
  const [values, setValues] = useState(station)
  const [error, setError] = useState('')
  const kindLabel = Object.fromEntries(api.STATION_KINDS)[station.kind]

  const save = async () => {
    const res = await api.updateStation(station.id, {
      name: values.name, kind: values.kind, x_m: num(values.x_m), y_m: num(values.y_m),
      theta_rad: num(values.theta_rad), is_active: values.is_active,
    })
    if (res.ok) {
      setEditing(false)
      setError('')
      onSaved()
    } else {
      setError(res.error)
    }
  }

  if (!editing) {
    return (
      <tr className={station.is_active ? '' : 'text-subtle'}>
        <td className="py-1">{station.name}</td>
        <td>{kindLabel}</td>
        <td className="text-right">{station.x_m}</td>
        <td className="text-right">{station.y_m}</td>
        <td className="text-right">{station.theta_rad}</td>
        <td>{station.is_active ? 'Yes' : 'No'}</td>
        <td>{editable && <button className={linkButtonCls} onClick={() => setEditing(true)}>Edit</button>}</td>
      </tr>
    )
  }
  const set = (k) => (e) => setValues({ ...values, [k]: e.target.value })
  return (
    <tr>
      <td><input aria-label="Name" className={`${inputCls} w-28`} value={values.name} onChange={set('name')} /></td>
      <td>
        <select aria-label="Kind" className={inputCls} value={values.kind} onChange={set('kind')}>
          {api.STATION_KINDS.map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
      </td>
      {['x_m', 'y_m', 'theta_rad'].map(k => (
        <td key={k}><input aria-label={k} type="number" step="any" className={`${inputCls} w-20`} value={values[k]} onChange={set(k)} /></td>
      ))}
      <td>
        <input aria-label="Active" type="checkbox" checked={values.is_active}
          onChange={e => setValues({ ...values, is_active: e.target.checked })} />
      </td>
      <td className="space-x-2 whitespace-nowrap">
        <button className={linkButtonCls} onClick={save}>Save</button>
        <button className={linkButtonCls} onClick={() => { setValues(station); setEditing(false) }}>Cancel</button>
        <ErrorText error={error} />
      </td>
    </tr>
  )
}

export default function SitesPage({ editable }) {
  const [sites, setSites] = useState([])
  const [floors, setFloors] = useState([])
  const [stations, setStations] = useState([])
  const [siteId, setSiteId] = useState(null)
  const [floorId, setFloorId] = useState(null)
  const [error, setError] = useState('')

  const loadSites = useCallback(async () => {
    const res = await api.getSites()
    if (!res.ok) return setError(res.error)
    setSites(res.data)
    setSiteId(current => current ?? res.data[0]?.id ?? null)
  }, [])
  const loadFloors = useCallback(async () => {
    if (!siteId) return setFloors([])
    const res = await api.getFloors(siteId)
    if (res.ok) setFloors(res.data)
  }, [siteId])
  const loadStations = useCallback(async () => {
    if (!floorId) return setStations([])
    const res = await api.getStations(floorId)
    if (res.ok) setStations(res.data)
  }, [floorId])

  useEffect(() => { loadSites() }, [loadSites])
  useEffect(() => { setFloorId(null); loadFloors() }, [loadFloors])
  useEffect(() => { loadStations() }, [loadStations])

  const after = (reload) => async (res) => {
    if (res.ok) await reload()
    return res
  }

  return (
    <div className="space-y-4">
      <ErrorText error={error} />
      {!editable && <p className="text-sm text-muted">You can look at the site set-up; changing it needs the Site admin function.</p>}
      <div className="grid grid-cols-1 lg:grid-cols-[16rem_16rem_1fr] gap-4 items-start">
        <Column title="Sites">
          <Pick items={sites} selected={siteId} onPick={setSiteId} label={s => `${s.name} (${s.time_zone})`} />
          {editable && (
            <AddForm submitLabel="Add site" initial={{ name: '', time_zone: 'Australia/Sydney' }}
              fields={[['name', 'Name', 'text'], ['time_zone', 'Time zone', 'text']]}
              onSave={v => api.createSite(v).then(after(loadSites))} />
          )}
        </Column>
        <Column title="Floors">
          {siteId ? (
            <>
              <Pick items={floors} selected={floorId} onPick={setFloorId}
                label={f => `${f.name} (level ${f.level}) · ${f.station_count} stations`} />
              {editable && (
                <AddForm submitLabel="Add floor" initial={{ name: '', level: '' }}
                  fields={[['name', 'Name', 'text'], ['level', 'Level', 'number']]}
                  onSave={v => api.createFloor({ site: siteId, name: v.name, level: num(v.level) }).then(after(loadFloors))} />
              )}
            </>
          ) : <p className="text-sm text-muted">Pick a site.</p>}
        </Column>
        <Column title="Stations">
          {floorId ? (
            <>
              <table className="w-full text-sm text-primary">
                <thead className="text-left text-muted">
                  <tr><th>Name</th><th>Kind</th><th className="text-right">x (m)</th><th className="text-right">y (m)</th>
                    <th className="text-right">Heading (rad)</th><th>Active</th><th /></tr>
                </thead>
                <tbody>
                  {stations.map(s => <StationRow key={s.id} station={s} editable={editable} onSaved={loadStations} />)}
                </tbody>
              </table>
              {!stations.length && <p className="text-sm text-muted">No stations on this floor yet.</p>}
              {editable && (
                <AddForm submitLabel="Add station" initial={{ name: '', kind: 'pickup', x_m: '', y_m: '', theta_rad: '0' }}
                  fields={[['name', 'Name', 'text'], ['kind', 'Kind', null, api.STATION_KINDS],
                    ['x_m', 'x (m)', 'number'], ['y_m', 'y (m)', 'number'], ['theta_rad', 'Heading (rad)', 'number']]}
                  onSave={v => api.createStation({ floor: floorId, name: v.name, kind: v.kind, x_m: num(v.x_m),
                    y_m: num(v.y_m), theta_rad: num(v.theta_rad) }).then(after(() => Promise.all([loadStations(), loadFloors()])))} />
              )}
            </>
          ) : <p className="text-sm text-muted">Pick a floor.</p>}
        </Column>
      </div>
    </div>
  )
}
