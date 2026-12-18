import { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { ErrorText, buttonCls, inputCls } from '../../../shared/AppShell'
import { apiFetch } from '../../../shared/auth'
import * as api from '../api'

// One set of robot models (CONVENTIONS 159): each is the specification of a robot, a YAML document of its own with
// versions. Its latest published version is what real robots of the model run on and what scenarios that name it
// (by its key) are run with. A published version never changes; publishing starts an identical draft to change
// next. The library's models (scenarios/robot_models/) are read-only here and changed through the repository.
// What a model can traverse (FMS-MAP-06), its battery and power draw (FMS-NRG-01) and its charge levels
// (FMS-NRG-02, 03, a quick change of their own) are all in it; with several compartments a robot carries several
// missions from one source in one trip (CONVENTIONS 116, 117).
const YamlEditor = lazy(() => import('../components/YamlEditor'))

const FIELDS = [
  ['name', 'Name', 'text'],
  ['footprint_length_m', 'Length (m)', 'number'],
  ['footprint_width_m', 'Width (m)', 'number'],
  ['min_run_width_m', 'Min run width (m)', 'number'],
  ['max_speed_mps', 'Max speed (m/s)', 'number'],
  ['payload_kg', 'Payload (kg)', 'number'],
  ['compartments', 'Compartments', 'number'],
]
const ENERGY = [
  ['capacity_wh', 'Battery (Wh)', '1000'],
  ['idle_w', 'Idle draw (W)', '20'],
  ['drive_w', 'Driving draw (W)', '150'],
  ['lamp_w', 'Lamp draw (W)', '0'],
  ['charge_w', 'Charging rate (W)', '500'],
]
const LEVELS = [
  ['opportunistic_pct', 'Charge when idle below (%)', '60'],
  ['must_pct', 'Must charge below (%)', '25'],
  ['critical_pct', 'Critical below (%)', '15'],
  ['reserve_pct', 'Reserve at the charger (%)', '15'],
]
const DEFAULTS = Object.fromEntries([...ENERGY, ...LEVELS].map(([k, , v]) => [k, v]))
const CAPABILITIES = [['transport', 'Transport'], ['uv_surface', 'UV surface'], ['uv_air', 'UV air']]
const EMPTY = { key: '', name: '', footprint_length_m: '', footprint_width_m: '', min_run_width_m: '', max_speed_mps: '',
  payload_kg: '0', compartments: '1', compartments_lock: false, capabilities: [], ...DEFAULTS }
const SAVE_AFTER_MS = 1000
const CHECK_AFTER_MS = 600
const chipCls = 'px-2 py-0.5 rounded border text-xs disabled:opacity-50'

// The YAML a new model starts as, from the boxes in the table's last row.
function newModelText(v) {
  const n = (k) => Number(v[k])
  return [
    `name: ${v.name.trim()}`,
    ...FIELDS.slice(1).map(([k]) => `${k}: ${n(k)}`),
    `compartments_lock: ${v.compartments_lock}`,
    `capabilities: [${v.capabilities.join(', ')}]`,
    `battery: {${ENERGY.map(([k]) => `${k}: ${n(k)}`).join(', ')}}`,
    `charge: {${LEVELS.map(([k]) => `${k}: ${n(k)}`).join(', ')}}`,
    '',
  ].join('\n')
}

function useLatest(fn, delay) {
  const timer = useRef(null)
  useEffect(() => () => clearTimeout(timer.current), [])
  return useCallback((...args) => {
    clearTimeout(timer.current)
    timer.current = setTimeout(() => fn(...args), delay)
  }, [fn, delay])
}

async function download(path, filename) {
  const res = await apiFetch(path)
  if (!res?.ok || typeof URL.createObjectURL !== 'function') return
  const url = URL.createObjectURL(await res.blob())
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  URL.revokeObjectURL(url)
}

const levelsOf = (row) => Object.fromEntries(LEVELS.map(([k]) => [k, row[`charge_${k}`]]))

// The quick change of a published model's charge levels: published as a version of its own, with a reason.
function LevelsEditor({ model, onDone }) {
  const [open, setOpen] = useState(false)
  const [values, setValues] = useState({})
  const [reason, setReason] = useState('')
  const [error, setError] = useState('')
  if (!open) {
    return <button className="text-accent hover:underline text-sm" onClick={(e) => {
      e.stopPropagation()
      setValues(Object.fromEntries(Object.entries(levelsOf(model)).map(([k, v]) => [k, String(v)])))
      setOpen(true)
    }}>Charge levels</button>
  }
  const save = async (e) => {
    e.preventDefault()
    const res = await api.setChargeLevels(model.key, Object.fromEntries(LEVELS.map(([k]) => [k, Number(values[k])])), reason)
    if (!res.ok) return setError(res.error)
    setOpen(false)
    onDone(model.key)
  }
  return (
    <form onSubmit={save} onClick={e => e.stopPropagation()} className="flex flex-wrap items-end gap-2 text-sm text-muted py-2">
      {LEVELS.map(([k, l]) => (
        <label key={k} className="flex flex-col">{l}
          <input aria-label={`${model.name}: ${l}`} className={`${inputCls} w-24`} type="number" step="any" min="0"
            max="100" required value={values[k]} onChange={e => setValues({ ...values, [k]: e.target.value })} />
        </label>
      ))}
      <label className="flex flex-col">Reason
        <input aria-label={`${model.name}: reason for the new levels`} className={`${inputCls} w-48`} value={reason}
          onChange={e => setReason(e.target.value)} />
      </label>
      <button type="submit" className={buttonCls}>Publish levels</button>
      <ErrorText error={error} />
    </form>
  )
}

// One model's document: its versions, its YAML (the draft, typed into and saved as you go, or a version shown
// read-only), the checks, Publish and Download.
function ModelEditor({ name, editable, onPublished, reloadKey }) {
  const [doc, setDoc] = useState(null)
  const [viewing, setViewing] = useState('draft')
  const [text, setText] = useState('')
  const [checked, setChecked] = useState(null)
  const [saveState, setSaveState] = useState('')
  const [publishing, setPublishing] = useState(false)
  const [reason, setReason] = useState('')
  const [error, setError] = useState('')
  const sha = useRef(null)
  const checkSeq = useRef(0)

  const runCheck = useCallback(async (yaml) => {
    const seq = ++checkSeq.current
    const res = await api.checkScenario(yaml, name, 'robot_model')
    if (seq === checkSeq.current && res.ok) setChecked(res.data)
  }, [name])
  const checkSoon = useLatest(runCheck, CHECK_AFTER_MS)

  const open = useCallback(async (version = 'draft') => {
    const res = await api.getScenario(name, 'robot_model')
    if (!res.ok) return setError(res.error)
    setDoc(res.data)
    sha.current = res.data.draft_sha256 || null
    let yaml = res.data.source === 'site' ? res.data.draft_yaml : res.data.yaml
    if (version !== 'draft') {
      const v = await api.getScenarioVersion(name, version, 'robot_model')
      if (v.ok) yaml = v.data.yaml
    }
    setError('')
    setSaveState('')
    setPublishing(false)
    setViewing(version)
    setText(yaml)
    runCheck(yaml)
  }, [name, runCheck])
  useEffect(() => { open() }, [open, reloadKey])

  const save = useLatest(useCallback(async (yaml) => {
    const res = await api.saveScenarioDraft(name, yaml, 'robot_model', sha.current)
    if (!res.ok) return setSaveState(`Not saved: ${res.error}`)
    sha.current = res.data.draft_sha256
    setDoc(d => (d ? { ...d, draft: res.data.draft } : d))
    setSaveState(`Saved ${new Date().toLocaleTimeString()}`)
  }, [name]), SAVE_AFTER_MS)

  if (!doc) return <ErrorText error={error} />
  const mine = doc.source === 'site'
  const canType = editable && mine && viewing === 'draft'
  const type = (yaml) => {
    setText(yaml)
    setSaveState('Unsaved changes')
    save(yaml)
    checkSoon(yaml)
  }
  const publish = async (e) => {
    e.preventDefault()
    const res = await api.publishScenario(name, text, reason, 'robot_model')
    if (!res.ok) {
      setError(res.error)
      if (res.body?.errors) setChecked(c => ({ ...(c || {}), errors: res.body.errors }))
      return
    }
    setReason('')
    await open()
    setSaveState(`Published v${res.data.version.number}: robots of this model use it now`)
    onPublished()
  }
  const published = (doc.versions || []).filter(v => v.status !== 'draft').sort((a, b) => a.number - b.number)
  const latest = published[published.length - 1]
  const problems = [
    ...(checked?.errors || []).map(p => ({ ...p, level: 'error' })),
    ...(checked?.warnings || []).map(p => ({ ...p, level: 'warning' })),
  ]
  const errors = checked?.errors?.length || 0
  const shown = viewing === 'draft' ? null : published.find(v => v.number === viewing)
  return (
    <section aria-label={`Robot model ${name}`} className="border-t border-border pt-3 space-y-2">
      <div className="flex flex-wrap items-center gap-1.5">
        <h3 className="text-sm font-semibold text-primary mr-2">{name}</h3>
        <div role="group" aria-label="Robot model versions" className="flex flex-wrap gap-1.5">
          {published.map(v => (
            <button key={v.number} aria-pressed={viewing === v.number} onClick={() => open(v.number)}
              title={v === latest ? 'Robots of this model use this one' : undefined}
              className={`${chipCls} inline-flex items-center gap-1 ${viewing === v.number ? 'border-primary bg-primary text-white' : 'border-border text-muted'}`}>
              {v === latest && <span aria-hidden="true" className="w-2 h-2 rounded-full bg-green-500" />}
              v{v.number} · {v === latest ? 'Published' : 'Superseded'}
            </button>
          ))}
          {mine && doc.draft && (
            <button aria-pressed={viewing === 'draft'} onClick={() => open()}
              className={`${chipCls} ${viewing === 'draft' ? 'border-warning bg-warning text-white' : 'border-border text-muted'}`}>
              v{doc.draft} · Draft
            </button>
          )}
          {!mine && <span className="text-xs text-muted">library: changed in scenarios/robot_models/ through the repository</span>}
        </div>
        {canType && (
          <button className={`${chipCls} border-primary text-primary hover:bg-primary/5`} disabled={errors > 0}
            onClick={() => setPublishing(p => !p)} title={errors ? 'Fix the problems first' : undefined}>Publish</button>
        )}
        <button className={`${chipCls} border-border text-muted hover:text-primary`}
          onClick={() => download(api.scenarioDownloadUrl(name, viewing === 'draft' ? null : viewing, 'robot_model'), `${name}.yaml`)}>
          Download
        </button>
        <span className="text-xs text-muted">{saveState}</span>
      </div>
      {shown && (
        <p className="text-xs text-muted">
          Published {shown.published_at ? new Date(shown.published_at).toLocaleString() : ''}
          {shown.published_by_name ? ` by ${shown.published_by_name}` : ''}{shown.reason ? `: ${shown.reason}` : ''}
        </p>
      )}
      {publishing && (
        <form aria-label="Publish this robot model" onSubmit={publish} className="flex flex-wrap items-end gap-2 text-sm">
          <label className="flex flex-col text-muted">Reason
            <input aria-label="Reason for publishing" className={`${inputCls} w-72`} value={reason}
              onChange={e => setReason(e.target.value)} />
          </label>
          <button type="submit" className={buttonCls}>Publish v{doc.draft}</button>
          <span className="text-xs text-muted">Robots of this model, and scenarios naming it, use it from then on.</span>
        </form>
      )}
      <div className="h-80 border border-border rounded">
        <Suspense fallback={<p className="text-sm text-muted p-2">Loading the editor…</p>}>
          <YamlEditor value={text} onChange={canType ? type : undefined} readOnly={!canType} problems={problems}
            path={`robot_model/${name}.yaml`} />
        </Suspense>
      </div>
      {problems.length > 0 && (
        <ul aria-label="Checks" className="text-xs space-y-0.5">
          {problems.map((p, i) => (
            <li key={i} className={p.level === 'error' ? 'text-danger' : 'text-warning'}>
              {p.line ? `Line ${p.line}: ` : ''}{p.message}
            </li>
          ))}
        </ul>
      )}
      <ErrorText error={error} />
    </section>
  )
}

export default function RobotModelsPage({ editable }) {
  const [params, setParams] = useSearchParams()
  const [docs, setDocs] = useState([])
  const [rows, setRows] = useState([])
  const [values, setValues] = useState(EMPTY)
  const [error, setError] = useState('')
  const [reloadKey, setReloadKey] = useState(0)
  const selected = params.get('key')
  const select = (key) => setParams(key && key !== selected ? { key } : {}, { replace: true })

  const load = useCallback(async () => {
    // The documents first: reading them brings the library's files in, and with them their models.
    const listed = await api.listDocuments('robot_model')
    if (!listed.ok) return setError(listed.error)
    setDocs(listed.data.scenarios)
    const res = await api.getRobotModels()
    if (res.ok) setRows(res.data)
    else setError(res.error)
  }, [])
  useEffect(() => { load() }, [load])

  // One line for each model: its published version's numbers, or, for one never published, its draft.
  const models = useMemo(() => {
    const byKey = Object.fromEntries(rows.map(r => [r.key, r]))
    return docs.map(d => ({ doc: d, row: byKey[d.name] })).sort((a, b) => a.doc.name.localeCompare(b.doc.name))
  }, [docs, rows])

  const submit = async (e) => {
    e.preventDefault()
    const key = values.key.trim()
    const res = await api.createScenario({ name: key, yaml: newModelText(values) }, 'robot_model')
    if (!res.ok) return setError(res.error)
    setError('')
    setValues(EMPTY)
    await load()
    setParams({ key }, { replace: true })
  }
  const toggle = (cap) => setValues(v => ({
    ...v, capabilities: v.capabilities.includes(cap) ? v.capabilities.filter(c => c !== cap) : [...v.capabilities, cap],
  }))
  const number = (k, l) => (
    <label className="flex flex-col text-xs">{l}
      <input aria-label={l} form="new-model" className={`${inputCls} w-full`} type="number" step="any" min="0" required
        value={values[k]} onChange={e => setValues({ ...values, [k]: e.target.value })} />
    </label>
  )
  const levelsDone = async () => {
    await load()
    setReloadKey(n => n + 1)
  }
  // The new model's boxes sit in the table's last row, each under the column it fills. The Battery column takes the
  // battery and its power draws, the Charge levels column the four levels.
  const cell = 'pt-3 pr-2 align-top'
  const columns = FIELDS.length + 6
  return (
    <section className="bg-surface border border-border rounded-lg p-4 space-y-3">
      <div className="flex items-center gap-3">
        <h2 className="text-sm font-semibold text-primary uppercase tracking-wide">Robot models</h2>
        <button className="text-accent hover:underline text-sm" onClick={() => download(api.ROBOT_MODELS_DOWNLOAD, 'robot_models.yaml')}>
          Download all
        </button>
      </div>
      <p className="text-xs text-muted">
        Each model is the specification real robots of it run on, and scenarios name it by its key. Open one to see its
        versions and YAML; publishing a draft changes the model for every robot of it.
      </p>
      {editable && <form id="new-model" aria-label="New robot model" onSubmit={submit} />}
      <table className="w-full text-sm text-primary">
        <thead className="text-left text-muted">
          <tr><th className="pr-2">Key</th>{FIELDS.map(([k, l]) => <th key={k} className="pr-2">{l}</th>)}<th className="pr-2">Locks</th>
            <th className="pr-2">Can do</th><th className="pr-2">Battery</th><th className="pr-2">Charge levels</th><th /></tr>
        </thead>
        <tbody>
          {models.map(({ doc, row }) => (
            <tr key={doc.name} onClick={() => select(doc.name)} aria-selected={selected === doc.name}
              className={`cursor-pointer ${selected === doc.name ? 'bg-background' : 'hover:bg-background'}`}>
              <td className="py-1 pr-2 font-mono text-xs">{doc.name}</td>
              {row ? (
                <>
                  {FIELDS.map(([k]) => <td key={k} className="py-1 pr-2">{row[k]}</td>)}
                  <td className="pr-2">{row.compartments_lock ? 'yes' : 'no'}</td>
                  <td className="pr-2">{row.capabilities.join(', ')}</td>
                  <td className="pr-2">{row.battery_capacity_wh} Wh</td>
                  <td className="pr-2" title="Idle below, must charge below, critical below; reserve at the charger">
                    {row.charge_opportunistic_pct} / {row.charge_must_pct} / {row.charge_critical_pct}% (reserve {row.charge_reserve_pct}%)
                  </td>
                  <td>{editable && doc.source === 'site' && <LevelsEditor model={row} onDone={levelsDone} />}</td>
                </>
              ) : (
                <td colSpan={columns - 1} className="py-1 text-muted">
                  {doc.description || 'A draft'}: not published yet, so no robot or scenario uses it
                </td>
              )}
            </tr>
          ))}
          {!models.length && <tr><td colSpan={columns} className="py-1 text-muted">No robot models yet.</td></tr>}
        </tbody>
        {editable && (
          <tfoot className="border-t border-border text-muted">
            <tr>
              <td className={cell}>
                <input aria-label="Key" title="What scenarios name it by: lower-case letters, digits and _" placeholder="Key"
                  form="new-model" className={`${inputCls} w-full`} required pattern="[a-z0-9_]+" value={values.key}
                  onChange={e => setValues({ ...values, key: e.target.value })} />
              </td>
              {FIELDS.map(([k, l, type]) => (
                <td key={k} className={cell}>
                  <input aria-label={l} title={l} placeholder={l} form="new-model" className={`${inputCls} w-full`} type={type}
                    step="any" required value={values[k]} onChange={e => setValues({ ...values, [k]: e.target.value })} />
                </td>
              ))}
              <td className={cell}>
                <label className="flex items-center gap-1 py-1.5">
                  <input type="checkbox" form="new-model" aria-label="Compartments lock" checked={values.compartments_lock}
                    onChange={() => setValues(v => ({ ...v, compartments_lock: !v.compartments_lock }))} />Lock
                </label>
              </td>
              <td className={cell}>
                {CAPABILITIES.map(([k, l]) => (
                  <label key={k} className="flex items-center gap-1 whitespace-nowrap">
                    <input type="checkbox" form="new-model" checked={values.capabilities.includes(k)} onChange={() => toggle(k)} />{l}
                  </label>
                ))}
              </td>
              <td className={`${cell} space-y-1`}>{ENERGY.map(([k, l]) => <div key={k}>{number(k, l)}</div>)}</td>
              <td className={`${cell} space-y-1`}>{LEVELS.map(([k, l]) => <div key={k}>{number(k, l)}</div>)}</td>
              <td className={cell}><button type="submit" form="new-model" className={buttonCls}>Start a draft</button></td>
            </tr>
          </tfoot>
        )}
      </table>
      <ErrorText error={error} />
      {selected && docs.some(d => d.name === selected) && (
        <ModelEditor key={selected} name={selected} editable={editable} onPublished={load} reloadKey={reloadKey} />
      )}
    </section>
  )
}
