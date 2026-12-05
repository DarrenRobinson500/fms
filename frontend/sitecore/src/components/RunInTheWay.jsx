import { useEffect, useRef, useState } from 'react'
import { buttonCls, linkButtonCls } from '../../../shared/AppShell'
import { getRun, stopRun } from '../api'

// Only one live run at a time: when starting one is refused because another is going, this says which and
// offers to stop it. A stopped run takes a moment to end (it gives back the simulator's clock), so this waits
// until it has, then calls onEnded() so the new run can be started.

export const CHECK_EVERY_MS = 1000
const GIVE_UP_AFTER_MS = 30000

export default function RunInTheWay({ running, onEnded, onDismiss }) {
  const [state, setState] = useState(running.stopping ? 'stopping' : 'going')   // going, stopping, failed
  const [error, setError] = useState('')
  const timer = useRef(null)
  useEffect(() => () => clearTimeout(timer.current), [])

  const waitForEnd = (since) => {
    timer.current = setTimeout(async () => {
      const res = await getRun(running.id)
      if (res.ok && !['requested', 'running'].includes(res.data.status)) return onEnded(running)
      if (Date.now() - since > GIVE_UP_AFTER_MS) {
        setState('failed')
        return setError(`Run ${running.id} has not ended yet: see the Simulator page.`)
      }
      waitForEnd(since)
    }, CHECK_EVERY_MS)
  }
  useEffect(() => {
    if (running.stopping) waitForEnd(Date.now())   // already stopping: just wait
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const stop = async () => {
    setState('stopping')
    setError('')
    const res = await stopRun(running.id)
    // 409: it has ended meanwhile, which is what was wanted.
    if (!res.ok && res.status !== 409) {
      setState('going')
      return setError(res.error)
    }
    waitForEnd(Date.now())
  }

  return (
    <div role="alert" className="rounded border border-warning bg-amber-50 p-2 text-sm flex flex-wrap items-center gap-2">
      <span className="text-primary">
        Run {running.id} ({running.scenario_name}) is still going: only one live run at a time.
      </span>
      {state === 'going' && <button className={buttonCls} onClick={stop}>Stop run {running.id}</button>}
      {state === 'stopping' && <span className="text-muted">Stopping run {running.id}…</span>}
      {error && <span className="text-danger">{error}</span>}
      {onDismiss && <button className={linkButtonCls} onClick={onDismiss}>Leave it running</button>}
    </div>
  )
}
