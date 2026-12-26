import { useState } from 'react'
import { ErrorText, buttonCls, inputCls } from '../../../shared/AppShell'
import { MISSION_KINDS, PRIORITIES, askMission } from '../api'

// Asking for a mission between the stations given: on the Missions page, and beside the live map. The server says
// why if it refuses one.

export default function AskForm({ stations, onDone, className = '' }) {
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
    onDone?.()
  }
  const options = (kinds) => stations.filter(s => !kinds || kinds.includes(s.kind))
    .map(s => <option key={s.id} value={s.id}>{s.name} ({s.floor_name})</option>)
  return (
    <form onSubmit={submit} className={`flex flex-wrap items-end gap-3 text-sm ${className}`}>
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
