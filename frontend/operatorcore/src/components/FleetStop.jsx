import { useCallback, useEffect, useState } from 'react'
import { ErrorText, buttonCls, inputCls } from '../../../shared/AppShell'
import { getFleetStatus, resumeAll, resumeFloor, stopFleet } from '../api'

// Fleet stop (FMS-SAF-08): one click sends a stop to every robot, with no question first; nothing should slow
// a stop. Resuming is deliberate, with a reason: every robot or one floor's (the banner), or one robot (Robots page).

export const STATUS_REFRESH_MS = 2000

export function StopButton({ onStopped }) {
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const stop = async () => {
    setBusy(true)
    const res = await stopFleet()
    setBusy(false)
    setMessage(res.ok ? res.data.detail : res.error)
    if (res.ok) onStopped?.()
  }
  return (
    <span className="flex items-center gap-2">
      <button onClick={stop} disabled={busy}
        className="bg-danger text-white rounded px-4 py-1.5 text-sm font-bold uppercase tracking-wide hover:opacity-90 disabled:opacity-60">
        Stop fleet
      </button>
      {message && <span role="status" className="text-xs text-muted">{message}</span>}
    </span>
  )
}

export function useFleetStatus() {
  const [status, setStatus] = useState({ stopped: [], alerts_open: 0, alerts_critical: 0 })
  const load = useCallback(async () => {
    const res = await getFleetStatus()
    if (res.ok) setStatus(res.data)
  }, [])
  useEffect(() => {
    load()
    const timer = setInterval(load, STATUS_REFRESH_MS)
    return () => clearInterval(timer)
  }, [load])
  return [status, load]
}

export function StopBanner({ status, floors, canResume, onChange }) {
  const [floor, setFloor] = useState('')   // '' is every robot, those on no floor too
  const [reason, setReason] = useState('')
  const [error, setError] = useState('')
  const stopped = status.stopped || []
  if (!stopped.length) return null
  const stoppedFloors = floors.filter(f => stopped.some(r => r.floor === f.id))
  const chosen = stoppedFloors.some(f => String(f.id) === floor) ? floor : ''
  const count = (f) => stopped.filter(r => r.floor === f.id).length
  const resume = async (e) => {
    e.preventDefault()
    const res = chosen ? await resumeFloor(chosen, reason) : await resumeAll(reason)
    if (!res.ok) return setError(res.error)
    setError('')
    setFloor('')
    setReason('')
    onChange?.()
  }
  return (
    <div role="alert" className="mb-4 rounded-lg border-2 border-danger bg-red-50 p-3 text-sm flex flex-wrap items-center gap-3">
      <span className="font-semibold text-danger">
        Fleet stop: {stopped.length} robot{stopped.length === 1 ? '' : 's'} stopped.
      </span>
      {canResume && (
        <form onSubmit={resume} className="flex flex-wrap items-center gap-2">
          <select aria-label="Robots to resume" className={inputCls} value={chosen} onChange={e => setFloor(e.target.value)}>
            <option value="">All robots ({stopped.length})</option>
            {stoppedFloors.map(f => <option key={f.id} value={f.id}>{f.site_name ? `${f.site_name} · ${f.name}` : f.name} ({count(f)})</option>)}
          </select>
          <input aria-label="Reason for resuming" className={inputCls} placeholder="Why it is safe to go on"
            value={reason} onChange={e => setReason(e.target.value)} required />
          <button className={buttonCls} disabled={!reason.trim()}>{chosen ? 'Resume floor' : 'Resume all'}</button>
        </form>
      )}
      {!canResume && <span className="text-muted">A fleet operator can resume them.</span>}
      <ErrorText error={error} />
    </div>
  )
}
