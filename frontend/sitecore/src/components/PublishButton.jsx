import { useCallback, useEffect, useState } from 'react'
import * as api from '../api'

const LISTED = 8   // warnings written out in the question; a browser cuts a longer one short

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
  const read = useCallback(() => api.getChecks(version.id), [version.id])
  useEffect(() => {
    let live = true
    setChecks(null)
    setError('')
    read().then(res => {
      if (!live) return
      if (res.ok) setChecks(res.data)
      else setError(res.error)
    })
    return () => { live = false }
  }, [read, recheck])

  const ask = (found) => {
    const warnings = found.findings.filter(f => f.level === 'warning').map(f => `- ${f.message}`)
    const more = warnings.length - LISTED
    return window.confirm([
      `Publish v${number}? It becomes the live map, and robots are sent it.`,
      behind,
      warnings.length && `The checks found ${warnings.length} warning(s):\n${warnings.slice(0, LISTED).join('\n')}`
        + (more > 0 ? `\nand ${more} more: see the checks under YAML, with Edit on.` : ''),
    ].filter(Boolean).join('\n\n'))
  }
  const publish = async () => {
    setBusy(true)
    setError('')
    const found = await read()   // again: what is asked about is the draft as it is now
    if (found.ok) setChecks(found.data)
    if (!found.ok) setError(found.error)
    else if (!blocked(found.data) && ask(found.data)) {
      const res = await api.publish(version.id, '', true)
      if (res.ok) return onPublished(res.data)
      setError(res.error)
    }
    setBusy(false)
  }

  const why = unsaved ? 'Save the drawing first.' : checks ? blocked(checks) : error ? '' : 'Checking…'
  return (
    <>
      <button onClick={publish} disabled={busy || !checks || !!why}
        className="px-2.5 py-0.5 rounded border border-primary bg-primary text-white text-xs font-medium hover:opacity-90 disabled:opacity-40">Publish</button>
      {why && <span className="text-xs text-muted" data-testid="why-not">{why}</span>}
      {error && <span role="alert" className="text-xs text-danger">{error}</span>}
    </>
  )
}
