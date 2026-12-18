import { useCallback, useEffect, useState } from 'react'
import { ErrorText, linkButtonCls } from '../../../shared/AppShell'
import { acknowledgeAlert, getAlerts } from '../api'
import { AlertPicture } from '../components/RobotCamera'

// Alerts, most recent first. An alert about a condition (a robot offline, kept waiting) clears itself when the
// condition ends; one about an event (a mission failed) clears when acknowledged.

export const ALERTS_REFRESH_MS = 3000
const SEVERITY_CLS = { critical: 'text-danger font-semibold', warning: 'text-warning', info: 'text-muted' }
const when = (iso) => (iso ? new Date(iso).toLocaleString() : '')

export default function AlertsPage({ onChange, canSeeCamera }) {
  const [which, setWhich] = useState('open')
  const [alerts, setAlerts] = useState([])
  const [error, setError] = useState('')
  const load = useCallback(async () => {
    const res = await getAlerts(which)
    if (!res.ok) return setError(res.error)
    setError('')
    setAlerts(res.data?.results || [])
  }, [which])
  useEffect(() => {
    load()
    const timer = setInterval(load, ALERTS_REFRESH_MS)
    return () => clearInterval(timer)
  }, [load])
  const acknowledge = async (id) => {
    const res = await acknowledgeAlert(id)
    if (!res.ok) return setError(res.error)
    load()
    onChange?.()
  }
  return (
    <div className="space-y-3">
      <div className="flex gap-3 text-sm">
        {[['open', 'Open'], ['all', 'All']].map(([v, l]) => (
          <button key={v} onClick={() => setWhich(v)} className={which === v ? 'font-medium text-primary underline' : 'text-muted'}>{l}</button>
        ))}
      </div>
      <ErrorText error={error} />
      <ul className="bg-surface border border-border rounded-lg divide-y divide-border text-sm">
        {alerts.length === 0 && <li className="p-3 text-muted">No {which === 'open' ? 'open ' : ''}alerts.</li>}
        {alerts.map(a => (
          <li key={a.id} className="p-3 flex justify-between gap-4">
            <div>
              <p className={SEVERITY_CLS[a.severity]}>{a.message}</p>
              <p className="text-xs text-muted">
                Raised {when(a.raised_at)}{a.cleared_at ? `; cleared ${when(a.cleared_at)}` : ''}
                {a.acknowledged_by_name ? `; acknowledged by ${a.acknowledged_by_name}` : ''}
              </p>
              {canSeeCamera && a.picture && <AlertPicture key={a.picture} id={a.picture} name={a.robot_name} />}
            </div>
            {!a.acknowledged_at && <button className={linkButtonCls} onClick={() => acknowledge(a.id)}>Acknowledge</button>}
          </li>
        ))}
      </ul>
    </div>
  )
}
