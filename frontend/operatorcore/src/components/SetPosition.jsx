import { useState } from 'react'
import { ErrorText, buttonCls, inputCls, linkButtonCls } from '../../../shared/AppShell'
import { setRobotPosition } from '../api'

// Telling a robot where it is when it has lost itself (ICD Recovery: initPosition). The first click on the map
// puts the robot, the second points its heading; or type them. A reason is required: it goes in the audit log.
// The FMS refuses a robot that is driving, offline or not on this floor's map, and snaps to a node within 1 m.

const fixed = (n, digits) => (n == null || Number.isNaN(n) ? '' : String(Number(n.toFixed(digits))))

export default function SetPosition({ robot, pose, onPose, step, onStep, onDone }) {
  const [reason, setReason] = useState('')
  const [error, setError] = useState('')
  const [sent, setSent] = useState('')
  if (!robot) return null
  if (step === 'off') {
    return (
      <div className="px-2 pb-1 text-sm">
        <button className={linkButtonCls} onClick={() => {
          setError('')
          setSent('')
          onPose({ x: robot.x ?? 0, y: robot.y ?? 0, theta: robot.theta ?? 0 })
          onStep('place')
        }}>Set {robot.name}&apos;s position</button>
        {sent && <p className="text-xs text-success">{sent}</p>}
      </div>
    )
  }
  const degrees = (pose.theta * 180) / Math.PI
  const submit = async (e) => {
    e.preventDefault()
    const res = await setRobotPosition(robot.id, pose.x, pose.y, pose.theta, reason)
    if (!res.ok) return setError(res.error)
    setReason('')
    setSent(`Position sent to ${robot.name}.`)
    onDone()
  }
  const set = (field, value) => onPose({ ...pose, [field]: value })
  return (
    <form onSubmit={submit} className="px-2 pb-2 space-y-2 text-sm" aria-label={`Set ${robot.name}'s position`}>
      <p className="text-xs text-muted">
        {step === 'place' ? 'Click the map where the robot is.' : 'Click the map in the direction it faces.'}
      </p>
      <div className="flex gap-2">
        <label className="flex-1 text-xs text-muted">x (m)
          <input aria-label="x (m)" type="number" step="0.01" className={inputCls} value={fixed(pose.x, 2)}
            onChange={e => set('x', Number(e.target.value))} /></label>
        <label className="flex-1 text-xs text-muted">y (m)
          <input aria-label="y (m)" type="number" step="0.01" className={inputCls} value={fixed(pose.y, 2)}
            onChange={e => set('y', Number(e.target.value))} /></label>
        <label className="flex-1 text-xs text-muted">Heading (°)
          <input aria-label="Heading (°)" type="number" step="1" min="-180" max="180" className={inputCls}
            value={fixed(degrees, 0)} onChange={e => set('theta', (Number(e.target.value) * Math.PI) / 180)} /></label>
      </div>
      <input aria-label="Reason for setting the position" className={inputCls} value={reason}
        onChange={e => setReason(e.target.value)} placeholder="Why, e.g. robot lost after being pushed" required />
      <div className="flex gap-2">
        <button className={buttonCls} disabled={!reason.trim()}>Send position</button>
        <button type="button" className={linkButtonCls} onClick={() => onStep('off')}>Cancel</button>
      </div>
      <ErrorText error={error} />
    </form>
  )
}
