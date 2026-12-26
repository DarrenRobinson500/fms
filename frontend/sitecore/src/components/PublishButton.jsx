import { useCallback, useEffect, useState } from 'react'
import ConfirmDialog from '../../../shared/ConfirmDialog'
import * as api from '../api'

// Why the draft cannot be published by this person, or '' if it can. The server refuses for the same reasons.
function blocked(checks) {
  const [first, ...more] = checks.findings.filter(f => f.level === 'error')
  if (first) return first.message + (more.length ? ` And ${more.length} more: see the checks under YAML, with Edit on.` : '')
  if (checks.zones_changed && checks.edited_by_you) return 'Its zones differ from the published map and you have changed this draft, so someone else must publish it.'
  return ''
}

// Publishes a draft, for someone who may. While it cannot be published the button is disabled, with why beside it.
// number: the one it will get. unsaved: there is drawing not saved, which would be left out. behind: what publishing
// would undo, if anything. recheck: changes when the draft or its floor's stations have.
export default function PublishButton({ version, number, unsaved, behind, recheck, onPublished }) {
  const [checks, setChecks] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [asking, setAsking] = useState(null)   // the warnings to publish in spite of, while the question is open
  const read = useCallback(() => api.getChecks(version.id), [version.id])
  useEffect(() => {
    let live = true
    setChecks(null)
    setAsking(null)
    setError('')
    read().then(res => {
      if (!live) return
      if (res.ok) setChecks(res.data)
      else setError(res.error)
    })
    return () => { live = false }
  }, [read, recheck])

  const ask = async () => {
    setBusy(true)
    setError('')
    const found = await read()   // again: what is asked about is the draft as it is now
    if (found.ok) setChecks(found.data)
    else setError(found.error)
    if (found.ok && !blocked(found.data)) setAsking(found.data.findings.filter(f => f.level === 'warning').map(f => f.message))
    setBusy(false)
  }
  const publish = async () => {
    setBusy(true)
    setError('')
    const res = await api.publish(version.id, '', true)
    if (res.ok) return onPublished(res.data)
    setError(res.error)
    setBusy(false)
  }
  const cancel = useCallback(() => {
    if (busy) return   // already on its way
    setAsking(null)
    setError('')
  }, [busy])

  const why = unsaved ? 'Save the drawing first.' : checks ? blocked(checks) : error ? '' : 'Checking…'
  return (
    <>
      <button onClick={ask} disabled={busy || !checks || !!why}
        className="px-2.5 py-0.5 rounded border border-primary bg-primary text-white text-xs font-medium hover:opacity-90 disabled:opacity-40">Publish</button>
      {why && <span className="text-xs text-muted" data-testid="why-not">{why}</span>}
      {error && !asking && <span role="alert" className="text-xs text-danger">{error}</span>}
      {asking && (
        <ConfirmDialog title={`Publish v${number}?`} message="It becomes the live map, and robots are sent it." confirmLabel="Publish"
          busyLabel="Publishing…" busy={busy} error={error} onConfirm={publish} onCancel={cancel}>
          {behind && <p className="text-sm text-warning">{behind}</p>}
          {asking.length > 0 && (
            <div className="rounded border border-warning p-3 text-sm">
              <p className="font-medium text-warning">The checks found {asking.length} warning{asking.length === 1 ? '' : 's'}:</p>
              <ul className="mt-1 max-h-48 overflow-y-auto list-disc pl-5 text-primary">
                {asking.map((message, i) => <li key={i}>{message}</li>)}
              </ul>
            </div>
          )}
        </ConfirmDialog>
      )}
    </>
  )
}
