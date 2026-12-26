import { useCallback, useEffect, useState } from 'react'
import { ErrorText, buttonCls, inputCls, linkButtonCls } from '../../../shared/AppShell'
import AskForm from '../components/AskForm'
import CancelAll from '../components/CancelAll'
import { cancelMission, getMissions, getStations } from '../api'

// Missions: the list (active or ended, by floor), asking for one, and cancelling. Cancelling your own needs
// operator.missions, anyone's operator.mission_control; the server decides and says why if not.

export const MISSIONS_REFRESH_MS = 3000
const STATUS_CLS = { failed: 'text-danger', cancelled: 'text-muted', closed: 'text-success', rejected: 'text-danger',
  queued: 'text-warning' }
const label = (s) => s.replaceAll('_', ' ')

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
      {canAsk && <AskForm stations={stations.filter(s => !floorId || s.floor === floorId)} onDone={load}
        className="bg-surface border border-border rounded-lg p-4" />}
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
