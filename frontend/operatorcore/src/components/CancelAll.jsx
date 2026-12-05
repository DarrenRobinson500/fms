import { useState } from 'react'
import { ErrorText, buttonCls, inputCls, linkButtonCls } from '../../../shared/AppShell'
import { cancelAllMissions } from '../api'

// Cancel every active mission on the floor shown, with a reason (needs operator.mission_control). Queued ones end
// at once; those a robot has are marked, and the dispatcher stops each robot within a second.

export default function CancelAll({ floorId, onDone }) {
  const [open, setOpen] = useState(false)
  const [reason, setReason] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  if (!open) {
    return (
      <span className="flex items-center gap-2">
        <button className="text-danger hover:underline text-sm" onClick={() => { setOpen(true); setNotice('') }}>Cancel all</button>
        {notice && <span role="status" className="text-xs text-muted">{notice}</span>}
      </span>
    )
  }
  const submit = async (e) => {
    e.preventDefault()
    const res = await cancelAllMissions(floorId, reason)
    if (!res.ok) return setError(res.error)
    const { cancelled, stopping } = res.data
    setNotice(cancelled + stopping === 0 ? 'No missions to cancel.'
      : `${cancelled} cancelled${stopping ? `, ${stopping} robot${stopping === 1 ? '' : 's'} stopping` : ''}.`)
    setOpen(false)
    setReason('')
    setError('')
    onDone?.()
  }
  return (
    <form onSubmit={submit} className="flex flex-wrap items-center gap-2 px-2 pb-1">
      <input aria-label="Reason for cancelling all missions" className={inputCls} value={reason}
        onChange={e => setReason(e.target.value)} placeholder="Reason" required />
      <button className={buttonCls} disabled={!reason.trim()}>Cancel all missions</button>
      <button type="button" className={linkButtonCls} onClick={() => setOpen(false)}>Keep them</button>
      <ErrorText error={error} />
    </form>
  )
}
