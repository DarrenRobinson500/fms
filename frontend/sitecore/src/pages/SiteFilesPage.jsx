import { Suspense, lazy, useEffect, useState } from 'react'
import { ErrorText, buttonCls, inputCls, linkButtonCls } from '../../../shared/AppShell'
import { apiFetch } from '../../../shared/auth'
import * as api from '../api'

// Site files (apps.site.site_file): a whole site (floors, stations, each floor's route graph) as one YAML file,
// to keep, compare, or carry to another FMS. Importing is two steps: Plan shows what would change, worked out
// by doing it and undoing it; Apply makes exactly those changes, or nothing if anything changed since. An
// import adds and updates; it never deletes, never publishes a map (a changed route graph becomes a draft to
// check and publish on the Maps page) and never touches robots. Importing needs site.sites.

const YamlEditor = lazy(() => import('../components/YamlEditor'))
const DO_CLS = { create: 'text-success', update: 'text-warning', draft: 'text-warning', keep: 'text-muted',
  unchanged: 'text-muted', skip: 'text-muted' }
const DO_TEXT = { create: 'Add', update: 'Change', draft: 'New draft map', keep: 'Keep', unchanged: 'No change', skip: 'Skip' }

function Panel({ title, children }) {
  return (
    <section className="bg-surface border border-border rounded-lg p-4 space-y-3">
      <h2 className="text-sm font-semibold text-primary uppercase tracking-wide">{title}</h2>
      {children}
    </section>
  )
}

export default function SiteFilesPage({ editable }) {
  const [sites, setSites] = useState([])
  const [siteId, setSiteId] = useState('')
  const [text, setText] = useState('')
  const [plan, setPlan] = useState(null)
  const [done, setDone] = useState(null)
  const [error, setError] = useState('')

  useEffect(() => {
    api.getSites().then(res => {
      if (!res.ok) return setError(res.error)
      setSites(res.data)
      if (res.data[0]) setSiteId(String(res.data[0].id))
    })
  }, [])

  const download = async () => {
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
    if (!res.ok) {
      setPlan(null)
      return setError(res.error)
    }
    setError('')
    setPlan(null)
    setDone(res.data.actions.filter(a => !['unchanged', 'keep'].includes(a.do)).length)
  }

  const changes = plan?.actions.filter(a => !['unchanged', 'keep', 'skip'].includes(a.do)) || []
  return (
    <div className="space-y-4">
      <ErrorText error={error} />
      <Panel title="Export">
        <div className="flex gap-2 items-center text-sm text-muted">
          <label>Site{' '}
            <select aria-label="Site" className={inputCls} value={siteId} onChange={e => setSiteId(e.target.value)}>
              {sites.map(s => <option key={s.id} value={s.id}>{s.name}</option>)}
            </select>
          </label>
          <button className={buttonCls} disabled={!siteId} onClick={download}>Download site file</button>
        </div>
        <p className="text-xs text-muted">The site&apos;s floors, their stations, and each floor&apos;s current route graph.</p>
      </Panel>
      {editable ? (
        <Panel title="Import">
          <p className="text-sm text-muted">
            Paste or open a site file, plan it to see what would change, then apply. An import adds and updates; it
            never deletes, never publishes a map (a changed route graph becomes a draft on the Maps page) and never
            touches robots.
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
              <button className={buttonCls} disabled={!changes.length} onClick={apply}>
                Apply {changes.length} change(s)
              </button>
            )}
            {plan && <button className={linkButtonCls} onClick={() => setPlan(null)}>Clear the plan</button>}
          </div>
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
        </Panel>
      ) : (
        <p className="text-sm text-muted">Importing a site file needs the Site admin function.</p>
      )}
    </div>
  )
}
