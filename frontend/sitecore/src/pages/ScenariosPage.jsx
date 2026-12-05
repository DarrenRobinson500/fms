import { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { ErrorText, buttonCls, inputCls, linkButtonCls } from '../../../shared/AppShell'
import { OPERATOR_BASE, apiFetch, withHandoff } from '../../../shared/auth'
import useTitle from '../../../shared/useTitle'
import * as api from '../api'
import { openTab } from '../leave'
import RunInTheWay from '../components/RunInTheWay'
import LiveRunStop from '../components/LiveRunStop'
import { Splitter, useWidth } from '../components/Splitter'
import { Preview } from './MapsPage'

// Scenarios, and the floors and robot models they are made of (the simulator's library and those made on this
// site). A scenario names its floor and robot models; each is defined once, in its own text. One made on the
// site has numbered versions: a draft, saved as it is typed and checked as it is typed (problems underlined on
// their lines), which can be run, and published versions that never change. Typing into a published version
// starts the next draft. A draft scenario uses the drafts of its floor and robot models; a published one keeps
// those it was published with. A run keeps the whole world it ran. The library (scenarios/ and its floors/ and robot_models/) is read-only here: copy one to change it,
// and download one to add it to the library through the repository. Beside the editor, what the text
// describes: a floor drawn, a scenario's workload, a model's figures. Run starts a run of what is open (the
// draft, the version shown, or the library's file) and opens the operator map in a new tab, on the floor the run
// is on. A scenario's first run makes its floor as it starts, so the tab waits for it (saying so). Changing needs
// site.simulations.

// Monaco is loaded only when an editor is shown: other pages do not download it.
const YamlEditor = lazy(() => import('../components/YamlEditor'))
const LIST_WIDTH = 224   // px, as w-56 was
const SIDE_WIDTH = 416   // px, as w-[26rem] was

const KINDS = [
  { kind: 'scenario', tab: 'Scenarios', one: 'scenario', folder: 'scenarios/', placeholder: 'ward_b_day' },
  { kind: 'floor', tab: 'Floors', one: 'floor', folder: 'scenarios/floors/', placeholder: 'ward_b' },
  { kind: 'robot_model', tab: 'Robot models', one: 'robot model', folder: 'scenarios/robot_models/', placeholder: 'big_tug' },
]
const ABOUT = {
  scenario: 'A scenario says where the robots start and what they are asked to do, on a floor and with robot models '
    + 'it names. Run one from the Simulator page.',
  floor: 'A floor is the map, route graph and stations a scenario runs on. Scenarios name it by its key.',
  robot_model: 'A robot model says how a robot moves and uses energy. Scenarios name it by its key; its name is the '
    + 'one the FMS shows, and no two models share one.',
}

const SAVE_AFTER_MS = 1000
// The buttons beside a scenario's name, all one height: the version open is filled, Publish is outlined.
const chipCls = 'px-2 py-0.5 rounded border text-xs disabled:opacity-50'
const versionCls = (open) => `${chipCls} ${open ? 'border-primary bg-primary text-white' : 'border-border text-muted'}`
const publishCls = `${chipCls} border-primary text-primary hover:bg-primary/5`
const runCls = `${chipCls} border-primary bg-primary text-white font-medium hover:opacity-90`

const FLOOR_CHECK_MS = 1000      // while a run sets up its floor, look this often
const FLOOR_WAIT_MS = 60000      // and give up after this, opening the map as it was
const sleep = (ms) => new Promise(resolve => setTimeout(resolve, ms))

// The floor a run is on, once its setup has made it: { floor } or { ended: status, failure } or {} after
// FLOOR_WAIT_MS.
async function floorOf(runId) {
  const until = Date.now() + FLOOR_WAIT_MS
  while (Date.now() < until) {
    await sleep(FLOOR_CHECK_MS)
    const res = await api.getRun(runId)
    if (!res.ok) continue
    if (res.data.location?.floor_id) return { floor: res.data.location.floor_id }
    if (!['requested', 'running'].includes(res.data.status)) return { ended: res.data.status, failure: res.data.result?.failure }
  }
  return {}
}
const CHECK_AFTER_MS = 600
const LEVEL_CLS = { error: 'text-danger', warning: 'text-warning' }

const when = (iso) => (iso ? new Date(iso).toLocaleString() : '')
const minutes = (s) => (s >= 3600 ? `${(s / 3600).toFixed(1)} h` : `${Math.round(s / 60)} min`)

function Panel({ title, children, className = '' }) {
  return (
    <section className={`bg-surface border border-border rounded-lg p-3 space-y-2 ${className}`}>
      <h2 className="text-xs font-semibold text-primary uppercase tracking-wide">{title}</h2>
      {children}
    </section>
  )
}

// Where a scenario's text names its floor and robot models (the floor: line and each robot's model:, and the
// robot_models: list older versions have), as links to edit them: [{ line, start, end, kind, key, title }], columns from 1.
export function partLinks(text) {
  const out = []
  const add = (line, index, key, kind) => out.push({
    line, start: index + 1, end: index + 1 + key.length, kind, key,
    title: `Edit the ${kind === 'floor' ? 'floor' : 'robot model'} ${key}`,
  })
  let inModels = false
  const lines = (text || '').split('\n')   // a scenario just made has no text yet
  lines.forEach((raw, i) => {
    const line = i + 1
    const top = /^\S/.test(raw)
    if (top) inModels = false
    let m = raw.match(/^floor:\s*([a-z0-9_]+)/)
    if (m) add(line, raw.indexOf(m[1], 6), m[1], 'floor')
    m = raw.match(/^robot_models:\s*(\[.*)?$/)
    if (m) {
      inModels = !m[1]
      const list = m[1] || ''
      for (const k of list.matchAll(/[a-z0-9_]+/g)) add(line, raw.indexOf(list) + k.index, k[0], 'robot_model')
    } else if (inModels) {
      const item = raw.match(/^\s+-\s*([a-z0-9_]+)\s*(#.*)?$/)
      if (item) add(line, raw.indexOf(item[1], raw.indexOf('-')), item[1], 'robot_model')
    }
    for (const k of raw.matchAll(/\bmodel:\s*([a-z0-9_]+)/g)) {
      if (!top) add(line, k.index + k[0].length - k[1].length, k[1], 'robot_model')
    }
  })
  return out
}

function useLatest(fn, delay) {
  const timer = useRef(null)
  useEffect(() => () => clearTimeout(timer.current), [])
  return useCallback((...args) => {
    clearTimeout(timer.current)
    timer.current = setTimeout(() => fn(...args), delay)
  }, [fn, delay])
}

// The floor a scenario describes: its map outline and walls, route graph, stations, passing places (rings)
// and where each robot starts (squares).
function FloorPreview({ preview }) {
  const { map, graph, passing, robots = [] } = preview
  const version = { id: 'scenario', origin_x_m: 0, origin_y_m: 0, resolution_m: 1, width_cells: map.width_m,
    height_cells: map.height_m }
  const overlay = (r, byKey) => (
    <g>
      {map.border && <rect x={0} y={-map.height_m} width={map.width_m} height={map.height_m} fill="none" stroke="#475569"
        strokeWidth={r} />}
      {map.walls.map(([x1, y1, x2, y2], i) => (
        <line key={`w${i}`} x1={x1} y1={-y1} x2={x2} y2={-y2} stroke="#475569" strokeWidth={r * 1.5} />
      ))}
      {passing.filter(k => byKey[k]).map(k => (
        <circle key={`p${k}`} cx={byKey[k].x_m} cy={-byKey[k].y_m} r={r * 3} fill="none" stroke="#7c3aed" strokeWidth={r / 2}>
          <title>{`${k}: passing place`}</title>
        </circle>
      ))}
      {robots.filter(rb => byKey[rb.node]).map(rb => (
        <rect key={`r${rb.serial}`} x={byKey[rb.node].x_m - r * 2} y={-byKey[rb.node].y_m - r * 2} width={r * 4} height={r * 4}
          fill="#f59e0b" stroke="#ffffff" strokeWidth={r / 3}>
          <title>{`${rb.serial} (${rb.model}) starts at ${rb.node}`}</title>
        </rect>
      ))}
    </g>
  )
  return <Preview version={version} graph={graph} grid={false} title={`Floor ${preview.floor}`} overlay={overlay} />
}

function Workload({ preview }) {
  const { workload, robots, models } = preview
  return (
    <div className="space-y-1 text-sm text-primary">
      <p>
        {robots.length} robot(s) ({models.join(', ')}); {workload.missions} mission(s)
        {workload.span_s ? ` over ${minutes(workload.span_s)}, about ${workload.per_hour} an hour` : ''}; runs
        for {minutes(preview.duration_s)} by default.
      </p>
      {workload.routes.length > 0 && (
        <table className="w-full text-xs">
          <thead className="text-left text-muted"><tr><th>From</th><th>To</th><th className="text-right">Missions</th></tr></thead>
          <tbody>
            {workload.routes.slice(0, 12).map(r => (
              <tr key={`${r.source}>${r.destination}`}><td>{r.source || '–'}</td><td>{r.destination}</td>
                <td className="text-right">{r.count}</td></tr>
            ))}
          </tbody>
        </table>
      )}
      {workload.routes.length > 12 && <p className="text-xs text-muted">and {workload.routes.length - 12} more route(s)</p>}
    </div>
  )
}

// A robot model's figures, as the simulator and the FMS use them.
function ModelSummary({ model }) {
  const b = model.battery
  const rows = [
    ['Footprint', `${model.footprint_length_m} x ${model.footprint_width_m} m`],
    ['Top speed', `${model.max_speed_mps} m/s, accelerating at ${model.accel_mps2} m/s²`],
    ['Narrowest path', `${model.min_run_width_m} m`],
    ['Payload', `${model.payload_kg} kg`],
    ['Can do', model.capabilities.join(', ')],
    ['Battery', `${b.capacity_wh} Wh: ${b.idle_w} W idle, ${b.drive_w} W more at full speed, charges at ${b.charge_w} W`],
    ['Charging', `${model.charge.opportunistic_pct}% when idle, must at ${model.charge.must_pct}%, critical at ${model.charge.critical_pct}%`],
  ]
  return (
    <table className="w-full text-xs text-primary">
      <tbody>{rows.map(([k, v]) => <tr key={k}><th className="text-left text-muted font-normal pr-2 align-top">{k}</th><td>{v}</td></tr>)}</tbody>
    </table>
  )
}

function NewScenario({ scenarios, copyFrom, onMade, onCancel, kind }) {
  const [name, setName] = useState('')
  const [from, setFrom] = useState(copyFrom?.name || '')
  const [error, setError] = useState('')
  const make = async (e) => {
    e.preventDefault()
    const payload = { name: name.trim() }
    if (from) payload.copy_from = from
    if (from && copyFrom?.name === from && copyFrom.version) payload.version = copyFrom.version
    const res = await api.createScenario(payload, kind)
    if (!res.ok) return setError(res.error)
    onMade(res.data)
  }
  return (
    <form onSubmit={make} className="space-y-2 text-sm">
      <ErrorText error={error} />
      <input aria-label="New name" className={`${inputCls} w-full`} required
        placeholder={`key, e.g. ${KINDS.find(k => k.kind === kind).placeholder}`}
        value={name} onChange={e => setName(e.target.value)} />
      <select aria-label="Start from" className={`${inputCls} w-full`} value={from} onChange={e => setFrom(e.target.value)}>
        <option value="">A blank example</option>
        {scenarios.filter(s => s.runnable).map(s => (
          <option key={s.name} value={s.name}>Copy of {s.name}{copyFrom?.name === s.name && copyFrom.version ? ` v${copyFrom.version}` : ''}</option>
        ))}
      </select>
      <div className="flex gap-2">
        <button type="submit" className={buttonCls}>Make it</button>
        <button type="button" className={linkButtonCls} onClick={onCancel}>Cancel</button>
      </div>
    </form>
  )
}

// What was open last time, so the page comes back to it: { kind, scenario, floor, robot_model } (a name for each kind).
const LAST_KEY = 'fms.scenarios.last'
const isKind = k => KINDS.some(x => x.kind === k)
function readLast() {
  try { return JSON.parse(localStorage.getItem(LAST_KEY)) || {} } catch { return {} }
}
function remember(changes) {
  localStorage.setItem(LAST_KEY, JSON.stringify({ ...readLast(), ...changes }))
}

export default function ScenariosPage({ editable }) {
  useTitle('Scenario')
  // ?kind=floor&name=x opens one (from the Maps page's Simulate this floor, say); otherwise what was open last time.
  const [params] = useSearchParams()
  const [kind, setKind] = useState(() => {
    if (isKind(params.get('kind'))) return params.get('kind')
    const last = readLast().kind
    return isKind(last) ? last : 'scenario'
  })
  const [scenarios, setScenarios] = useState([])
  const [problemsByFile, setProblemsByFile] = useState({})
  const [chosen, setChosen] = useState(null)          // the scenario's detail
  const [viewing, setViewing] = useState('draft')     // 'draft' or a version number
  const [text, setText] = useState('')
  const [checked, setChecked] = useState(null)        // { errors, warnings, preview }
  const [saveState, setSaveState] = useState('')
  const [started, setStarted] = useState(0)           // counts runs started here: the live run is checked again at once
  const [making, setMaking] = useState(null)          // { name?, version? } when the new form is open
  const [publishing, setPublishing] = useState(false)
  const [reason, setReason] = useState('')
  const [goTo, setGoTo] = useState(null)
  const [error, setError] = useState('')
  const checkSeq = useRef(0)
  const draftSha = useRef(null)                       // the draft's sha256 as last loaded or saved: a save over someone else's is refused
  const [starting, setStarting] = useState(false)     // Run pressed: until the run has started (or not)
  const [inTheWay, setInTheWay] = useState(null)   // { id, scenario_name, stopping }: a live run going already
  const [schemas, setSchemas] = useState({})
  // The list and the checks-and-preview column are as wide as the user drags them; the editor takes the rest.
  const [listWidth, setListWidth] = useWidth('fms.scenarios.listWidth', LIST_WIDTH, 160, 480)
  const [sideWidth, setSideWidth] = useWidth('fms.scenarios.sideWidth', SIDE_WIDTH, 240, 900)
  useEffect(() => { api.getSchemas().then(res => { if (res.ok && res.data) setSchemas(res.data) }) }, [])

  const loadList = useCallback(async () => {
    const res = await api.listDocuments(kind)
    if (!res.ok) return setError(res.error)
    setScenarios(res.data.scenarios)
    setProblemsByFile(res.data.problems)
  }, [kind])
  useEffect(() => { loadList() }, [loadList])
  // The one to open once the kind's open() is ready. quiet: it was only remembered, so if it has gone since, say nothing.
  const asked = useRef(params.get('name') || readLast()[kind] || null)
  const quiet = useRef(!params.get('name'))

  const runCheck = useCallback(async (yaml, name) => {
    const seq = ++checkSeq.current
    const res = await api.checkScenario(yaml, name, kind)
    if (seq !== checkSeq.current || !res.ok) return
    setChecked(res.data)
  }, [kind])
  const checkSoon = useLatest(runCheck, CHECK_AFTER_MS)

  const open = useCallback(async (name, version = 'draft', { remembered = false } = {}) => {
    const res = await api.getScenario(name, kind)
    if (!res.ok) {
      if (remembered) return remember({ [kind]: null })
      return setError(res.error)
    }
    remember({ kind, [kind]: name })
    setError('')
    setChosen(res.data)
    draftSha.current = res.data.draft_sha256 || null
    setPublishing(false)
    setSaveState('')
    let yaml = res.data.source === 'site' ? res.data.draft_yaml : res.data.yaml
    if (version !== 'draft') {
      const v = await api.getScenarioVersion(name, version, kind)
      if (v.ok) yaml = v.data.yaml
    }
    setViewing(version)
    setText(yaml)
    runCheck(yaml, name)
  }, [runCheck, kind])

  const mine = chosen?.source === 'site'
  useEffect(() => {
    if (!asked.current) return
    const name = asked.current
    asked.current = null
    open(name, 'draft', { remembered: quiet.current })
    quiet.current = false
  }, [open])
  const canType = editable && mine && viewing === 'draft'
  const save = useLatest(useCallback(async (name, yaml) => {
    const res = await api.saveScenarioDraft(name, yaml, kind, draftSha.current)
    if (!res.ok) return setSaveState(`Not saved: ${res.error}`)
    draftSha.current = res.data.draft_sha256
    setChosen(c => (c && c.name === name ? { ...c, draft: res.data.draft } : c))
    setSaveState(`Saved ${new Date().toLocaleTimeString()}`)
  }, [kind]), SAVE_AFTER_MS)
  const type = (yaml) => {
    setText(yaml)
    setSaveState('Unsaved changes')
    save(chosen.name, yaml)
    checkSoon(yaml, chosen.name)
  }

  const publish = async () => {
    const res = await api.publishScenario(chosen.name, text, reason, kind)
    if (!res.ok) {
      setError(res.error)
      if (res.body?.errors) setChecked(c => ({ ...(c || {}), errors: res.body.errors }))
      return
    }
    setError('')
    setReason('')
    setPublishing(false)
    setChosen(res.data.scenario)
    draftSha.current = null
    setSaveState(`Published v${res.data.version.number}`)
    loadList()
  }

  // Runs what is open: the draft (saved first if typed in), the version shown, or the library's file.
  // Always live: the robots talk to this FMS, on the operator map (a headless run is for the Simulator page).
  const run = async () => {
    setStarting(true)
    try {
      await startLive()
    } finally {
      setStarting(false)
    }
  }
  const startLive = async () => {
    const tab = openTab()   // now, while the click counts: see leave.js
    const refuse = (message) => { tab.close(); setError(message) }
    const payload = { scenario: chosen.name, mode: 'live' }
    if (mine && viewing !== 'draft') payload.version = String(viewing)
    if (canType && saveState === 'Unsaved changes') {
      const saved = await api.saveScenarioDraft(chosen.name, text, kind, draftSha.current)
      if (!saved.ok) return refuse(`Not run: the draft could not be saved (${saved.error})`)
      draftSha.current = saved.data.draft_sha256
      payload.version = 'draft'
    } else if (mine && viewing === 'draft' && chosen.draft) {
      payload.version = 'draft'
    }
    setInTheWay(null)
    const res = await api.startRun(payload)
    if (!res.ok && res.body?.running) {
      tab.close()
      return setInTheWay(res.body.running)
    }
    if (!res.ok) return refuse(res.error)
    const id = res.data.id
    const mapAt = (floor) => withHandoff(`${OPERATOR_BASE}map${floor ? `?floor=${floor}` : ''}`)
    setError('')
    setStarted(n => n + 1)
    let floor = res.data.location?.floor_id
    if (!floor) {
      tab.say(`Run ${id} (${chosen.name}) is setting up its floor: the operator map opens here once it is ready.`)
      setSaveState(`Run ${id} started: setting up its floor…`)
      const found = await floorOf(id)
      setSaveState('')
      if (found.ended) {
        tab.close()
        return setError(`Run ${id} ${found.ended} before its floor was ready${found.failure ? `: ${found.failure}` : '.'}`)
      }
      floor = found.floor
    }
    tab.go(mapAt(floor))
  }

  const download = async () => {
    const res = await apiFetch(api.scenarioDownloadUrl(chosen.name, viewing === 'draft' ? null : viewing, kind))
    if (!res?.ok || typeof URL.createObjectURL !== 'function') return
    const url = URL.createObjectURL(await res.blob())
    const a = document.createElement('a')
    a.href = url
    a.download = `${chosen.name}.yaml`
    a.click()
    URL.revokeObjectURL(url)
  }

  const problems = useMemo(() => [
    ...(checked?.errors || []).map(p => ({ ...p, level: 'error' })),
    ...(checked?.warnings || []).map(p => ({ ...p, level: 'warning' })),
  ], [checked])
  const errors = checked?.errors?.length || 0
  const links = useMemo(() => (kind === 'scenario' ? partLinks(text) : []), [kind, text])
  const parts = useMemo(() => {
    const seen = new Map()
    for (const l of links) seen.set(`${l.kind}/${l.key}`, l)
    return [...seen.values()]
  }, [links])
  // Follow a link to a floor or robot model: its tab, opened; with a way back.
  const follow = (toKind, key) => {
    const back = chosen ? { kind, name: chosen.name } : null
    if (toKind === kind) open(key)
    else {
      asked.current = key
      quiet.current = false
      switchKind(toKind)
    }
    setCameFrom(back)
  }
  const goBack = () => {
    const back = cameFrom
    asked.current = back.name
    quiet.current = false
    switchKind(back.kind)
  }
  const site = scenarios.filter(s => s.source === 'site')
  const library = scenarios.filter(s => s.source !== 'site')
  const published = (chosen?.versions || []).filter(v => v.status !== 'draft')
  const nextVersion = chosen?.draft || (published[0]?.number || 0) + 1
  const about = KINDS.find(k => k.kind === kind)
  const [cameFrom, setCameFrom] = useState(null)   // { kind, name } followed a link from
  const switchKind = (next) => {
    if (next === kind) return
    // A tab chosen (not a link followed): back to what was open in it last.
    if (!asked.current) {
      asked.current = readLast()[next] || null
      quiet.current = true
    }
    remember({ kind: next })
    setCameFrom(null)
    setKind(next)
    setChosen(null)
    setChecked(null)
    setMaking(null)
    setPublishing(false)
    setError('')
  }

  const listItem = (s) => (
    <li key={s.name}>
      <button className={`text-left w-full px-2 py-1 rounded ${chosen?.name === s.name ? 'bg-background text-primary font-medium' : 'text-primary hover:bg-background'}`}
        onClick={() => open(s.name)}>
        {s.name}
        <span className="block text-xs text-muted">
          {kind !== 'scenario' && s.description ? `${s.description}; ` : ''}
          {s.source === 'site'
            ? [s.version ? `v${s.version}` : 'not published yet', s.draft ? `draft v${s.draft}` : ''].filter(Boolean).join(', ')
            : 'library'}
        </span>
      </button>
    </li>
  )

  return (
    <div className="flex gap-1.5 h-[calc(100vh-9rem)]">
      <aside style={{ width: listWidth }} className="shrink-0 flex flex-col gap-3 overflow-y-auto">
        <div role="tablist" aria-label="What to edit" className="flex flex-col gap-1">
          {KINDS.map(k => (
            <button key={k.kind} role="tab" aria-selected={kind === k.kind} onClick={() => switchKind(k.kind)}
              className={`text-left px-2 py-1 rounded text-sm ${kind === k.kind ? 'bg-primary text-white' : 'text-primary hover:bg-background'}`}>
              {k.tab}
            </button>
          ))}
        </div>
        {editable && (making ? (
          <Panel title={`New ${about.one}`}>
            <NewScenario key={kind} kind={kind} scenarios={scenarios} copyFrom={making} onCancel={() => setMaking(null)}
              onMade={async (s) => { setMaking(null); await loadList(); open(s.name) }} />
          </Panel>
        ) : (
          <button className={buttonCls} onClick={() => setMaking({})}>New {about.one}</button>
        ))}
        <Panel title={about.tab}>
          {site.length ? <ul className="text-sm">{site.map(listItem)}</ul> : <p className="text-xs text-muted">None yet.</p>}
        </Panel>
        <Panel title="Library">
          <ul className="text-sm">{library.map(listItem)}</ul>
          {Object.entries(problemsByFile).filter(([file]) => file.startsWith(about.folder) && !file.slice(about.folder.length).includes('/'))
            .map(([file, p]) => <p key={file} className="text-xs text-warning">{file} cannot be used: {p}</p>)}
        </Panel>
      </aside>
      <Splitter width={listWidth} setWidth={setListWidth} side="left" initial={LIST_WIDTH} label="Resize the list" />

      <main className="flex-1 min-w-0 flex flex-col gap-2">
        <ErrorText error={error} />
        {!chosen ? (
          <p className="text-sm text-muted">Choose a {about.one}, or make a new one. {ABOUT[kind]}</p>
        ) : (
          <>
            <div className="flex flex-wrap items-center gap-2 text-sm">
              {cameFrom && (
                <button className={linkButtonCls} onClick={goBack}>← Back to {cameFrom.name}</button>
              )}
              <h2 className="font-semibold text-primary mr-2">{chosen.name}</h2>
              {mine ? (
                <>
                  <button className={versionCls(viewing === 'draft')}
                    title="Can be edited and run. Typing into a published version starts this draft."
                    onClick={() => open(chosen.name)}>{chosen.draft ? `Draft v${chosen.draft}` : `Draft (v${nextVersion} when typed in)`}</button>
                  {published.map(v => (
                    <button key={v.number} title={`Published ${when(v.published_at)} by ${v.published_by_name || 'the system'}${v.reason ? `: ${v.reason}` : ''}`}
                      className={versionCls(viewing === v.number)}
                      onClick={() => open(chosen.name, v.number)}>v{v.number}</button>
                  ))}
                </>
              ) : <span className="text-xs text-muted">Library {about.one} ({about.folder}{chosen.name}.yaml): read-only here</span>}
              {canType && !publishing && (
                <button className={publishCls} disabled={errors > 0} title={errors ? 'Put the problems right first' : `Publish this as v${nextVersion}`}
                  onClick={() => setPublishing(true)}>Publish</button>
              )}
              <span className="text-xs text-muted ml-auto">{canType ? saveState : viewing !== 'draft' ? `v${viewing}: never changes` : ''}</span>
              {editable && <LiveRunStop nudge={started} />}
              {!mine && (
                <>
                  {editable && <button className={linkButtonCls} onClick={() => setMaking({ name: chosen.name, version: null })}>Copy…</button>}
                  <button className={linkButtonCls} onClick={download}>Download</button>
                </>
              )}
              {editable && kind === 'scenario' && (
                <button className={runCls} disabled={errors > 0 || starting}
                  title={errors ? 'Put the problems right first' : 'Run this live on the simulator and open the operator map on its floor'}
                  onClick={run}>{starting ? 'Starting…' : 'Run'}</button>
              )}
            </div>
            {mine && viewing === 'draft' && (
              <p className="text-xs text-muted">
                {chosen.draft
                  ? `Draft v${chosen.draft}: it can be changed and run as it is.`
                  : 'No draft: this is what is published. Typing starts the next draft.'}
                {kind === 'scenario'
                  ? ' A draft scenario uses the drafts of its floor and robot models; a published one keeps those it was published with.'
                  : ' Drafts of scenarios that use this use its draft; published scenarios keep the version they were published with.'}
              </p>
            )}
            {inTheWay && (
              <RunInTheWay key={inTheWay.id} running={inTheWay} onDismiss={() => setInTheWay(null)}
                onEnded={(r) => { setInTheWay(null); setSaveState(`Run ${r.id} has ended: press Run again`) }} />
            )}
            {publishing && (
              <div className="flex gap-2 items-center text-sm">
                <input aria-label="Why" className={`${inputCls} flex-1`} placeholder="What changed (optional)" value={reason}
                  onChange={e => setReason(e.target.value)} />
                <button className={buttonCls} onClick={publish}>Publish v{nextVersion}</button>
                <button className={linkButtonCls} onClick={() => setPublishing(false)}>Cancel</button>
              </div>
            )}
            <div className="flex-1 min-h-0 border border-border rounded overflow-hidden" data-testid="scenario-editor">
              <Suspense fallback={<p className="p-3 text-sm text-muted">Loading the editor…</p>}>
                <YamlEditor path={`${kind}/${chosen.name}.${viewing}.yaml`} value={text} onChange={type} readOnly={!canType}
                  problems={problems} goTo={goTo} schema={schemas[kind]} links={links} onLink={follow} />
              </Suspense>
            </div>
          </>
        )}
      </main>

      {chosen && (
        <Splitter width={sideWidth} setWidth={setSideWidth} side="right" initial={SIDE_WIDTH} label="Resize the checks and preview" />
      )}
      {chosen && (
        <aside style={{ width: sideWidth }} className="shrink-0 flex flex-col gap-3 overflow-y-auto">
          <Panel title={errors ? `Problems (${errors})` : 'Checks'}>
            {!checked ? <p className="text-sm text-muted">Checking…</p> : problems.length === 0 ? (
              <p className="text-sm text-success">No problems.</p>
            ) : (
              <ul className="space-y-1 text-sm">
                {problems.map((p, i) => (
                  <li key={i} className={LEVEL_CLS[p.level]}>
                    {p.line ? (
                      <button className="text-left hover:underline" onClick={() => setGoTo({ line: p.line, at: Date.now() })}>
                        Line {p.line}: {p.message}
                      </button>
                    ) : p.message}
                  </li>
                ))}
              </ul>
            )}
          </Panel>
          {parts.length > 0 && (
            <Panel title="Made of">
              <ul className="text-sm space-y-1">
                {parts.map(p => (
                  <li key={`${p.kind}/${p.key}`}>
                    <span className="text-muted">{p.kind === 'floor' ? 'Floor' : 'Robot model'} </span>
                    <button className={linkButtonCls} onClick={() => follow(p.kind, p.key)}>{p.key}</button>
                  </li>
                ))}
              </ul>
              <p className="text-xs text-muted">Or click a name in the text.</p>
            </Panel>
          )}
          {checked?.preview && kind === 'scenario' && (
            <>
              <Panel title={`Floor: ${checked.preview.site}, ${checked.preview.floor}`}>
                <FloorPreview preview={checked.preview} />
                <p className="text-xs text-muted">Green: stations. Squares: where robots start. Rings: passing places.</p>
              </Panel>
              <Panel title="Robots and work">
                <Workload preview={checked.preview} />
              </Panel>
            </>
          )}
          {checked?.preview && kind === 'floor' && (
            <Panel title={`Floor: ${checked.preview.floor}, level ${checked.preview.level}`}>
              <FloorPreview preview={checked.preview} />
              <p className="text-xs text-muted">Green: stations. Rings: passing places.</p>
            </Panel>
          )}
          {checked?.preview && kind === 'robot_model' && (
            <Panel title={checked.preview.model.name}>
              <ModelSummary model={checked.preview.model} />
            </Panel>
          )}
        </aside>
      )}
    </div>
  )
}
