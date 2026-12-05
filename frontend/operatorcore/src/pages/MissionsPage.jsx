import { useCallback, useEffect, useState } from 'react'
import { ErrorText, buttonCls, inputCls, linkButtonCls } from '../../../shared/AppShell'
import CancelAll from '../components/CancelAll'
import { MISSION_KINDS, PRIORITIES, askMission, cancelMission, getMissions, getStations } from '../api'

// Missions: the list (active or ended, by floor), asking for one, and cancelling. Cancelling your own needs
// operator.missions, anyone's operator.mission_control; the server decides and says why if not.

export const MISSIONS_REFRESH_MS = 3000
const STATUS_CLS = { failed: 'text-danger', cancelled: 'text-muted', closed: 'text-success', rejected: 'text-danger',
  queued: 'text-warning' }
const label = (s) => s.replaceAll('_', ' ')

function AskForm({ stations, onDone }) {
  const [form, setForm] = useState({ kind: 'transport', source: '', destination: '', priority: 'normal', duration_s: '' })
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const set = (field) => (e) => setForm(f => ({ ...f, [field]: e.target.value }))
  const uv = form.kind !== 'transport'
  const submit = async (e) => {
    e.preventDefault()
    const payload = { kind: form.kind, destination: Number(form.destination), priority: form.priority }
    if (!uv) payload.source = Number(form.source)
    if (uv && form.duration_s) payload.duration_s = Number(form.duration_s)
    const res = await askMission(payload)
    if (!res.ok) {
      setNotice('')
      return setError(res.body?.rejection ? `Rejected: ${res.body.rejection}` : res.error)
    }
    setError('')
    setNotice(`Mission ${res.data.id} is queued.`)
    onDone()
  }
  const options = (kinds) => stations.filter(s => !kinds || kinds.includes(s.kind))
    .map(s => <option key={s.id} value={s.id}>{s.name} ({s.floor_name})</option>)
  return (
    <form onSubmit={submit} className="bg-surface border border-border rounded-lg p-4 flex flex-wrap items-end gap-3 text-sm">
      <label className="flex flex-col gap-1">Kind
        <select className={inputCls} value={form.kind} onChange={set('kind')}>
          {MISSION_KINDS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
      </label>
      {!uv && (
        <label className="flex flex-col gap-1">From
          <select className={inputCls} value={form.source} onChange={set('source')} required>
            <option value="">Choose…</option>{options(['pickup', 'dropoff'])}
          </select>
        </label>
      )}
      <label className="flex flex-col gap-1">{uv ? 'Where' : 'To'}
        <select className={inputCls} value={form.destination} onChange={set('destination')} required>
          <option value="">Choose…</option>{options(uv ? null : ['pickup', 'dropoff'])}
        </select>
      </label>
      {uv && (
        <label className="flex flex-col gap-1">Lamp time (s)
          <input type="number" min="1" className={`${inputCls} w-24`} value={form.duration_s} onChange={set('duration_s')} />
        </label>
      )}
      <label className="flex flex-col gap-1">Priority
        <select className={inputCls} value={form.priority} onChange={set('priority')}>
          {PRIORITIES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
      </label>
      <button className={buttonCls}>Ask for mission</button>
      <ErrorText error={error} />
      {notice && <p role="status" className="text-sm text-success">{notice}</p>}
    </form>
  )
}

function CancelControl({ mission, onDone }) {
  const [open, setOpen] = useState(false)
  const [reason, setReason] = useState('')
  const [error, setError] = useState('')
  if (!open) return <button className={linkButtonCls} onClick={() => setOpen(true)}>Cancel</button>
  const submit = async (e) => {
    e.preventDefault()
    const res = await cancelMission(mission.id, reason)
    if (!res.ok) return setError(res.error)
    setOpen(false)
    onDone()
  }
  return (
    <form onSubmit={submit} className="flex items-center gap-2">
      <input aria-label={`Reason for cancelling mission ${mission.id}`} className={inputCls} value={reason}
        onChange={e => setReason(e.target.value)} placeholder="Reason" required />
      <button className={buttonCls} disabled={!reason.trim()}>Cancel mission</button>
      <ErrorText error={error} />
    </form>
  )
}

export default function MissionsPage({ floorId, canAsk, canCancelAll }) {
  const [which, setWhich] = useState('active')
  const [missions, setMissions] = useState([])
  const [stations, setStations] = useState([])
  const [error, setError] = useState('')
  const load = useCallback(async () => {
    const res = await getMissions(`?status=${which}${floorId ? `&floor=${floorId}` : ''}&page_size=200`)
    if (!res.ok) return setError(res.error)
    setError('')
    setMissions(res.data?.results || [])
  }, [which, floorId])
  useEffect(() => {
    load()
    const timer = setInterval(load, MISSIONS_REFRESH_MS)
    return () => clearInterval(timer)
  }, [load])
  useEffect(() => {
    if (canAsk) getStations().then(res => res.ok && setStations(res.data))
  }, [canAsk])
  return (
    <div className="space-y-4">
      {canAsk && <AskForm stations={stations.filter(s => !floorId || s.floor === floorId)} onDone={load} />}
      <div className="flex items-center gap-3 text-sm">
        {[['active', 'Active'], ['ended', 'Ended']].map(([v, l]) => (
          <button key={v} onClick={() => setWhich(v)} className={which === v ? 'font-medium text-primary underline' : 'text-muted'}>{l}</button>
        ))}
        {canCancelAll && which === 'active' && missions.length > 0 && (
          <span className="ml-auto"><CancelAll floorId={floorId} onDone={load} /></span>
        )}
      </div>
      <ErrorText error={error} />
      <table className="w-full text-sm bg-surface border border-border rounded-lg">
        <thead className="text-left text-xs text-muted uppercase">
          <tr><th className="p-2">Mission</th><th className="p-2">Kind</th><th className="p-2">Priority</th>
            <th className="p-2">Status</th><th className="p-2">From and to</th><th className="p-2">Robot</th><th className="p-2" /></tr>
        </thead>
        <tbody>
          {missions.length === 0 && <tr><td colSpan="7" className="p-3 text-muted">No {which} missions.</td></tr>}
          {missions.map(m => (
            <tr key={m.id} className="border-t border-border">
              <td className="p-2">{m.id}</td>
              <td className="p-2">{label(m.kind)}</td>
              <td className="p-2 capitalize">{m.priority}</td>
              <td className={`p-2 capitalize ${STATUS_CLS[m.status] || 'text-primary'}`}>
                {label(m.status)}{m.cancel_requested && m.status !== 'cancelled' ? ' (cancelling)' : ''}
              </td>
              <td className="p-2">{m.source_name ? `${m.source_name} → ` : ''}{m.destination_name}</td>
              <td className="p-2">{m.robot_name || ''}</td>
              <td className="p-2">{which === 'active' && !m.cancel_requested && <CancelControl mission={m} onDone={load} />}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
