import { Suspense, lazy, useState } from 'react'
import { ErrorText, buttonCls, linkButtonCls } from '../../../shared/AppShell'
import { apiFetch } from '../../../shared/auth'
import * as api from '../api'

// Site files (apps.site.site_file): a whole site (floors, stations, each floor's route graph) as one YAML file, to keep,
// compare, or carry to another FMS. Each site's panel on the Sites page has Export and Import. Importing is two steps:
// Plan shows what would change, worked out by doing it and undoing it; Apply makes exactly those changes, or nothing
// if anything changed since. An import adds and updates; it never deletes, never publishes a map (a changed route
// graph becomes a draft to check and publish) and never touches robots. Importing needs site.sites.

const YamlEditor = lazy(() => import('./YamlEditor'))
const DO_CLS = { create: 'text-success', update: 'text-warning', draft: 'text-warning', keep: 'text-muted',
  unchanged: 'text-muted', skip: 'text-muted' }
const DO_TEXT = { create: 'Add', update: 'Change', draft: 'New draft map', keep: 'Keep', unchanged: 'No change', skip: 'Skip' }

// Downloads the site's file under the name the server gives it.
export async function exportSite(siteId) {
  const res = await apiFetch(api.siteFileUrl(siteId))
  if (!res?.ok || typeof URL.createObjectURL !== 'function') return
  const name = (res.headers?.get?.('Content-Disposition') || '').match(/filename="([^"]+)"/)?.[1] || 'site.yaml'
  const url = URL.createObjectURL(await res.blob())
  const a = document.createElement('a')
  a.href = url
  a.download = name
  a.click()
  URL.revokeObjectURL(url)
}

// onApplied(): after an import, so the page reads its sites and floors again. onClose(): Cancel.
export function ImportSite({ onApplied, onClose }) {
  const [text, setText] = useState('')
  const [plan, setPlan] = useState(null)
  const [done, setDone] = useState(null)
  const [error, setError] = useState('')

  const edit = (value) => {
    setText(value)
    setPlan(null)
    setDone(null)
  }
  const openFile = async (e) => {
    const file = e.target.files?.[0]
    if (file) edit(await file.text())
  }
  const makePlan = async () => {
    const res = await api.planSiteFile(text)
    if (!res.ok) return setError(res.error)
    setError('')
    setPlan(res.data)
  }
  const apply = async () => {
    const res = await api.applySiteFile(text, plan.token)
    setPlan(null)
    if (!res.ok) return setError(res.error)
    setError('')
    setDone(res.data.actions.filter(a => !['unchanged', 'keep'].includes(a.do)).length)
    onApplied()
  }

  const changes = plan?.actions.filter(a => !['unchanged', 'keep', 'skip'].includes(a.do)) || []
  return (
    <section aria-label="Import a site file" className="border border-border rounded-lg p-4 space-y-3">
      <div className="flex items-center gap-3">
        <h3 className="text-sm font-semibold text-primary">Import a site file</h3>
        <button className={`${linkButtonCls} ml-auto`} onClick={onClose}>Close</button>
      </div>
      <p className="text-sm text-muted">
        Paste or open a site file, plan it to see what would change, then apply. An import adds and updates; it never
        deletes, never publishes a map (a changed route graph becomes a draft) and never touches robots.
      </p>
      <label className="text-sm text-muted">Open a file{' '}
        <input aria-label="Site file" type="file" accept=".yaml,.yml" onChange={openFile} />
      </label>
      <div className="h-80 border border-border rounded overflow-hidden">
        <Suspense fallback={<p className="p-3 text-sm text-muted">Loading the editor…</p>}>
          <YamlEditor path="site-file/import.yaml" value={text} onChange={edit} />
        </Suspense>
      </div>
      <div className="flex gap-2 items-center">
        <button className={buttonCls} disabled={!text.trim()} onClick={makePlan}>Plan</button>
        {plan && !plan.errors.length && (
          <button className={buttonCls} disabled={!changes.length} onClick={apply}>Apply {changes.length} change(s)</button>
        )}
        {plan && <button className={linkButtonCls} onClick={() => setPlan(null)}>Clear the plan</button>}
      </div>
      <ErrorText error={error} />
      {done != null && <p className="text-sm text-success">Applied {done} change(s).</p>}
      {plan?.errors.length > 0 && (
        <ul className="text-sm text-danger list-disc pl-5" aria-label="Problems">
          {plan.errors.map((e, i) => <li key={i}>{e}</li>)}
        </ul>
      )}
      {plan && !plan.errors.length && (
        <table className="w-full text-sm text-primary" aria-label="Plan">
          <thead className="text-left text-muted"><tr><th>What</th><th>Would</th><th>Detail</th></tr></thead>
          <tbody>
            {plan.actions.map((a, i) => (
              <tr key={i}><td>{a.what}</td><td className={DO_CLS[a.do]}>{DO_TEXT[a.do] || a.do}</td>
                <td className="text-muted">{a.detail}</td></tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  )
}
