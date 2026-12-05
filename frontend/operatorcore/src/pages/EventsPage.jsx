import { useCallback, useEffect, useState } from 'react'
import { ErrorText, linkButtonCls } from '../../../shared/AppShell'
import { getEvents } from '../api'
import { FloorPicker } from './MapPage'

// The event log (S10, FMS spec 14.1): what happened to missions, robots, traffic and maps, and what people did,
// newest first, a page at a time. Read from the FMS's own records; the 10-second state snapshots in which nothing
// worth reading changed are left out.

const SOURCES = [['mission', 'Missions'], ['robot', 'Robots'], ['traffic', 'Traffic'], ['map', 'Maps'], ['audit', 'People']]
const SOURCE_CLS = { mission: 'bg-blue-100 text-blue-800', robot: 'bg-slate-100 text-slate-800', traffic: 'bg-amber-100 text-amber-800',
  map: 'bg-green-100 text-green-800', audit: 'bg-purple-100 text-purple-800' }
const PAGE = 100

export default function EventsPage({ floors, floorId, onFloor }) {
  const [sources, setSources] = useState(SOURCES.map(([s]) => s))
  const [events, setEvents] = useState([])
  const [next, setNext] = useState(null)
  const [error, setError] = useState('')

  const query = useCallback((before) => {
    const params = new URLSearchParams({ source: sources.join(','), limit: String(PAGE) })
    if (floorId) params.set('floor', String(floorId))
    if (before) params.set('before', before)
    return `?${params}`
  }, [sources, floorId])

  const load = useCallback(async () => {
    if (!sources.length) return setEvents([])
    const res = await getEvents(query())
    if (!res.ok) return setError(res.error)
    setError('')
    setEvents(res.data.events)
    setNext(res.data.next_before)
  }, [query, sources])
  useEffect(() => { load() }, [load])

  const older = async () => {
    const res = await getEvents(query(next))
    if (!res.ok) return setError(res.error)
    setEvents(current => [...current, ...res.data.events])
    setNext(res.data.next_before)
  }
  const toggle = (s) => setSources(current => (current.includes(s) ? current.filter(x => x !== s) : [...current, s]))

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-4 text-sm">
        <FloorPicker floors={floors} value={floorId} onChange={onFloor} />
        {SOURCES.map(([s, label]) => (
          <label key={s} className="flex items-center gap-1 text-muted">
            <input type="checkbox" checked={sources.includes(s)} onChange={() => toggle(s)} /> {label}
          </label>
        ))}
        <button className={`${linkButtonCls} ml-auto`} onClick={load}>Refresh</button>
      </div>
      {sources.includes('audit') && floorId && (
        <p className="text-xs text-muted">What people did is shown for all floors only: most of it belongs to no one floor.</p>
      )}
      <ErrorText error={error} />
      <ul className="bg-surface border border-border rounded-lg divide-y divide-border text-sm" aria-label="Events">
        {events.length === 0 && <li className="p-3 text-muted">Nothing yet.</li>}
        {events.map((e, i) => (
          <li key={`${e.at}-${e.source}-${e.kind}-${i}`} className="px-3 py-1.5 flex items-baseline gap-3">
            <time className="text-xs text-muted whitespace-nowrap tabular-nums" dateTime={e.at}>{new Date(e.at).toLocaleString()}</time>
            <span className={`text-xs rounded px-1.5 ${SOURCE_CLS[e.source]}`}>{e.source}</span>
            <span className="text-primary">{e.summary}</span>
            {e.detail?.reason ? <span className="text-xs text-muted">({e.detail.reason})</span> : null}
          </li>
        ))}
      </ul>
      {next && <button className={linkButtonCls} onClick={older}>Older</button>}
    </div>
  )
}
