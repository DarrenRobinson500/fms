import { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { ErrorText, buttonCls, fileInputCls, inputCls, linkButtonCls } from '../../../shared/AppShell'
import { labelBounds } from '../../../shared/mapLabels'
import * as api from '../api'
import { PlanControls, PlanSize, useImage, usePlan } from '../components/FloorPlan'
import GraphDrawing from '../components/GraphDrawing'
import ScanPanel from '../components/ScanPanel'
import { corners, isAligned, originOf, svgTransform } from '../plan'
import { useGraphText } from '../useGraphText'
import { statusOf } from '../versions'

// Maps, floor by floor: each floor's versions, a preview of the chosen one (grid, route graph, zones), what
// the checks found, and what can be done with it. A draft is made from a ROS map upload or copied from a
// version; its route graph is drawn on the preview (components/GraphDrawing) or, with its zones, edited as YAML (apps.map.graph_yaml: written as a simulator floor
// writes its graph), checked as it is typed with each problem on its line, and drawn in the preview before
// it is saved. Saving to the draft is a deliberate, audited step. Publishing needs site.map_publish, and so
// does rolling back to an earlier version.
//
// A floor may also have a plan: a picture shown behind the map once it has a size (components/FloorPlan).

// Monaco is loaded only when the editor is shown.
const YamlEditor = lazy(() => import('../components/YamlEditor'))

const LEVEL_CLS = { error: 'text-danger', warning: 'text-warning', info: 'text-muted' }
const ZONE_FILL = { keep_out: '#dc2626', slow: '#f59e0b', no_stop: '#7c3aed', one_way: '#2563eb',
  uv_permitted: '#16a34a', uv_prohibited: '#be185d' }

function Panel({ title, children }) {
  return (
    <section className="bg-surface border border-border rounded-lg p-4 space-y-3">
      <h2 className="text-sm font-semibold text-primary uppercase tracking-wide">{title}</h2>
      {children}
    </section>
  )
}

const label = (v) => (v.status === 'published' ? `v${v.number}` : `Draft ${v.id}`)

// Metres in the site frame, y up; SVG's y runs down, so y is drawn as -y.
// grid: false for a floor with no grid image yet (a scenario being written); title names it for screen readers.
// plan: the floor's plan, drawn behind everything once it has a size; the robots' scan is then shown only if asked for
// (showScan). stations: the floor's, so those on no node of the graph are drawn too. version may be null when
// there is a plan or stations to draw. svgProps(r): handlers for the drawing, where r is a twenty-fifth or so of
// what is easy to click on; hold: keep the view as it is while something is dragged. extent: more points ({ x, y })
// the view must take in, such as a robot's scan as it grows.
export function Preview({ version, graph, findings, overlay, grid = true, title, plan, showScan = false, stations, svgProps, hold = false, extent }) {
  const view = useRef(null)
  const planShown = isAligned(plan)
  const scan = grid && version?.width_cells > 0 && (!planShown || showScan)
  const src = useImage(scan ? api.gridUrl(version.id) : null)
  const planSrc = useImage(planShown ? api.planImageUrl(plan.floor, plan.sha256) : null)
  const flagged = useMemo(() => {
    const nodes = new Set()
    const edges = new Set()
    for (const f of findings || []) {
      if (f.level === 'info') continue
      ;(f.refs?.nodes || []).forEach(n => nodes.add(n))
      ;(f.refs?.edges || []).forEach(e => edges.add(e))
    }
    return { nodes, edges }
  }, [findings])
  const nodes = graph?.nodes || []
  const onGraph = new Set(nodes.map(n => n.station).filter(Boolean))
  const loose = (stations || []).filter(s => s.is_active && !onGraph.has(s.name))
  if (!version && !planShown && !loose.length && !extent?.length) return null
  const res = version?.resolution_m || 0
  const gw = (version?.width_cells || 0) * res
  const gh = (version?.height_cells || 0) * res
  const ends = [
    ...(gw ? [{ x: version.origin_x_m, y: version.origin_y_m }, { x: version.origin_x_m + gw, y: version.origin_y_m + gh }] : []),
    ...(planShown ? corners(plan) : []), ...nodes.concat(loose).map(n => ({ x: n.x_m, y: n.y_m })), ...(extent || []),
  ]
  if (!ends.length && svgProps) ends.push({ x: 0, y: 0 }, { x: 20, y: 10 })   // somewhere to start drawing
  if (!ends.length) return <p className="text-sm text-muted">Nothing to draw yet: add nodes to the route graph below, or a floor plan.</p>
  const xs = ends.map(p => p.x)
  const ys = ends.map(p => p.y)
  const minX = Math.min(...xs) - 0.5
  const maxX = Math.max(...xs) + 0.5
  const minY = Math.min(...ys) - 0.5
  const maxY = Math.max(...ys) + 0.5
  const byKey = Object.fromEntries(nodes.map(n => [n.key, n]))
  const r = hold && view.current ? view.current.r : Math.max((maxX - minX) / 150, 0.05)
  const labels = nodes.map(n => ({ key: n.key, text: n.station || n.key, x: n.x_m + r * 2, y: n.y_m + r * 2, size: r * 5 }))
    .concat(loose.map(s => ({ key: `station-${s.id}`, text: s.name, x: s.x_m + r * 2, y: s.y_m + r * 2, size: r * 5 })))
  const reach = labelBounds(labels)
  const right = Math.max(maxX, reach.maxX)
  const top = Math.max(maxY, reach.maxY)
  const bottom = Math.min(minY, reach.minY)
  if (!hold || !view.current) view.current = { r, box: `${minX} ${-top} ${right - minX} ${top - bottom}` }
  return (
    <svg role="img" aria-label={title || (version ? `Map ${label(version)}` : 'Floor plan')} className="w-full max-h-[32rem] bg-background border border-border rounded"
      viewBox={view.current.box} {...(svgProps ? svgProps(r) : {})}>
      {src && <image href={src} x={version.origin_x_m} y={-(version.origin_y_m + gh)} width={gw} height={gh}
        preserveAspectRatio="none" style={{ imageRendering: 'pixelated' }} />}
      {planShown && planSrc && <image data-testid="floor-plan" href={planSrc} width={plan.width_px} height={plan.height_px} transform={svgTransform(plan)}
        style={{ mixBlendMode: 'multiply' }} />}
      {(graph?.zones || []).map(z => (
        <polygon key={z.name} points={(z.polygon.coordinates[0] || []).map(([x, y]) => `${x},${-y}`).join(' ')}
          fill={ZONE_FILL[z.kind] || '#64748b'} fillOpacity="0.25" stroke={ZONE_FILL[z.kind] || '#64748b'} strokeWidth={r / 2}>
          <title>{`${z.name} (${z.kind})`}</title>
        </polygon>
      ))}
      {(graph?.edges || []).map(e => {   // each path drawn as wide as it is, under its centre line
        const a = byKey[e.from]
        const b = byKey[e.to]
        if (!a || !b || !(e.width_m > 0)) return null
        return <line key={`w${e.from}-${e.to}`} x1={a.x_m} y1={-a.y_m} x2={b.x_m} y2={-b.y_m} stroke="#dbeafe"
          strokeOpacity="0.7" strokeWidth={e.width_m} strokeLinecap="round" />
      })}
      {(graph?.edges || []).map(e => {
        const a = byKey[e.from]
        const b = byKey[e.to]
        if (!a || !b) return null
        const bad = flagged.edges.has(`${e.from}-${e.to}`)
        return (
          <line key={`${e.from}-${e.to}`} x1={a.x_m} y1={-a.y_m} x2={b.x_m} y2={-b.y_m}
            stroke={bad ? '#dc2626' : '#2563eb'} strokeWidth={r * 0.8} strokeDasharray={e.one_way ? `${r * 2} ${r}` : undefined}>
            <title>{`${e.from} ${e.one_way ? '→' : '↔'} ${e.to}: ${e.width_m} m wide`}</title>
          </line>
        )
      })}
      {nodes.map(n => (
        <g key={n.key}>
          <circle cx={n.x_m} cy={-n.y_m} r={n.station ? r * 2 : r * 1.3}
            fill={flagged.nodes.has(n.key) ? '#dc2626' : n.station ? '#16a34a' : '#1e293b'}>
            <title>{n.station ? `${n.key}: ${n.station}` : n.key}</title>
          </circle>
        </g>
      ))}
      {loose.map(s => (
        <circle key={s.id} data-testid={`loose-${s.name}`} cx={s.x_m} cy={-s.y_m} r={r * 1.7} fill="#ffffff" stroke="#16a34a" strokeWidth={r * 0.7}>
          <title>{`${s.name}: not on the route graph`}</title>
        </circle>
      ))}
      {labels.map(l => (
        <text key={l.key} x={l.x} y={-l.y} fontSize={l.size} fill="#1e293b" stroke={planShown ? '#ffffff' : undefined}
          strokeWidth={planShown ? r * 0.8 : undefined} paintOrder="stroke">{l.text}</text>
      ))}
      {overlay && overlay(r, byKey)}
    </svg>
  )
}

function Findings({ checks }) {
  if (!checks) return <p className="text-sm text-muted">Checking…</p>
  const { summary, findings } = checks
  return (
    <div className="space-y-2">
      <p className="text-sm text-primary">
        {summary.error} error(s), {summary.warning} warning(s), {summary.info} note(s)
        {checks.zones_changed && ' · zones differ from the current version'}
      </p>
      <ul className="space-y-1 text-sm">
        {findings.map((f, i) => (
          <li key={i} className={LEVEL_CLS[f.level]}><span className="font-medium capitalize">{f.level}:</span> {f.message}</li>
        ))}
      </ul>
    </div>
  )
}

// draft: the draft being looked at, which the scan can go into (it keeps its route graph). unpublished: the floor has
// nothing published, so a draft may be started before there is a scan.
function UploadForm({ floorId, draft, unpublished, onDone }) {
  const [intoDraft, setIntoDraft] = useState(false)
  const needed = draft && !draft.width_cells   // a draft with no scan: the scan is most likely for it
  useEffect(() => { setIntoDraft(!!needed) }, [draft?.id, needed])
  const [yamlFile, setYamlFile] = useState(null)
  const [imageFile, setImageFile] = useState(null)
  const [reason, setReason] = useState('')
  const [error, setError] = useState('')
  const submit = async (e) => {
    e.preventDefault()
    finish(draft && intoDraft ? await api.putGrid(draft.id, yamlFile, imageFile, reason)
      : await api.uploadVersion(floorId, yamlFile, imageFile, reason))
  }
  const finish = (res) => {
    if (!res.ok) return setError(res.error)
    setError('')
    setReason('')
    onDone(res.data)
  }
  return (
    <form onSubmit={submit} className="space-y-2 border-t border-border pt-3 text-sm text-muted">
      <p>Robot&apos;s scan: a ROS map (the YAML file and the PGM or PNG it names). It makes a new draft.</p>
      <label className="flex items-center gap-2"><span className="w-16 shrink-0">YAML file</span>
        <input aria-label="YAML file" type="file" accept=".yaml,.yml" required className={`${fileInputCls} min-w-0 flex-1`}
        onChange={e => setYamlFile(e.target.files[0])} /></label>
      <label className="flex items-center gap-2"><span className="w-16 shrink-0">Image</span>
        <input aria-label="Image" type="file" accept=".pgm,.png" required className={`${fileInputCls} min-w-0 flex-1`}
        onChange={e => setImageFile(e.target.files[0])} /></label>
      <input aria-label="Reason" placeholder="Why (for example: re-scan after the ward refit)" className={`${inputCls} w-full`}
        value={reason} onChange={e => setReason(e.target.value)} />
      {draft && (
        <label className="flex items-center gap-1">
          <input type="checkbox" checked={intoDraft} onChange={e => setIntoDraft(e.target.checked)} />
          Put it in {label(draft)}, keeping its route graph
        </label>
      )}
      <ErrorText error={error} />
      <div className="flex items-center gap-3">
        <button type="submit" className={buttonCls}>Upload</button>
        {unpublished && !draft && (
          <button type="button" className={linkButtonCls} onClick={async () => finish(await api.startWithoutScan(floorId, reason))}>
            No scan yet: start a draft without one</button>
        )}
      </div>
    </form>
  )
}

// The text itself. editable: a draft, for someone who may change maps; otherwise read-only.
function GraphEditor({ version, editable, yaml }) {
  const { text, type, errors, changed, reason, setReason, error, setError } = yaml
  const [goTo, setGoTo] = useState(null)
  const [schema, setSchemaJson] = useState(null)
  useEffect(() => { api.getGraphSchema().then(res => { if (res.ok && res.data?.properties) setSchemaJson(res.data) }) }, [])

  const [simFloors, setSimFloors] = useState([])
  useEffect(() => {
    if (!editable) return
    api.listDocuments('floor').then(res => { if (res.ok) setSimFloors((res.data?.scenarios || []).filter(f => f.runnable)) })
  }, [editable])
  const loadSimFloor = async (key) => {
    if (!key) return
    const res = await api.fromSimFloor(version.id, key)
    if (!res.ok) return setError(res.error)
    setError('')
    type(res.data.yaml)
  }

  return (
    <div className="space-y-2">
      <div className="h-96 border border-border rounded overflow-hidden" data-testid="graph-editor">
        <Suspense fallback={<p className="p-3 text-sm text-muted">Loading the editor…</p>}>
          <YamlEditor path={`map/version-${version.id}.yaml`} value={text} onChange={type} readOnly={!editable} goTo={goTo}
            schema={schema}
            problems={errors.map(p => ({ ...p, level: 'error' }))} />
        </Suspense>
      </div>
      {errors.length > 0 && (
        <ul className="space-y-1 text-sm text-danger">
          {errors.map((p, i) => (
            <li key={i}>
              {p.line ? (
                <button className="text-left hover:underline" onClick={() => setGoTo({ line: p.line, at: Date.now() })}>
                  Line {p.line}: {p.message}
                </button>
              ) : p.message}
            </li>
          ))}
        </ul>
      )}
      <ErrorText error={error} />
      {editable && simFloors.length > 0 && (
        <label className="text-xs text-muted block">Use a simulator floor's layout{' '}
          <select aria-label="Use a simulator floor's layout" className={inputCls} value=""
            onChange={e => loadSimFloor(e.target.value)}>
            <option value="">Choose… (replaces the text; nothing is saved until you save)</option>
            {simFloors.map(f => <option key={f.name} value={f.name}>{f.name} ({f.description})</option>)}
          </select>
        </label>
      )}
      {editable ? (
        <div className="flex gap-2 items-center text-sm">
          <input aria-label="Reason for the change" className={`${inputCls} flex-1`} placeholder="What changed (optional)"
            value={reason} onChange={e => setReason(e.target.value)} />
          <span className="text-xs text-muted">{changed ? (errors.length ? 'Put the problems right to save' : 'Not saved: the preview shows it') : 'Saved'}</span>
          <button className={buttonCls} disabled={!yaml.canSave} onClick={yaml.save}>Save to draft</button>
        </div>
      ) : (
        <p className="text-xs text-muted">
          {version.status === 'draft' ? 'Changing maps needs the Site admin function.' : 'A published version never changes: make a draft from it to edit.'}
        </p>
      )}
    </div>
  )
}

function Actions({ version, floorId, checks, canEdit, canPublish, onChanged }) {
  const [reason, setReason] = useState('')
  const [acknowledge, setAcknowledge] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => { setReason(''); setAcknowledge(false); setError('') }, [version.id])
  const run = async (call) => {
    const res = await call()
    if (!res.ok) return setError(res.error)
    setError('')
    setReason('')
    onChanged(res.data)
  }
  const warnings = checks?.summary?.warning || 0
  const errors = checks?.summary?.error || 0
  const draft = version.status === 'draft'
  return (
    <div className="space-y-2 text-sm">
      {(canEdit || canPublish) && (
        <input aria-label="Reason for this change" placeholder="Why" className={`${inputCls} w-full`} value={reason}
          onChange={e => setReason(e.target.value)} />
      )}
      <div className="flex flex-wrap items-center gap-3">
        {canEdit && (
          <button className={buttonCls} onClick={() => run(() => api.newDraft(version.id, reason))}>New draft from this</button>
        )}
        {draft && canPublish && (
          <>
            {warnings > 0 && (
              <label className="flex items-center gap-1 text-muted">
                <input type="checkbox" checked={acknowledge} onChange={e => setAcknowledge(e.target.checked)} />
                I have read the {warnings} warning(s)
              </label>
            )}
            <button className={buttonCls} disabled={errors > 0 || (warnings > 0 && !acknowledge)}
              onClick={() => run(() => api.publish(version.id, reason, acknowledge))}>Publish</button>
          </>
        )}
        {!draft && !version.is_current && canPublish && (
          <button className={buttonCls} disabled={!reason.trim()}
            onClick={() => run(() => api.rollback(floorId, version.id, reason))}>Roll back to {label(version)}</button>
        )}
        {draft && canEdit && (
          <button className={linkButtonCls} onClick={() => run(() => api.deleteDraft(version.id))}>Delete draft</button>
        )}
      </div>
      <ErrorText error={error} />
    </div>
  )
}

// Simulate this floor: a simulator floor made from the version, as a draft on the Scenarios page.
function SimulateForm({ version }) {
  const [name, setName] = useState('')
  const [made, setMade] = useState(null)
  const [error, setError] = useState('')
  useEffect(() => { setMade(null); setError('') }, [version.id])
  const make = async (e) => {
    e.preventDefault()
    const res = await api.simulateVersion(version.id, name.trim())
    if (!res.ok) return setError(res.error)
    setError('')
    setName('')
    setMade(res.data.name)
  }
  return (
    <form onSubmit={make} className="flex flex-wrap gap-2 items-center text-sm">
      <span className="text-muted">Simulate this floor:</span>
      <input aria-label="Simulator floor name" className={inputCls} placeholder="key, e.g. ground_floor" required
        value={name} onChange={e => setName(e.target.value)} />
      <button type="submit" className={buttonCls}>Make a simulator floor</button>
      <ErrorText error={error} />
      {made && (
        <span className="text-success">
          Made {made} as a draft. <Link className="underline" to={`/scenarios?kind=floor&name=${encodeURIComponent(made)}`}>Open it</Link>
        </span>
      )}
    </form>
  )
}

export default function MapsPage({ canEdit, canPublish, canSimulate = false }) {
  // ?site=&floor=&version= opens that map (the Sites page's Edit nodes and edges); choosing another drops them.
  const [params, setParams] = useSearchParams()
  const asked = (key, list) => list.find(item => String(item.id) === params.get(key)) || list[0]
  const pick = (set) => (e) => {
    setParams({}, { replace: true })
    set(e.target.value)
  }
  const [sites, setSites] = useState([])
  const [floors, setFloors] = useState([])
  const [siteId, setSiteId] = useState('')
  const [floorId, setFloorId] = useState('')
  const [versions, setVersions] = useState([])
  const [selected, setSelected] = useState(null)
  const [graph, setGraph] = useState(null)
  const [typed, setTyped] = useState(null)   // the graph as typed in the editor, not yet saved
  const [checks, setChecks] = useState(null)
  const [error, setError] = useState('')
  const [plan, setPlan] = usePlan(floorId)
  const [sizing, setSizing] = useState(false)
  const [showScan, setShowScan] = useState(false)
  const [stations, setStations] = useState([])
  useEffect(() => {
    setSizing(false)
    setStations([])
    if (!floorId) return
    let live = true
    api.getStations(floorId).then(res => { if (live && res.ok) setStations(res.data) })
    return () => { live = false }
  }, [floorId])

  useEffect(() => {
    api.getSites().then(res => {
      if (!res.ok) return setError(res.error)
      setSites(res.data)
      if (res.data[0]) setSiteId(String(asked('site', res.data).id))
    })
  }, []) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    setFloors([])
    setFloorId('')
    if (!siteId) return
    api.getFloors(siteId).then(res => {
      if (!res.ok) return
      setFloors(res.data)
      if (res.data[0]) setFloorId(String(asked('floor', res.data).id))
    })
  }, [siteId]) // eslint-disable-line react-hooks/exhaustive-deps

  const loadVersions = useCallback(async (want) => {
    if (!floorId) return setVersions([])
    const res = await api.getVersions(floorId)
    if (!res.ok) return setError(res.error)
    setVersions(res.data)
    const keep = want ?? selected ?? (Number(params.get('version')) || null)
    const next = res.data.find(v => v.id === keep) || res.data.find(v => v.is_current) || res.data[0] || null
    setSelected(next?.id ?? null)
  }, [floorId, selected]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { loadVersions() }, [floorId]) // eslint-disable-line react-hooks/exhaustive-deps

  const version = versions.find(v => v.id === selected) || null
  const detailOf = useRef(null)
  const loadDetail = useCallback(async () => {
    if (detailOf.current !== (version?.id ?? null)) {   // another version; after a save the drawing stays as it is
      detailOf.current = version?.id ?? null
      setGraph(null)
      setTyped(null)
    }
    setChecks(null)
    if (!version) return
    const [g, c] = await Promise.all([api.getGraph(version.id), api.getChecks(version.id)])
    if (g.ok) setGraph(g.data)
    if (c.ok) setChecks(c.data)
  }, [version?.id, version?.updated_at]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { loadDetail() }, [loadDetail])

  const afterChange = (data) => loadVersions(data?.id ?? data?.version?.id ?? null)

  const drawn = typed || graph
  const planned = isAligned(plan)
  const editable = version?.status === 'draft' && canEdit
  const yaml = useGraphText(version && { ...version, zones: graph?.zones }, setTyped, () => loadVersions(version.id).then(loadDetail))
  const preview = (drawing) => (
    <Preview version={version} graph={drawn} findings={yaml.changed ? [] : checks?.findings} plan={plan} showScan={showScan}
      stations={stations} {...drawing} />
  )
  const startDrawing = async () => {
    const res = await api.startWithoutScan(floorId, '')
    if (res.ok) afterChange(res.data)
    else setError(res.error)
  }

  return (
    <div className="space-y-4">
      <ErrorText error={error} />
      {!canEdit && !canPublish && (
        <p className="text-sm text-muted">You can look at the maps; changing them needs the Site admin function.</p>
      )}
      <div className="flex gap-3 items-center text-sm text-muted">
        <label>Site{' '}
          <select aria-label="Site" className={inputCls} value={siteId} onChange={pick(setSiteId)}>
            {sites.map(s => <option key={s.id} value={s.id}>{s.name}</option>)}
          </select>
        </label>
        <label>Floor{' '}
          <select aria-label="Floor" className={inputCls} value={floorId} onChange={pick(setFloorId)}>
            {floors.map(f => <option key={f.id} value={f.id}>{f.name} (level {f.level})</option>)}
          </select>
        </label>
      </div>
      <div className="grid grid-cols-1 lg:grid-cols-[22rem_1fr] gap-4 items-start">
        <div className="space-y-4">
        {floorId && (
          <Panel title="Floor plan">
            <PlanControls floorId={floorId} plan={plan} onPlan={p => { setPlan(p); if (!p) setSizing(false) }}
              onSize={() => setSizing(true)} canEdit={canEdit} />
          </Panel>
        )}
        <Panel title="Versions">
          {versions.length ? (
            <table className="w-full text-sm text-primary">
              <thead className="text-left text-muted"><tr><th>Version</th><th>Status</th><th>By</th></tr></thead>
              <tbody>
                {versions.map(v => (
                  <tr key={v.id} className={v.id === selected ? 'bg-background' : ''}>
                    <td className="py-1">
                      <button className={linkButtonCls} onClick={() => setSelected(v.id)}>{label(v)}</button>
                    </td>
                    <td>{statusOf(v)}</td>
                    <td className="text-muted">{v.published_by || v.created_by || 'system'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : <p className="text-sm text-muted">{floorId ? 'No maps for this floor yet.' : 'Pick a floor.'}</p>}
          {canEdit && floorId && (
            <UploadForm floorId={floorId} draft={version?.status === 'draft' ? version : null}
              unpublished={!versions.some(v => v.status === 'published')} onDone={afterChange} />
          )}
        </Panel>
        </div>
        {sizing && plan && (
          <Panel title="Size of the floor plan">
            <PlanSize key={plan.sha256} floorId={floorId} plan={plan} origin={originOf(version)} onCancel={() => setSizing(false)}
              onSaved={p => { setPlan(p); setSizing(false) }}
              preview={p => <Preview version={version} graph={drawn} stations={stations} plan={p} title="Floor plan" />} />
          </Panel>
        )}
        {!sizing && !version && planned && (
          <Panel title="Floor plan">
            <Preview version={null} plan={plan} stations={stations} title="Floor plan" />
            {canEdit && <button className={buttonCls} onClick={startDrawing}>Draw nodes and edges</button>}
          </Panel>
        )}
        {!sizing && version && (
          <div className="space-y-4">
            <Panel title={`${label(version)}${version.is_current ? ' · published' : ''}`}>
              <p className="text-sm text-muted">
                {version.reason || 'No reason given.'} · {version.node_count} nodes, {version.edge_count} edges,
                {' '}{version.zone_count} zones ·{' '}
                {version.width_cells ? `${version.width_cells} × ${version.height_cells} cells at ${version.resolution_m} m` : 'no robot scan yet'}
              </p>
              {editable && drawn && yaml.ready
                ? <GraphDrawing key={version.id} graph={drawn} stations={stations} yaml={yaml} preview={preview} />
                : preview()}
              {planned && version.width_cells > 0 && (
                <label className="flex items-center gap-1 text-sm text-muted">
                  <input type="checkbox" checked={showScan} onChange={e => setShowScan(e.target.checked)} />
                  Show the robot&apos;s scan under the floor plan
                </label>
              )}
              {yaml.changed && <p className="text-xs text-warning">Showing the route graph as typed, not yet saved.</p>}
              <Actions version={version} floorId={floorId} checks={checks} canEdit={canEdit} canPublish={canPublish}
                onChanged={afterChange} />
              {canSimulate && <SimulateForm version={version} />}
            </Panel>
            {editable && (
              <Panel title="Scan with a robot">
                <ScanPanel version={version} onGrid={() => loadVersions(version.id).then(loadDetail)}
                  preview={(props) => <Preview version={version} graph={drawn} plan={plan} showScan={showScan}
                    stations={stations} title="Scan" {...props} />} />
              </Panel>
            )}
            <Panel title="Checks"><Findings checks={checks} /></Panel>
            <Panel title="Route graph and zones">
              <GraphEditor version={version} editable={editable} yaml={yaml} />
            </Panel>
          </div>
        )}
      </div>
    </div>
  )
}
