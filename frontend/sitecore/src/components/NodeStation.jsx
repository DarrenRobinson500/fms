import { useEffect, useRef, useState } from 'react'
import { ErrorText, buttonCls, inputCls, linkButtonCls } from '../../../shared/AppShell'
import { STATION_KINDS } from '../api'
import { arrivalHeading } from '../heading'

const OFF_M = 0.05   // nearer than this, a station is at its node

function ConvertForm({ node, graph, onConvert, onCancel }) {
  const [name, setName] = useState(/^N\d+$/.test(node.key) ? '' : node.key)
  const [kind, setKind] = useState('pickup')
  const [heading, setHeading] = useState(() => String(arrivalHeading(graph, node)))
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const live = useRef(true)
  useEffect(() => { live.current = true; return () => { live.current = false } }, [])
  const submit = async (e) => {
    e.preventDefault()
    setBusy(true)
    const refused = await onConvert({ name: name.trim(), kind, x_m: node.x_m, y_m: node.y_m, theta_rad: Number(heading) }, () => live.current)
    if (!live.current) return
    setBusy(false)
    setError(refused || '')
  }
  return (
    <form onSubmit={submit} aria-label="Convert to station" className="flex flex-wrap items-center gap-3">
      <label className="flex items-center gap-1">Station name
        <input required maxLength={100} autoFocus className={`${inputCls} w-40`} value={name} onChange={e => setName(e.target.value)} /></label>
      <label className="flex items-center gap-1">Kind
        <select className={inputCls} value={kind} onChange={e => setKind(e.target.value)}>
          {STATION_KINDS.map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select></label>
      <label className="flex items-center gap-1" title="The way a robot faces at the station: 0 is right, 1.57 is up">Heading (rad)
        <input type="number" step="any" min={-Math.PI} max={Math.PI} required className={`${inputCls} w-24`} value={heading}
          onChange={e => setHeading(e.target.value)} /></label>
      <button type="submit" className={buttonCls} disabled={busy || !name.trim()}>Convert</button>
      <button type="button" className={linkButtonCls} onClick={onCancel}>Cancel</button>
      <ErrorText error={error} />
    </form>
  )
}

// Whether the node chosen is a station, and changing that. stations: the floor's; free: those on no node yet.
// onLink(name): puts that station at the node, '' takes it off (the station itself stays, on no node).
// onAdd(values), onMove(station, x, y): change the floor's stations, at once, not with the draft; left out for someone
// who may not. Each answers as the API does.
export default function NodeStation({ node, graph, stations, free, onLink, onAdd, onMove }) {
  const [converting, setConverting] = useState(false)
  const [error, setError] = useState('')
  if (!node.station) {
    const convert = async (values, live) => {
      const res = await onAdd(values)
      if (!res.ok) return res.error
      if (live()) onLink(values.name)
    }
    if (converting) return <ConvertForm node={node} graph={graph} onConvert={convert} onCancel={() => setConverting(false)} />
    return (
      <div className="flex flex-wrap items-center gap-3">
        {onAdd && <button className={buttonCls} onClick={() => setConverting(true)}>Convert to station</button>}
        {free.length > 0 && (
          <label className="flex items-center gap-1">{onAdd ? 'or use an existing station' : 'Use an existing station'}
            <select aria-label="Use an existing station" className={inputCls} value="" onChange={e => onLink(e.target.value)}>
              <option value="">Choose…</option>
              {free.map(s => <option key={s.id} value={s.name}>{s.name}</option>)}
            </select></label>
        )}
      </div>
    )
  }
  const station = stations.find(s => s.name === node.station)
  const off = station ? Math.hypot(station.x_m - node.x_m, station.y_m - node.y_m) : 0
  const move = async () => {
    const res = await onMove(station, node.x_m, node.y_m)
    setError(res.ok ? '' : res.error)
  }
  return (
    <div className="flex flex-wrap items-center gap-3">
      <span>Station <span className="text-primary font-medium">{node.station}</span>
        {station && ` · ${STATION_KINDS.find(([k]) => k === station.kind)?.[1] || station.kind}`}</span>
      <button className={linkButtonCls} title="The station is kept, on no node" onClick={() => { setConverting(false); onLink('') }}>Convert back to node</button>
      {off > OFF_M && (
        <span className="text-warning">The station is {off.toFixed(off < 1 ? 2 : 1)} m from this node.{' '}
          {onMove && <button className={linkButtonCls} title="Moves the station now, not when the draft is published" onClick={move}>Move station here</button>}</span>
      )}
      <ErrorText error={error} />
    </div>
  )
}
