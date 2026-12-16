import { useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { ErrorText, buttonCls, inputCls, linkButtonCls } from '../../../shared/AppShell'
import * as api from '../api'
import { AddPlanButton, PlanSize, usePlan } from '../components/FloorPlan'
import GraphDrawing from '../components/GraphDrawing'
import PublishButton from '../components/PublishButton'
import { Splitter, useWidth } from '../components/Splitter'
import VersionTablets from '../components/VersionTablets'
import { isAligned, originOf } from '../plan'
import { useGraphText } from '../useGraphText'
import { isBehind, nextNumber, statusOf } from '../versions'
import { Preview } from './MapsPage'

// Sites, their floors and each floor's stations as one tree, as blue's risk hierarchy (riskcore
// RiskHierarchyPage) shows risks. It opens as a list of sites; the arrow opens a row, and a click on the row
// selects it: a floor shows its map, a station shows where it is on that map and its details to change.
// Records are added and changed here, never deleted (a station no longer used is made inactive). Those
// without the site.sites permission see everything read-only. The page this replaced is SitesPage, at
// /sites-old.
//
// The rows opened and the one selected are kept in this browser, so coming back finds the same place.

const KIND_LABEL = Object.fromEntries(api.STATION_KINDS)
const TREE_WIDTH = 520   // pixels, until the user drags the divider
const PLACE_KEY = 'fms.sites.place'
const readPlace = () => {
  try { return JSON.parse(localStorage.getItem(PLACE_KEY)) || {} } catch { return {} }
}
const num = (v) => (v === '' || v === null ? null : Number(v))
const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`
const stationPayload = (v) => ({ name: v.name, kind: v.kind, x_m: num(v.x_m), y_m: num(v.y_m), theta_rad: num(v.theta_rad) })

function Pill({ children }) {
  return <span className="text-xs px-1.5 py-0.5 rounded-full bg-background border border-border text-muted shrink-0">{children}</span>
}

// One row of the tree. onToggle: none for a row with nothing inside it.
function Row({ name, open, onToggle, selected, onSelect, dim, children }) {
  return (
    <div className={`flex items-center gap-2 px-2 rounded ${selected ? 'bg-accent/10 ring-1 ring-inset ring-accent' : 'hover:bg-background'}`}>
      {onToggle ? (
        <button aria-label={`${open ? 'Close' : 'Open'} ${name}`} aria-expanded={open} onClick={onToggle}
          className={`shrink-0 w-5 h-5 flex items-center justify-center text-subtle hover:text-primary transition-transform ${open ? '' : '-rotate-90'}`}>
          <svg aria-hidden="true" viewBox="0 0 10 6" className="w-2.5 h-2.5 fill-current"><path d="M0 0l5 6 5-6z" /></svg>
        </button>
      ) : <span className="shrink-0 w-5" />}
      <button aria-pressed={selected} onClick={onSelect} className="flex-1 min-w-0 flex flex-wrap items-center gap-2 py-1.5 text-left">
        <span className={`text-sm ${dim ? 'text-subtle' : 'text-primary'}`}>{name}</span>
        {children}
      </button>
    </div>
  )
}

const Branch = ({ children }) => <div className="ml-4 pl-4 border-l border-border space-y-1">{children}</div>

function Field({ label, children }) {
  return <label className="flex flex-col gap-1 text-xs text-muted">{label}{children}</label>
}

// fields: [name, label, type, width], where a type that is a list is a choice of [value, label].
function Fields({ fields, values, onChange }) {
  return fields.map(([name, label, type, width]) => {
    const props = { value: values[name], onChange: e => onChange({ ...values, [name]: e.target.value }) }
    return (
      <Field key={name} label={label}>
        {Array.isArray(type) ? (
          <select className={inputCls} {...props}>{type.map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>
        ) : (
          <input type={type} step="any" required className={`${inputCls} ${width}`} {...props} />
        )}
      </Field>
    )
  })
}

const SITE_FIELDS = [['name', 'Name', 'text', 'w-40'], ['time_zone', 'Time zone', 'text', 'w-40']]
const FLOOR_FIELDS = [['name', 'Name', 'text', 'w-40'], ['level', 'Level', 'number', 'w-20']]
const STATION_FIELDS = [['name', 'Name', 'text', 'w-32'], ['kind', 'Kind', api.STATION_KINDS],
  ['x_m', 'x (m)', 'number', 'w-20'], ['y_m', 'y (m)', 'number', 'w-20'], ['theta_rad', 'Heading (rad)', 'number', 'w-24']]

// "+ Add floor" at the end of its level of the tree; a click opens the form there. Stations are not added in the
// tree: they are made from nodes on the map (components/NodeStation).
function Adder({ what, fields, initial, onSave }) {
  const [open, setOpen] = useState(false)
  const [values, setValues] = useState(initial)
  const [error, setError] = useState('')
  const close = () => { setOpen(false); setValues(initial); setError('') }
  const submit = async (e) => {
    e.preventDefault()
    const res = await onSave(values)
    if (!res.ok) return setError(res.error)
    setValues(initial)
    setError('')
    setOpen(false)
  }
  if (!open) return <button className={`${linkButtonCls} px-2 py-1`} onClick={() => setOpen(true)}>+ Add {what}</button>
  return (
    <form onSubmit={submit} aria-label={`New ${what}`} className="p-2 space-y-2 bg-background border border-border rounded">
      <div className="flex flex-wrap items-end gap-2">
        <Fields fields={fields} values={values} onChange={setValues} />
        <button type="submit" className={buttonCls}>Add {what}</button>
        <button type="button" className={`${linkButtonCls} py-1.5`} onClick={close}>Cancel</button>
      </div>
      <ErrorText error={error} />
    </form>
  )
}

// beside, action: what is next to the title and at the right of its row, if anything.
function Panel({ title, beside, action, children }) {
  return (
    <section aria-label={title} className="bg-surface border border-border rounded-lg p-4 space-y-3">
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="text-sm font-semibold text-primary">{title}</h2>
        {beside}
        {action && <div className="ml-auto">{action}</div>}
      </div>
      {children}
    </section>
  )
}

// Shows and hides the drawing buttons. Hiding them keeps what is drawn, so it says if that is not saved.
function EditToggle({ on, onChange, unsaved }) {
  return (
    <div className="flex items-center gap-2 text-xs text-muted">
      {!on && unsaved && <span>Not saved</span>}
      <button aria-pressed={on} onClick={() => onChange(!on)} title={on ? 'Hide the drawing buttons' : 'Draw on this map'}
        className={`px-2 py-0.5 rounded border ${on ? 'border-accent bg-accent/10 text-primary' : 'border-transparent text-subtle hover:text-primary hover:border-border'}`}>Edit</button>
    </div>
  )
}

// The panel of a floor: tablets of its versions, children, then the map of the version chosen (the published one, or
// the draft if none is, until another is) over its floor plan if it has one. stations: the floor's. station: ringed
// on it. canMap: may change maps (site.maps): add a floor image and give it its size, and draw the route graph on the
// draft, once Edit is on (it goes off on a save, and whenever a version or floor is opened). No other version can be
// changed. canPublish: may publish the draft (site.map_publish). onAddStation, onMoveStation: for making a node a station
// (components/NodeStation). onUnsaved(bool): whether there is drawing that is not saved.
function FloorMap({ title, floor, stations, station, canMap, canPublish, onAddStation, onMoveStation, onUnsaved, children }) {
  const navigate = useNavigate()
  const [plan, setPlan] = usePlan(floor.id)
  const [sizing, setSizing] = useState(false)
  const [editing, setEditing] = useState(false)
  const [saves, setSaves] = useState(0)
  const [state, setState] = useState({ loading: true })   // { version, versions, graph } shown, or { error }
  const [typed, setTyped] = useState(null)                // the graph as drawn since
  const [refused, setRefused] = useState('')
  const asked = useRef(0)

  // Shows the version pick chooses from the floor's: the latest asked for wins.
  const show = async (pick) => {
    const n = ++asked.current
    const load = async () => {
      const res = await api.getVersions(floor.id)
      if (!res.ok) return { error: res.error }
      const version = pick(res.data)
      if (!version) return { versions: res.data }
      const graph = await api.getGraph(version.id)
      return graph.ok ? { version, versions: res.data, graph: graph.data } : { error: graph.error }
    }
    const next = await load()
    if (n !== asked.current) return
    setTyped(null)
    setState(next)
  }
  const showCurrent = () => show(all => all.find(v => v.is_current) || all[0])
  useEffect(() => {
    setSizing(false)
    setEditing(false)
    setRefused('')
    setState({ loading: true })
    showCurrent()
    return () => { asked.current += 1 }
  }, [floor.id]) // eslint-disable-line react-hooks/exhaustive-deps

  const { loading, error, version, versions = [], graph } = state
  const drafting = canMap && version?.status === 'draft'
  const yaml = useGraphText(drafting ? { ...version, zones: graph?.zones } : null, setTyped, () => { setEditing(false); setSaves(n => n + 1) })
  const unsaved = drafting && yaml.changed
  useEffect(() => {
    onUnsaved(unsaved)
    return () => onUnsaved(false)
  }, [unsaved, onUnsaved])

  const choose = (v) => {
    if (v.id === version?.id) return
    if (unsaved && !window.confirm('The drawing on this draft is not saved. Leave it without saving?')) return
    setRefused('')
    setEditing(false)
    show(all => all.find(other => other.id === v.id) || all.find(other => other.is_current) || all[0])
  }
  // Publishing makes the next draft, so this is for a floor with none: never published, or its draft was deleted.
  const addDraft = async () => {
    const from = versions.find(v => v.is_current)
    const res = await (from ? api.newDraft(from.id, '') : api.startWithoutScan(floor.id, ''))
    if (!res.ok) return setRefused(res.error)
    choose(res.data)
  }

  const panel = (body, head) => <Panel title={title} {...head}>{children}{body}</Panel>
  if (loading) return panel(<p className="text-sm text-muted">Loading the map…</p>)
  if (error) return panel(<ErrorText error={error} />)
  const drawn = typed || graph
  if (sizing && plan) {
    return panel(
      <PlanSize key={plan.sha256} floorId={floor.id} plan={plan} origin={originOf(version)}
        onCancel={() => setSizing(false)} onSaved={p => { setPlan(p); setSizing(false) }}
        preview={p => <Preview version={version} graph={drawn} stations={stations} plan={p} title="Floor plan" />} />,
    )
  }
  const sizeIt = plan && !isAligned(plan) && (
    <div className="flex items-center gap-3 text-sm text-muted">
      <p>The floor image needs its size before it is shown.</p>
      {canMap && <button className={buttonCls} onClick={() => setSizing(true)}>Set its size</button>}
    </div>
  )
  if (!version && !isAligned(plan)) {
    return panel(sizeIt || (
      <div className="space-y-3">
        <p className="text-sm text-muted">No map for this floor yet.</p>
        {canMap && <AddPlanButton floorId={floor.id} onPlan={p => { setPlan(p); setSizing(true) }} />}
      </div>
    ))
  }
  const ring = (r) => station && (
    <circle data-testid="station-ring" cx={station.x_m} cy={-station.y_m} r={r * 4} fill="none" stroke="#b45309" strokeWidth={r} pointerEvents="none">
      <title>{station.name}</title>
    </circle>
  )
  const preview = ({ overlay, ...drawing } = {}) => (
    <Preview version={version} graph={drawn} plan={plan} stations={stations} title={`Map of ${floor.name}`} {...drawing}
      overlay={(r, byKey) => <>{ring(r)}{overlay?.(r, byKey)}</>} />
  )
  const current = versions.find(v => v.is_current)
  const status = version && statusOf(version)
  const behind = status === 'Draft' && isBehind(version, versions)
    ? `This draft was not started from v${current.number}: publishing it would undo what v${current.number} changed.` : ''
  const link = 'text-accent hover:underline'
  return panel(
    <>
      {sizeIt}
      {editing && drafting && yaml.ready
        ? <GraphDrawing key={version.id} graph={drawn} stations={stations || []} yaml={yaml} preview={preview}
            onAddStation={onAddStation} onMoveStation={onMoveStation} />
        : preview()}
      {drafting && yaml.changed && yaml.errors.length > 0 && (
        <ul className="text-sm text-danger" aria-label="Problems">{yaml.errors.map((p, i) => <li key={i}>{p.message}</li>)}</ul>
      )}
      <ErrorText error={refused || (drafting && yaml.error)} />
      <p className="text-xs text-muted">
        {!version ? 'Floor plan only: this floor has no map yet'
          : status === 'Published' ? `The live map, v${version.number}. It cannot be changed: edit the draft`
            : status === 'Superseded' ? `An earlier map, v${version.number}, no longer in use. It cannot be changed`
              : current ? `A draft. The live map, v${current.number}, stays in use until this is published on the Maps page`
                : 'A draft: no map is published for this floor yet'}
        {canMap && isAligned(plan) && <> · <button className={link} onClick={() => setSizing(true)}>Change the image&apos;s size</button></>}
        {version && !unsaved && (
          <> · <button className={link} onClick={() => navigate(`/maps?site=${floor.site}&floor=${floor.id}&version=${version.id}`)}>Open on the Maps page</button></>
        )}
      </p>
      {behind && <p className="text-xs text-warning">{behind}</p>}
    </>,
    {
      beside: (
        <>
          <VersionTablets versions={versions} selected={version?.id} onSelect={choose} onNewDraft={canMap ? addDraft : null} />
          {canPublish && status === 'Draft' && (
            <PublishButton key={version.id} version={version} number={nextNumber(versions)} unsaved={unsaved} behind={behind}
              recheck={`${saves} ${JSON.stringify(stations)}`} onPublished={() => { setEditing(false); showCurrent() }} />
          )}
        </>
      ),
      action: drafting && <EditToggle on={editing} onChange={setEditing} unsaved={unsaved} />,
    },
  )
}

function StationDetail({ station, editable, onSaved }) {
  const [values, setValues] = useState(station)
  const [error, setError] = useState('')
  const changed = [...STATION_FIELDS.map(f => f[0]), 'is_active'].some(k => String(values[k]) !== String(station[k]))
  const save = async (e) => {
    e.preventDefault()
    const res = await api.updateStation(station.id, { ...stationPayload(values), is_active: values.is_active })
    if (!res.ok) return setError(res.error)
    setError('')
    setValues(res.data)
    onSaved()
  }
  return (
    <form onSubmit={save} aria-label="Station details" className="space-y-2">
      <fieldset disabled={!editable} className="flex flex-wrap items-end gap-2">
        <Fields fields={STATION_FIELDS} values={values} onChange={setValues} />
        <label className="flex items-center gap-1 text-sm text-muted py-1.5">
          <input type="checkbox" checked={values.is_active} onChange={e => setValues({ ...values, is_active: e.target.checked })} />
          Active
        </label>
        {editable && <button type="submit" className={buttonCls} disabled={!changed}>Save</button>}
        {editable && changed && (
          <button type="button" className={`${linkButtonCls} py-1.5`} onClick={() => { setValues(station); setError('') }}>Cancel</button>
        )}
      </fieldset>
      <ErrorText error={error} />
    </form>
  )
}

export default function SiteHierarchyPage({ editable, canMap = false, canPublish = false }) {
  const [sites, setSites] = useState(null)
  const [floors, setFloors] = useState([])
  const [stations, setStations] = useState({})   // by floor, read when the floor is first opened
  const [open, setOpen] = useState(() => readPlace().open || {})   // { 'site-1': true, 'floor-10': true }
  const [selected, setSelected] = useState(() => readPlace().selected || { kind: null, id: null })   // a station has its floor too
  const [error, setError] = useState('')
  const [treeWidth, setTreeWidth] = useWidth('fms.sites.treeWidth', TREE_WIDTH, 280, 1200)

  const loadSites = useCallback(async () => {
    const res = await api.getSites()
    if (res.ok) setSites(res.data)
    else setError(res.error)
  }, [])
  const loadFloors = useCallback(async () => {
    const res = await api.getAllFloors()
    if (res.ok) setFloors(res.data)
    else setError(res.error)
    return res.ok ? res.data : []
  }, [])
  const loadStations = async (floorId) => {
    const res = await api.getStations(floorId)
    if (res.ok) setStations(all => ({ ...all, [floorId]: res.data }))
    else setError(res.error)
  }
  useEffect(() => {
    loadSites()
    // The stations of the floors left open, and of the station left selected, if those floors are still there.
    loadFloors().then(found => {
      const wanted = found.filter(f => open[`floor-${f.id}`] || (selected.kind === 'station' && selected.floor === f.id)
        || (selected.kind === 'floor' && selected.id === f.id))
      wanted.forEach(f => loadStations(f.id))
    })
  }, [loadSites, loadFloors]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    try { localStorage.setItem(PLACE_KEY, JSON.stringify({ open, selected })) } catch { /* storage unavailable */ }
  }, [open, selected])

  const toggle = (key) => setOpen(all => ({ ...all, [key]: !all[key] }))
  const toggleFloor = (id) => {
    if (!open[`floor-${id}`]) loadStations(id)
    toggle(`floor-${id}`)
  }
  const isSelected = (kind, id) => selected.kind === kind && selected.id === id
  // Another floor's map takes the place of this one's, with any drawing on it that is not saved: asked first.
  const unsaved = useRef(false)
  const onUnsaved = useCallback((is) => { unsaved.current = is }, [])
  const select = (kind, id, floor) => {
    const next = kind === 'floor' ? id : floor
    const now = selected.kind === 'floor' ? selected.id : selected.floor
    if (unsaved.current && next !== now && !window.confirm('The drawing on this floor is not saved. Leave it without saving?')) return
    setSelected({ kind, id, floor })
    if (kind === 'floor' && !stations[id]) loadStations(id)   // they are drawn on its map
  }

  // After an add: read the lists again, then select what was added.
  const added = (kind, reload) => async (res) => {
    if (res.ok) {
      await reload()
      select(kind, res.data.id, res.data.floor)
    }
    return res
  }

  const station = selected.kind === 'station' ? Object.values(stations).flat().find(s => s.id === selected.id) : null
  const floor = floors.find(f => f.id === (station ? station.floor : selected.kind === 'floor' ? selected.id : null))
  const site = selected.kind === 'site' ? sites?.find(s => s.id === selected.id) : null
  // Making a node a station, from the drawing: the station is the floor's at once, and the drawing stays as it is.
  const addStation = async (values) => {
    const res = await api.createStation({ floor: floor.id, ...values })
    if (res.ok) await Promise.all([loadStations(floor.id), loadFloors()])
    return res
  }
  const moveStation = async (s, x, y) => {
    const res = await api.updateStation(s.id, { x_m: x, y_m: y })
    if (res.ok) await loadStations(s.floor)
    return res
  }
  const floorsOf = (siteId) => floors.filter(f => f.site === siteId).sort((a, b) => a.level - b.level)

  return (
    <div className="space-y-4">
      <ErrorText error={error} />
      {!editable && <p className="text-sm text-muted">You can look at the site set-up; changing it needs the Site admin function.</p>}
      {/* Side by side on a wide window, with a divider to drag; one above the other on a narrow one. */}
      <div className="flex flex-col lg:flex-row gap-4 lg:gap-1.5 lg:min-h-[calc(100vh-9rem)]">
        <div style={{ '--tree-width': `${treeWidth}px` }} className="lg:w-[var(--tree-width)] lg:max-w-[75%] shrink-0">
          <Panel title="Sites">
            <div className="space-y-1">
              {!sites && !error && <p className="text-sm text-muted">Loading…</p>}
              {sites?.length === 0 && <p className="text-sm text-muted">No sites yet.</p>}
              {sites?.map(s => (
                <div key={s.id} className="space-y-1">
                  <Row name={s.name} open={!!open[`site-${s.id}`]} onToggle={() => toggle(`site-${s.id}`)}
                    selected={isSelected('site', s.id)} onSelect={() => select('site', s.id)}>
                    <Pill>{plural(floorsOf(s.id).length, 'floor')}</Pill>
                  </Row>
                  {open[`site-${s.id}`] && (
                    <Branch>
                      {!floorsOf(s.id).length && <p className="px-2 py-1 text-sm text-muted">No floors yet.</p>}
                      {floorsOf(s.id).map(f => (
                        <div key={f.id} className="space-y-1">
                          <Row name={f.name} open={!!open[`floor-${f.id}`]} onToggle={() => toggleFloor(f.id)}
                            selected={isSelected('floor', f.id)} onSelect={() => select('floor', f.id)}>
                            <Pill>Level {f.level}</Pill>
                            <Pill>{plural(f.station_count, 'station')}</Pill>
                          </Row>
                          {open[`floor-${f.id}`] && (
                            <Branch>
                              {!stations[f.id] && <p className="px-2 py-1 text-sm text-muted">Loading…</p>}
                              {stations[f.id]?.length === 0 && <p className="px-2 py-1 text-sm text-muted">No stations yet.</p>}
                              {stations[f.id]?.map(t => (
                                <Row key={t.id} name={t.name} dim={!t.is_active} selected={isSelected('station', t.id)}
                                  onSelect={() => select('station', t.id, f.id)}>
                                  <Pill>{KIND_LABEL[t.kind] || t.kind}</Pill>
                                  {!t.is_active && <Pill>Inactive</Pill>}
                                </Row>
                              ))}
                            </Branch>
                          )}
                        </div>
                      ))}
                      {editable && (
                        <Adder what="floor" fields={FLOOR_FIELDS} initial={{ name: '', level: '' }}
                          onSave={v => api.createFloor({ site: s.id, name: v.name, level: num(v.level) }).then(added('floor', loadFloors))} />
                      )}
                    </Branch>
                  )}
                </div>
              ))}
              {editable && sites && (
                <Adder what="site" fields={SITE_FIELDS} initial={{ name: '', time_zone: 'Australia/Sydney' }}
                  onSave={v => api.createSite(v).then(added('site', loadSites))} />
              )}
            </div>
          </Panel>
        </div>
        <div className="hidden lg:flex">
          <Splitter width={treeWidth} setWidth={setTreeWidth} side="left" initial={TREE_WIDTH} label="Resize the list of sites" />
        </div>
        <div className="flex-1 min-w-0">
          {site && (
            <Panel title={site.name}>
              <p className="text-sm text-muted">Time zone {site.time_zone} · {plural(floorsOf(site.id).length, 'floor')}</p>
              <p className="text-sm text-muted">Open the site and select a floor to see its map.</p>
            </Panel>
          )}
          {floor && (
            <FloorMap title={station ? `${station.name} · ${floor.name}` : `${floor.name} · level ${floor.level}`}
              floor={floor} stations={stations[floor.id]} station={station} canMap={canMap} canPublish={canPublish} onUnsaved={onUnsaved}
              onAddStation={editable ? addStation : undefined} onMoveStation={editable ? moveStation : undefined}>
              {station && <StationDetail key={`${station.id} ${station.updated_at}`} station={station} editable={editable} onSaved={() => loadStations(floor.id)} />}
            </FloorMap>
          )}
          {!site && !floor && <p className="p-4 text-sm text-muted">Select a floor to see its map.</p>}
        </div>
      </div>
    </div>
  )
}
