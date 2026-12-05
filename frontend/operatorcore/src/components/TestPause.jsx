import { useCallback, useEffect, useState } from 'react'
import { getPause, setPause } from '../api'
import { STATUS_REFRESH_MS } from './FleetStop'

// Test pause: freezes everything, time included (apps.core.clock). Only offered where the server says it is
// available (FLEET_CLOCK=shared: development and the simulation environment), never on a site.

export function usePause() {
  const [pause, setState] = useState({ available: false, paused: false })
  const load = useCallback(async () => {
    const res = await getPause()
    if (res.ok && res.data && typeof res.data.available === 'boolean') setState(res.data)
  }, [])
  useEffect(() => {
    load()
    const timer = setInterval(load, STATUS_REFRESH_MS)
    return () => clearInterval(timer)
  }, [load])
  return [pause, setState]
}

export function PauseButton({ pause, onChange }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  if (!pause.available) return null
  const toggle = async () => {
    setBusy(true)
    const res = await setPause(!pause.paused)
    setBusy(false)
    setError(res.ok ? '' : res.error)
    if (res.ok) onChange(res.data)
  }
  return (
    <span className="flex items-center gap-2">
      <button onClick={toggle} disabled={busy} title="Test only: freezes robots, missions and the FMS's clock"
        className="border-2 border-warning text-warning rounded px-3 py-1 text-sm font-semibold hover:bg-amber-50 disabled:opacity-60">
        {pause.paused ? '▶ Resume (test)' : '⏸ Pause (test)'}
      </button>
      {error && <span role="status" className="text-xs text-danger">{error}</span>}
    </span>
  )
}

export function PauseBanner({ pause }) {
  if (!pause.paused) return null
  const at = pause.frozen_at ? new Date(pause.frozen_at * 1000).toLocaleTimeString() : ''
  return (
    <div role="status" className="mb-4 rounded-lg border-2 border-warning bg-amber-50 p-3 text-sm font-semibold text-warning">
      Test pause: everything is frozen{at ? ` at ${at}` : ''}, time included. Robots, missions and fleet control
      carry on from there when resumed.
    </div>
  )
}
