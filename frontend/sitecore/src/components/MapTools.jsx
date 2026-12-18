import { Suspense, lazy, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { ErrorText, buttonCls, fileInputCls, inputCls } from '../../../shared/AppShell'
import * as api from '../api'
import { versionLabel } from './Preview'

// What a floor's draft offers on the Sites page once Edit is on, beside drawing on it: reloading the map from a ROS map
// file, and its route graph and zones as YAML with what the checks found; and, with every version shown, what can be
// done with the one selected. The YAML is written as a simulator floor
// writes its graph (apps.map.graph_yaml), checked as it is typed with each problem on its line, and drawn on the map
// before it is saved. Saving to the draft is a deliberate, audited step.

// Monaco is loaded only when the editor is shown.
const YamlEditor = lazy(() => import('./YamlEditor'))

const LEVEL_CLS = { error: 'text-danger', warning: 'text-warning', info: 'text-muted' }

// Reloads the map: a ROS map (the YAML file and the PGM or PNG it names), made by a robot's scan elsewhere. It goes
// into the draft, keeping its route graph, or makes a new draft. onDone(version): the draft it went into or made.
export function ReloadMap({ floorId, draft, onDone }) {
  const needed = !draft.width_cells   // a draft with no scan: the scan is most likely for it
  const [intoDraft, setIntoDraft] = useState(needed)
  useEffect(() => { setIntoDraft(needed) }, [draft.id, needed])
  const [yamlFile, setYamlFile] = useState(null)
  const [imageFile, setImageFile] = useState(null)
  const [reason, setReason] = useState('')
  const [error, setError] = useState('')
  const submit = async (e) => {
    e.preventDefault()
    const res = intoDraft ? await api.putGrid(draft.id, yamlFile, imageFile, reason)
      : await api.uploadVersion(floorId, yamlFile, imageFile, reason)
    if (!res.ok) return setError(res.error)
    setError('')
    setReason('')
    onDone(res.data)
  }
  return (
    <form onSubmit={submit} aria-label="Reload the map" className="space-y-2 text-sm text-muted">
      <p>A ROS map: the YAML file and the PGM or PNG it names.</p>
      <label className="flex items-center gap-2"><span className="w-16 shrink-0">YAML file</span>
        <input aria-label="YAML file" type="file" accept=".yaml,.yml" required className={`${fileInputCls} min-w-0 flex-1`}
          onChange={e => setYamlFile(e.target.files[0])} /></label>
      <label className="flex items-center gap-2"><span className="w-16 shrink-0">Image</span>
        <input aria-label="Image" type="file" accept=".pgm,.png" required className={`${fileInputCls} min-w-0 flex-1`}
          onChange={e => setImageFile(e.target.files[0])} /></label>
      <input aria-label="Reason" placeholder="Why (for example: re-scan after the ward refit)" className={`${inputCls} w-full`}
        value={reason} onChange={e => setReason(e.target.value)} />
      <label className="flex items-center gap-1">
        <input type="checkbox" checked={intoDraft} onChange={e => setIntoDraft(e.target.checked)} />
        Put it in {versionLabel(draft)}, keeping its route graph (otherwise it makes a new draft)
      </label>
      <ErrorText error={error} />
      <button type="submit" className={buttonCls}>Upload</button>
    </form>
  )
}

export function Findings({ checks }) {
  if (!checks) return <p className="text-sm text-muted">Checking…</p>
  const { summary, findings } = checks
  return (
    <div className="space-y-2">
      <p className="text-sm text-primary">
        {summary.error} error(s), {summary.warning} warning(s), {summary.info} note(s)
        {checks.zones_changed && ' · zones differ from the current version'}
      </p>
      <ul className="space-y-1 text-sm">
        {findings.map((f, i) => (
          <li key={i} className={LEVEL_CLS[f.level]}><span className="font-medium capitalize">{f.level}:</span> {f.message}</li>
        ))}
      </ul>
    </div>
  )
}

// The route graph and zones as text. yaml: useGraphText's, shared with the drawing. editable: false shows it read-only.
export function GraphEditor({ version, editable, yaml }) {
  const { text, type, errors, changed, reason, setReason, error } = yaml
  const [goTo, setGoTo] = useState(null)
  const [schema, setSchemaJson] = useState(null)
  useEffect(() => { api.getGraphSchema().then(res => { if (res.ok && res.data?.properties) setSchemaJson(res.data) }) }, [])

  return (
    <div className="space-y-2">
      <div className="h-96 border border-border rounded overflow-hidden" data-testid="graph-editor">
        <Suspense fallback={<p className="p-3 text-sm text-muted">Loading the editor…</p>}>
          <YamlEditor path={`map/version-${version.id}.yaml`} value={text} onChange={type} readOnly={!editable} goTo={goTo}
            schema={schema} problems={errors.map(p => ({ ...p, level: 'error' }))} />
        </Suspense>
      </div>
      {errors.length > 0 && (
        <ul className="space-y-1 text-sm text-danger">
          {errors.map((p, i) => (
            <li key={i}>
              {p.line ? (
                <button className="text-left hover:underline" onClick={() => setGoTo({ line: p.line, at: Date.now() })}>
                  Line {p.line}: {p.message}
                </button>
              ) : p.message}
            </li>
          ))}
        </ul>
      )}
      <ErrorText error={error} />
      {editable && (
        <div className="flex gap-2 items-center text-sm">
          <input aria-label="Reason for the change" className={`${inputCls} flex-1`} placeholder="What changed (optional)"
            value={reason} onChange={e => setReason(e.target.value)} />
          <span className="text-xs text-muted">{changed ? (errors.length ? 'Put the problems right to save' : 'Not saved: the map shows it') : 'Saved'}</span>
          <button className={buttonCls} disabled={!yaml.canSave} onClick={yaml.save}>Save to draft</button>
        </div>
      )}
    </div>
  )
}

// What can be done with one version, while every version is shown (Show all versions): roll back to it (an earlier
// published one, site.map_publish, with a reason), delete it (a draft, site.maps) and try the floor in a new draft
// scenario (site.simulations), which runs on the floor's draft map if it has one (CONVENTIONS 160). onChanged(): the
// floor's versions have changed.
export function VersionActions({ version, floorId, canMap, canPublish, canSimulate, onChanged }) {
  const [reason, setReason] = useState('')
  const [name, setName] = useState('')
  const [made, setMade] = useState(null)
  const [error, setError] = useState('')
  useEffect(() => { setReason(''); setName(''); setMade(null); setError('') }, [version.id])
  const draft = version.status === 'draft'
  const canRollBack = canPublish && !draft && !version.is_current
  const canDelete = canMap && draft
  if (!canRollBack && !canDelete && !canSimulate) return null
  const run = async (call) => {
    const res = await call()
    if (!res.ok) return setError(res.error)
    setError('')
    setReason('')
    onChanged()
  }
  const tryIt = async (e) => {
    e.preventDefault()
    const res = await api.tryInScenario(version.id, name.trim())
    if (!res.ok) return setError(res.error)
    setError('')
    setName('')
    setMade(res.data.name)
  }
  return (
    <section aria-label={`What to do with ${versionLabel(version)}`} className="border border-border rounded-lg p-4 space-y-3 text-sm">
      {canRollBack && (
        <div className="flex flex-wrap gap-2 items-center">
          <input aria-label="Reason for rolling back" placeholder="Why roll back" className={`${inputCls} flex-1`} value={reason}
            onChange={e => setReason(e.target.value)} />
          <button className={buttonCls} disabled={!reason.trim()}
            onClick={() => run(() => api.rollback(floorId, version.id, reason))}>Roll back to v{version.number}</button>
        </div>
      )}
      {canDelete && (
        <button className={buttonCls} onClick={() => {
          if (window.confirm('Delete this draft? What is drawn on it is lost.')) run(() => api.deleteDraft(version.id))
        }}>Delete draft</button>
      )}
      {canSimulate && (
        <form onSubmit={tryIt} className="flex flex-wrap gap-2 items-center">
          <span className="text-muted">Try this floor in a scenario:</span>
          <input aria-label="Scenario name" className={inputCls} placeholder="key, e.g. ground_trial" required
            value={name} onChange={e => setName(e.target.value)} />
          <button type="submit" className={buttonCls}>Make a draft scenario</button>
          {made && (
            <span className="text-success">
              Made {made}. <Link className="underline" to={`/simulation/definition?name=${encodeURIComponent(made)}`}>Open it</Link>
            </span>
          )}
        </form>
      )}
      <ErrorText error={error} />
    </section>
  )
}
