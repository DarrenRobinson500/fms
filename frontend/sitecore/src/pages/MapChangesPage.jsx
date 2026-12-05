import { useCallback, useEffect, useState } from 'react'
import { ErrorText, buttonCls, inputCls, linkButtonCls } from '../../../shared/AppShell'
import * as api from '../api'
import { Preview } from './MapsPage'

// Map changes (S9, FMS spec 5): what robots have seen that the map does not have, floor by floor. fleetcore
// classifies each by how long it persists: a semi-static one narrows or closes its edges for a while (the
// dynamic layer), a static one is proposed here for a person to approve into a new map version (never
// automatically), and a hazard closes its edges until someone clears it. Approving and rejecting need
// site.map_publish; clearing needs site.maps or operator.mission_control. Below, how long since each edge
// was last observed, which patrols keep under the limit (FMS-MCH-05).

const CLASS_LABEL = { pending: 'Not yet classified', transient: 'Transient', semi_static: 'Semi-static',
  static: 'Static change', localisation: 'Localisation', hazard: 'Hazard' }
const STATUS_CLS = { proposed: 'text-warning', blocking: 'text-danger', watching: 'text-muted', rejected: 'text-muted',
  approved: 'text-success', cleared: 'text-muted', ignored: 'text-muted' }
const OPEN = ['watching', 'blocking', 'proposed', 'rejected']

const when = (iso) => (iso ? new Date(iso).toLocaleString() : '')
const hours = (s) => (s >= 86400 ? `${(s / 86400).toFixed(1)} days` : `${(s / 3600).toFixed(1)} h`)

function Panel({ title, children }) {
  return (
    <section className="bg-surface border border-border rounded-lg p-4 space-y-3">
      <h2 className="text-sm font-semibold text-primary uppercase tracking-wide">{title}</h2>
      {children}
    </section>
  )
}

// Before and after: the current map, with what the change does drawn over it.
function overlayFor(change) {
  return function drawChange(r, byKey) {
    const colour = change.kind === 'hazard' ? '#dc2626' : '#f59e0b'
    return (
      <g data-testid="change-overlay">
        {change.edges.map(([a, b, left]) => {
          const na = byKey[a]
          const nb = byKey[b]
          if (!na || !nb) return null
          const closed = left < 0.5
          return (
            <line key={`${a}-${b}`} x1={na.x_m} y1={-na.y_m} x2={nb.x_m} y2={-nb.y_m} stroke={closed ? '#dc2626' : '#f59e0b'}
              strokeWidth={r * 2.5} strokeDasharray={`${r * 3} ${r * 2}`}>
              <title>{`${a} to ${b}: ${closed ? 'closed' : `${left} m left`}`}</title>
            </line>
          )
        })}
        <circle cx={change.x_m} cy={-change.y_m} r={change.radius_m} fill={colour} fillOpacity="0.5" stroke={colour}
          strokeWidth={r / 2}>
          <title>{`${CLASS_LABEL[change.klass]} at (${change.x_m.toFixed(1)}, ${change.y_m.toFixed(1)})`}</title>
        </circle>
      </g>
    )
  }
}

function Decide({ change, canPublish, canClear, onDone }) {
  const [reason, setReason] = useState('')
  const [acknowledge, setAcknowledge] = useState(false)
  const [error, setError] = useState('')
  const [findings, setFindings] = useState([])
  const run = async (call) => {
    const res = await call()
    if (!res.ok) {
      setError(res.error)
      setFindings(res.body?.findings || [])
      return
    }
    setError('')
    setFindings([])
    setReason('')
    onDone(res.data)
  }
  const proposed = change.status === 'proposed'
  const open = OPEN.includes(change.status)
  if (!(proposed && canPublish) && !(open && canClear)) return null
  return (
    <div className="space-y-2 text-sm">
      <ErrorText error={error} />
      {findings.length > 0 && (
        <ul className="space-y-1">
          {findings.map((f, i) => <li key={i} className={f.level === 'error' ? 'text-danger' : 'text-warning'}>{f.message}</li>)}
        </ul>
      )}
      <input aria-label="Reason" className={`${inputCls} w-full`} placeholder="Reason (needed to reject or clear)"
        value={reason} onChange={e => setReason(e.target.value)} />
      <div className="flex flex-wrap gap-3 items-center">
        {proposed && canPublish && (
          <>
            <label className="flex items-center gap-1 text-muted">
              <input type="checkbox" checked={acknowledge} onChange={e => setAcknowledge(e.target.checked)} />
              I have read the warnings
            </label>
            <button className={buttonCls} onClick={() => run(() => api.approveChange(change.id, acknowledge, reason))}>
              Approve into a new version
            </button>
            <button className={linkButtonCls} onClick={() => run(() => api.rejectChange(change.id, reason))}>Reject</button>
          </>
        )}
        {open && canClear && (
          <button className={linkButtonCls} onClick={() => run(() => api.clearChange(change.id, reason))}>
            {change.kind === 'hazard' ? 'Hazard cleared' : 'Clear: it is gone'}
          </button>
        )}
      </div>
    </div>
  )
}

function Detail({ change, version, graph, canPublish, canClear, onDone }) {
  return (
    <Panel title={`Map change ${change.id}`}>
      <p className="text-sm text-primary">
        {CLASS_LABEL[change.klass]} ({change.kind.replace('_', ' ')}) at ({change.x_m.toFixed(1)}, {change.y_m.toFixed(1)}),
        about {(change.radius_m * 2).toFixed(1)} m across: <span className={STATUS_CLS[change.status]}>{change.status}</span>.
        Seen on {change.passes} pass(es) by {change.robots.join(', ') || 'no robot'}, {when(change.first_seen)} to {when(change.last_seen)}.
        {change.published_number && ` In version v${change.published_number}.`}
      </p>
      {change.reason && <p className="text-sm text-muted">{change.reason}{change.decided_by_name && ` (${change.decided_by_name})`}</p>}
      {version && graph && <Preview version={version} graph={graph} overlay={overlayFor(change)} />}
      <p className="text-xs text-muted">
        The current map, with the change drawn over it: red edges are closed (removed if approved), amber ones
        narrowed to the width left.
      </p>
      <table className="w-full text-sm">
        <thead className="text-left text-muted">
          <tr><th>Robot</th><th>Pass</th><th>Sightings</th><th>Where</th><th>Confidence</th></tr>
        </thead>
        <tbody>
          {(change.evidence || []).map((p, i) => (
            <tr key={i}>
              <td>{p.robot}</td><td>{when(p.started_at)}</td><td>{p.sightings}</td>
              <td>({p.x_m.toFixed(2)}, {p.y_m.toFixed(2)})</td><td>{Math.round(p.confidence * 100)}%</td>
            </tr>
          ))}
        </tbody>
      </table>
      <Decide change={change} canPublish={canPublish} canClear={canClear} onDone={onDone} />
    </Panel>
  )
}

function Staleness({ data }) {
  if (!data) return null
  return (
    <Panel title="Observed edges">
      <p className="text-sm text-primary">
        {data.over_limit} of {data.edges.length} edge(s) unobserved for longer than {hours(data.max_unobserved_s)}.
        Idle robots patrol edges unobserved for {hours(data.patrol_from_s)}.
      </p>
      <ul className="text-sm text-muted">
        {data.edges.slice(0, 5).map(e => (
          <li key={`${e.a}-${e.b}`}>{e.a} to {e.b}: {e.seen_at ? `${hours(e.age_s)} ago` : `never observed (${hours(e.age_s)})`}</li>
        ))}
      </ul>
    </Panel>
  )
}

export default function MapChangesPage({ canPublish, canClear }) {
  const [sites, setSites] = useState([])
  const [floors, setFloors] = useState([])
  const [siteId, setSiteId] = useState('')
  const [floorId, setFloorId] = useState('')
  const [openOnly, setOpenOnly] = useState(true)
  const [changes, setChanges] = useState([])
  const [selected, setSelected] = useState(null)
  const [change, setChange] = useState(null)
  const [version, setVersion] = useState(null)
  const [graph, setGraph] = useState(null)
  const [staleness, setStaleness] = useState(null)
  const [error, setError] = useState('')

  useEffect(() => {
    api.getSites().then(res => {
      if (!res.ok) return setError(res.error)
      setSites(res.data)
      if (res.data[0]) setSiteId(String(res.data[0].id))
    })
  }, [])
  useEffect(() => {
    setFloors([])
    setFloorId('')
    if (!siteId) return
    api.getFloors(siteId).then(res => {
      if (!res.ok) return
      setFloors(res.data)
      if (res.data[0]) setFloorId(String(res.data[0].id))
    })
  }, [siteId])

  const load = useCallback(async () => {
    if (!floorId) return
    const [c, cur, st] = await Promise.all([api.getChanges(floorId, openOnly), api.getCurrent(floorId), api.getStaleness(floorId)])
    if (!c.ok) return setError(c.error)
    setChanges(c.data)
    setStaleness(st.ok ? st.data : null)
    if (cur.ok) {
      const v = cur.data.version
      setVersion(v)
      const g = await api.getGraph(v.id)
      setGraph(g.ok ? g.data : null)
    }
  }, [floorId, openOnly])
  useEffect(() => { load() }, [load])

  useEffect(() => {
    if (!selected) return setChange(null)
    api.getChange(selected).then(res => setChange(res.ok ? res.data : null))
  }, [selected])

  const afterDecision = (data) => {
    setChange(data.change)
    load()
  }

  return (
    <div className="space-y-4">
      <ErrorText error={error} />
      <div className="flex gap-3 items-center text-sm text-muted">
        <label>Site{' '}
          <select aria-label="Site" className={inputCls} value={siteId} onChange={e => setSiteId(e.target.value)}>
            {sites.map(s => <option key={s.id} value={s.id}>{s.name}</option>)}
          </select>
        </label>
        <label>Floor{' '}
          <select aria-label="Floor" className={inputCls} value={floorId} onChange={e => setFloorId(e.target.value)}>
            {floors.map(f => <option key={f.id} value={f.id}>{f.name}</option>)}
          </select>
        </label>
        <label className="flex items-center gap-1">
          <input type="checkbox" checked={openOnly} onChange={e => setOpenOnly(e.target.checked)} /> Open only
        </label>
      </div>
      <Panel title="Map changes">
        <table className="w-full text-sm">
          <thead className="text-left text-muted">
            <tr><th>Change</th><th>Class</th><th>Status</th><th>Where</th><th>Passes</th><th>Last seen</th></tr>
          </thead>
          <tbody>
            {changes.map(c => (
              <tr key={c.id} className={c.id === selected ? 'bg-background' : ''}>
                <td><button className={linkButtonCls} onClick={() => setSelected(c.id)}>{c.id}</button></td>
                <td>{CLASS_LABEL[c.klass]}</td>
                <td className={STATUS_CLS[c.status]}>{c.status}</td>
                <td>({c.x_m.toFixed(1)}, {c.y_m.toFixed(1)})</td>
                <td>{c.passes} by {c.robots.length}</td>
                <td>{when(c.last_seen)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {!changes.length && <p className="text-sm text-muted">{openOnly ? 'Nothing open on this floor.' : 'No changes seen on this floor.'}</p>}
      </Panel>
      {change && <Detail change={change} version={version} graph={graph} canPublish={canPublish} canClear={canClear}
        onDone={afterDecision} />}
      <Staleness data={staleness} />
    </div>
  )
}
