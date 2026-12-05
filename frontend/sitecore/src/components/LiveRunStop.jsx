import { useCallback, useEffect, useRef, useState } from 'react'
import { buttonCls } from '../../../shared/AppShell'
import { getLiveRun, stopRun } from '../api'

// The live run going now, if any (started here or anywhere else), with a button to stop it. It is checked
// every few seconds, so a run that ends of its own accord takes its button with it. One stopped here says so
// until it has ended (a live run takes a moment: it gives back the simulator's clock).

export const LIVE_CHECK_MS = 2000

export default function LiveRunStop({ nudge }) {
  const [run, setRun] = useState(null)
  const [stopping, setStopping] = useState(null)   // the id of the run stopped here
  const [ended, setEnded] = useState(null)         // ... once it has ended
  const [error, setError] = useState('')
  const stoppingRef = useRef(null)

  const load = useCallback(async () => {
    const res = await getLiveRun()
    if (!res.ok || !res.data || !('run' in res.data)) return
    const now = res.data.run
    if (stoppingRef.current && now?.id !== stoppingRef.current) {
      setEnded(stoppingRef.current)
      stoppingRef.current = null
      setStopping(null)
    }
    setRun(now)
  }, [])
  useEffect(() => {
    load()
    const timer = setInterval(load, LIVE_CHECK_MS)
    return () => clearInterval(timer)
  }, [load, nudge])

  const stop = async () => {
    setError('')
    setEnded(null)
    stoppingRef.current = run.id
    setStopping(run.id)
    const res = await stopRun(run.id)
    if (!res.ok && res.status !== 409) {   // 409: it had ended already
      stoppingRef.current = null
      setStopping(null)
      return setError(res.error)
    }
    load()
  }

  return (
    <span className="flex items-center gap-2 text-xs">
      {run && stopping !== run.id && !run.stop_requested && (
        <button className={buttonCls} onClick={stop} title={`Stop run ${run.id} (${run.scenario_name}): its robots go offline`}>
          Stop Run {run.id}
        </button>
      )}
      {run && (stopping === run.id || run.stop_requested) && <span className="text-muted">Stopping run {run.id}…</span>}
      {!run && ended && <span className="text-muted">Run {ended} has ended</span>}
      {error && <span className="text-danger">{error}</span>}
    </span>
  )
}
