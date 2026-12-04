import { useCallback, useEffect, useState } from 'react'
import { ErrorText, buttonCls, inputCls, linkButtonCls } from '../../../shared/AppShell'
import { getRobots, resumeRobot } from '../api'
import { TONE_CLS, robotState } from '../useFleetFeed'

// Every robot with what it is saying now, refreshed every two seconds, and resuming one after a fleet stop
// (operator.fleet_resume, with a reason).

export const ROBOTS_REFRESH_MS = 2000

function ResumeControl({ robot, onDone }) {
  const [open, setOpen] = useState(false)
  const [reason, setReason] = useState('')
  const [error, setError] = useState('')
  if (!open) return <button className={linkButtonCls} onClick={() => setOpen(true)}>Resume</button>
  const submit = async (e) => {
    e.preventDefault()
    const res = await resumeRobot(robot.id, reason)
    if (!res.ok) return setError(res.error)
    setOpen(false)
    onDone()
  }
  return (
    <form onSubmit={submit} className="flex items-center gap-2">
      <input aria-label={`Reason for resuming ${robot.name}`} className={inputCls} value={reason}
        onChange={e => setReason(e.target.value)} placeholder="Why it is safe to go on" required />
      <button className={buttonCls} disabled={!reason.trim()}>Resume {robot.name}</button>
      <ErrorText error={error} />
    </form>
  )
}

export default function RobotsPage({ status, canResume, onChange }) {
  const [robots, setRobots] = useState([])
  const [error, setError] = useState('')
  const load = useCallback(async () => {
    const res = await getRobots()
    if (!res.ok) return setError(res.error)
    setError('')
    setRobots(res.data)
  }, [])
  useEffect(() => {
    load()
    const timer = setInterval(load, ROBOTS_REFRESH_MS)
    return () => clearInterval(timer)
  }, [load])
  const stopped = new Set((status.stopped || []).map(r => r.id))
  return (
    <div className="space-y-3">
      <ErrorText error={error} />
      <table className="w-full text-sm bg-surface border border-border rounded-lg">
        <thead className="text-left text-xs text-muted uppercase">
          <tr><th className="p-2">Robot</th><th className="p-2">State</th><th className="p-2">Battery</th>
            <th className="p-2">Where</th><th className="p-2">Problems</th><th className="p-2" /></tr>
        </thead>
        <tbody>
          {robots.map(r => {
            const live = { ...(r.live || {}), stopped: stopped.has(r.id) }
            const state = robotState(live)
            return (
              <tr key={r.id} className="border-t border-border">
                <td className="p-2 font-medium text-primary">{r.name}{r.status !== 'active' && <span className="text-muted"> ({r.status})</span>}</td>
                <td className={`p-2 ${TONE_CLS[state.tone]}`}>{state.label}</td>
                <td className="p-2">{live.battery != null ? `${Math.round(live.battery)}%` : ''}{live.charging ? ' charging' : ''}</td>
                <td className="p-2 text-muted">{live.last_node_id || (live.x != null ? `${live.x.toFixed(1)}, ${live.y.toFixed(1)}` : '')}</td>
                <td className="p-2 text-danger">{(live.errors || []).map(e => e.description || e.type).join(', ')}</td>
                <td className="p-2">{canResume && stopped.has(r.id) && <ResumeControl robot={r} onDone={() => { load(); onChange?.() }} />}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}
