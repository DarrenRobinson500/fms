import { cleanup, act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { partLinks } from './pages/ScenariosPage'

// Monaco cannot run here: a text box stands in for it, as in blue.
vi.mock('./components/monacoSetup', () => ({ setSchema: () => {} }))
vi.mock('@monaco-editor/react', () => ({
  default: ({ value, onChange, options }) => (
    <textarea data-testid="yaml" value={value} readOnly={options?.readOnly} onChange={e => onChange?.(e.target.value)} />
  ),
}))

const ME = { id: 1, display_name: 'Sam', apps: ['site'], capabilities: ['site.simulations'] }
const DRAFT = 'name: ward_b\nsite: Sim ward_b\n'
const LIB = { name: 'crossing_paths', source: 'library', runnable: true, version: null, draft: null, yaml: 'name: crossing_paths\n' }
const MINE = { name: 'ward_b', source: 'site', runnable: true, version: 1, draft: 2, yaml: 'name: ward_b\n' }
const DETAIL = { ...MINE, draft_yaml: DRAFT, draft_sha256: 'sha-loaded', draft_updated_at: 't', versions: [
  { number: 2, status: 'draft', updated_at: 't' },
  { number: 1, status: 'published', published_at: 't', published_by_name: 'Sam', reason: '' }] }
const PUBLISHED_ONLY = { ...DETAIL, draft: null, draft_yaml: 'name: ward_b\n', draft_sha256: null, versions: DETAIL.versions.slice(1) }
const PREVIEW = {
  map: { width_m: 20, height_m: 12, border: true, walls: [[10, 3, 10, 7]] },
  graph: { nodes: [{ key: 'A', x_m: 2, y_m: 2, station: 'Store' }, { key: 'B', x_m: 18, y_m: 2, station: null }],
    edges: [{ from: 'A', to: 'B', width_m: 1.5, one_way: false }], zones: [] },
  passing: ['B'], robots: [{ serial: 'R01', model: 'tug', node: 'B' }], models: ['tug'],
  workload: { missions: 60, span_s: 3540, per_hour: 61, routes: [{ source: 'Store', destination: 'Ward', count: 31 }] },
  site: 'Sim ward_b', floor: 'Ground', floor_ref: 'Library small_loop / Ground', duration_s: 3600,
}
const SCHEMAS = { scenario: { properties: { floor: { enum: ['Hospital / Ward B', 'Library small_loop / Ground', 'small_loop'] } },
  $defs: { RobotSpec: { properties: { model: { enum: ['tug', 'uv'] }, node: { type: 'string' } } } } } }
const CLEAN = { errors: [], warnings: [], description: '', preview: PREVIEW }
const FLOOR = { name: 'small_loop', kind: 'floor', source: 'library', runnable: true, version: null, draft: null,
  description: 'Ground', yaml: 'name: Ground\n' }
const FLOOR_CHECK = { errors: [], warnings: [{ message: 'Used by smoke_two_robots: their next runs use what you publish.', line: null }],
  description: 'Ground', preview: { map: PREVIEW.map, graph: PREVIEW.graph, passing: [], floor: 'Ground', level: 0 } }
const MODEL = { name: 'tug', kind: 'robot_model', source: 'library', runnable: true, version: null, draft: null,
  description: 'Sim tug', yaml: 'name: Sim tug\n' }
const MODEL_CHECK = { errors: [], warnings: [], description: 'Sim tug', preview: { model: {
  name: 'Sim tug', footprint_length_m: 1, footprint_width_m: 0.6, max_speed_mps: 1.2, accel_mps2: 0.5, min_run_width_m: 0.9,
  payload_kg: 100, capabilities: ['transport'], battery: { capacity_wh: 1000, idle_w: 20, drive_w: 150, charge_w: 500 },
  charge: { opportunistic_pct: 60, must_pct: 25, critical_pct: 15 } } } }
const BROKEN = { errors: [{ message: 'Station Ward is at node Q, which is not in nodes.', line: 2 }], warnings: [], preview: PREVIEW }

function serve({ me = ME, check = () => CLEAN, save = () => [{ draft: 2, draft_sha256: 'sha-saved', draft_updated_at: 't2' }] } = {}) {
  let live = null
  return vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options = {}) => {
    const json = (body, status = 200) => ({ ok: status < 400, status, json: async () => body })
    if (url === '/api/auth/me/') return json(me)
    if (url === '/api/sim/runs/live/') return json({ run: live })
    if (url === '/api/sim/schemas/') return json(SCHEMAS)
    if (url === '/api/sim/runs/' && options.method === 'POST') {
      live = { id: 12, scenario_name: JSON.parse(options.body).scenario, status: 'running', stop_requested: false,
        location: { site: 'Sim ward_b', floor: 'Ground', floor_id: 4 } }
      return json({ id: 12, scenario_name: JSON.parse(options.body).scenario, location: { site: 'Sim ward_b', floor: 'Ground', floor_id: 4 } }, 201)
    }
    if (url === '/api/sim/scenarios/' && options.method === 'POST') return json({ ...DETAIL, name: JSON.parse(options.body).name }, 201)
    if (url === '/api/sim/scenarios/') return json({ scenarios: [LIB, MINE], problems: {} })
    if (url === '/api/sim/scenarios/check/') return json(check(JSON.parse(options.body)))
    if (url === '/api/sim/floors/') return json({ scenarios: [FLOOR], problems: { 'scenarios/floors/odd.yaml': 'it does not load' } })
    if (url === '/api/sim/floors/small_loop/') return json({ ...FLOOR, versions: [] })
    if (url === '/api/sim/floors/check/') return json(FLOOR_CHECK)
    if (url === '/api/sim/robot-models/') return json({ scenarios: [MODEL], problems: {} })
    if (url === '/api/sim/robot-models/tug/') return json({ ...MODEL, versions: [] })
    if (url === '/api/sim/robot-models/check/') return json(MODEL_CHECK)
    if (url === '/api/sim/scenarios/ward_b/draft/' && options.method === 'DELETE') return json(PUBLISHED_ONLY)
    if (url === '/api/sim/scenarios/ward_b/draft/') return json(...save(JSON.parse(options.body)))
    if (url === '/api/sim/scenarios/ward_b/publish/') {
      return json({ version: { number: 2 }, scenario: { ...DETAIL, draft: null, draft_sha256: null, version: 2,
        versions: [{ number: 2, status: 'published' }, ...DETAIL.versions.slice(1)] } })
    }
    if (url === '/api/sim/scenarios/ward_b/versions/1/') return json({ number: 1, yaml: 'name: ward_b\n# v1\n' })
    if (url === '/api/sim/scenarios/ward_b/') return json(DETAIL)
    if (url === '/api/sim/scenarios/crossing_paths/') return json({ ...LIB, versions: [] })
    if (url === '/api/sim/scenarios/gone/') return json({ detail: 'Not found.' }, 404)
    return json([])
  })
}

const calls = (fetchMock, url) => fetchMock.mock.calls.filter(([u]) => u === url)
const runAsked = (fetchMock) => JSON.parse(fetchMock.mock.calls.find(([u, o]) => u === '/api/sim/runs/' && o?.method === 'POST')[1].body)

describe('scenarios', () => {
  beforeEach(() => {
    localStorage.clear()
    localStorage.setItem('fleet_token', 'tok')
    localStorage.setItem('fleet_user', JSON.stringify(ME))
    window.history.replaceState({}, '', '/site/simulation/definition')
  })
  afterEach(() => {
    cleanup()
    vi.useRealTimers()
    vi.restoreAllMocks()
  })

  it('lists site scenarios and the library in one list, by name, and draws the one chosen', async () => {
    serve()
    render(<App />)
    await screen.findByRole('button', { name: /ward_b/ })
    const list = screen.getByRole('heading', { name: 'Scenarios' }).closest('section')
    expect(within(list).getAllByRole('button').map(b => b.textContent)).toEqual([
      'crossing_pathslibrary: read-only, copy it to change it', 'ward_bv1, draft v2'])
    expect(screen.queryByRole('heading', { name: 'Library' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: /ward_b/ }))
    expect(await screen.findByRole('img', { name: 'Floor Ground' })).toBeTruthy()
    expect(screen.getByText('v1, draft v2')).toBeTruthy()
    expect(document.title).toBe('Scenario')
    expect(screen.getByRole('button', { name: 'Draft v2' })).toBeTruthy()
    expect(screen.getByText(/Draft v2: it can be changed and run as it is/)).toBeTruthy()
    expect(screen.getByText('No problems.')).toBeTruthy()
    expect(screen.getByText(/1 robot\(s\) \(tug\); 60 mission\(s\) over 59 min, about 61 an hour/)).toBeTruthy()
    expect((await screen.findByTestId('yaml')).value).toBe(DRAFT)
  })

  it('saves and checks the draft as it is typed, and shows problems with their lines', async () => {
    const fetchMock = serve({ check: (body) => (body.yaml.includes('Q') ? BROKEN : CLEAN) })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: /ward_b/ }))
    await screen.findByText('No problems.')
    fireEvent.change(await screen.findByTestId('yaml'), { target: { value: DRAFT + 'bad: Q\n' } })
    expect(await screen.findByText(/Line 2: Station Ward is at node Q/, {}, { timeout: 3000 })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Publish' }).disabled).toBe(true)
    await waitFor(() => expect(calls(fetchMock, '/api/sim/scenarios/ward_b/draft/')).toHaveLength(1), { timeout: 3000 })
    expect(JSON.parse(calls(fetchMock, '/api/sim/scenarios/ward_b/draft/')[0][1].body))
      .toEqual({ yaml: DRAFT + 'bad: Q\n', base: 'sha-loaded' })
  })

  it('says when someone else saved the draft first, and does not overwrite it', async () => {
    serve({ save: () => [{ detail: 'Pat saved this draft at 10:01:02, after you opened it: open it again to see their changes.' }, 409] })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: /ward_b/ }))
    await screen.findByText('No problems.')
    fireEvent.change(await screen.findByTestId('yaml'), { target: { value: DRAFT + '# mine\n' } })
    expect(await screen.findByText(/Not saved: Pat saved this draft/, {}, { timeout: 3000 })).toBeTruthy()
  })

  it('heads a draft with just its name, the draft, Publish and Run', async () => {
    serve()
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: /ward_b/ }))
    await screen.findByText('No problems.')
    for (const name of ['Draft v2', 'Publish', 'Run']) expect(screen.getByRole('button', { name })).toBeTruthy()
    for (const name of [/Copy/, /Download/, /Discard/]) expect(screen.queryByRole('button', { name })).toBeNull()
  })

  it('publishes the text as a new version, with what changed', async () => {
    const fetchMock = serve()
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: /ward_b/ }))
    await screen.findByText('No problems.')
    fireEvent.click(screen.getByRole('button', { name: 'Publish' }))
    fireEvent.change(screen.getByLabelText('Why'), { target: { value: 'wider aisle' } })
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Publish v2' })) })
    expect(await screen.findByText('Published v2')).toBeTruthy()
    expect(JSON.parse(calls(fetchMock, '/api/sim/scenarios/ward_b/publish/')[0][1].body)).toEqual({ yaml: DRAFT, reason: 'wider aisle' })
  })

  it('shows a published version read-only, and the library read-only too', async () => {
    serve()
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: /ward_b/ }))
    fireEvent.click(await screen.findByRole('button', { name: 'v1' }))
    await waitFor(() => expect(screen.getByTestId('yaml').value).toBe('name: ward_b\n# v1\n'))
    expect(screen.getByTestId('yaml').readOnly).toBe(true)
    expect(screen.getByText('v1: never changes')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /crossing_paths/ }))
    expect(await screen.findByText(/read-only here/)).toBeTruthy()
    expect(screen.getByTestId('yaml').readOnly).toBe(true)
    expect(screen.queryByRole('button', { name: /Publish/ })).toBeNull()
  })

  it('makes a new scenario as a copy', async () => {
    const fetchMock = serve()
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: /crossing_paths/ }))
    fireEvent.click(await screen.findByRole('button', { name: 'Copy…' }))
    fireEvent.change(screen.getByLabelText('New name'), { target: { value: 'crossing_wide' } })
    fireEvent.click(screen.getByRole('button', { name: 'Make it' }))
    await waitFor(() => expect(fetchMock.mock.calls.some(([u, o]) => u === '/api/sim/scenarios/' && o?.method === 'POST')).toBe(true))
    const [, options] = fetchMock.mock.calls.find(([u, o]) => u === '/api/sim/scenarios/' && o?.method === 'POST')
    expect(JSON.parse(options.body)).toEqual({ name: 'crossing_wide', copy_from: 'crossing_paths' })
  })

  it('has no tabs: floors are the Sites page\'s and robot models the Robot models page\'s', async () => {
    const fetchMock = serve()
    render(<App />)
    await screen.findByRole('button', { name: /ward_b/ })
    expect(screen.queryByRole('tab')).toBeNull()
    expect(calls(fetchMock, '/api/sim/floors/')).toHaveLength(0)
  })

  it('chooses the floor and adds robots from lists, into the text', async () => {
    serve()
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: /ward_b/ }))
    await screen.findByText('No problems.')
    const lists = within(screen.getByRole('region', { name: 'Choose from lists' }))
    const box = screen.getByTestId('yaml')
    fireEvent.change(lists.getByLabelText('Floor'), { target: { value: 'Hospital / Ward B' } })
    expect(box.value).toBe('name: ward_b\nsite: Sim ward_b\nfloor: Hospital / Ward B\n')
    fireEvent.change(lists.getByLabelText('Robot model'), { target: { value: 'uv' } })
    // B has a robot already (R01): A, the free node, is offered first.
    const starts = within(lists.getByRole('group', { name: 'Start at' }))
    expect(starts.getByRole('button', { name: 'A' }).getAttribute('aria-pressed')).toBe('true')
    expect(starts.getByRole('button', { name: 'B' }).getAttribute('aria-pressed')).toBe('false')
    fireEvent.click(lists.getByRole('button', { name: 'Add robot' }))
    expect(box.value).toBe('name: ward_b\nsite: Sim ward_b\nfloor: Hospital / Ward B\nrobots:\n'
      + '  - {serial: R02, model: uv, node: A}\n')
    fireEvent.change(lists.getByLabelText('How many'), { target: { value: '3' } })
    expect(lists.getByRole('button', { name: 'Add 3 robots' }).disabled).toBe(true)   // the floor has two nodes
    expect(await screen.findByText('Unsaved changes')).toBeTruthy()
  })

  it('finds the floor and robot models a scenario names, wherever it names them', () => {
    expect(partLinks('floor: Hospital / Ward B   # live in March\n').map(l => [l.start, l.end, l.key]))
      .toEqual([[8, 25, 'Hospital / Ward B']])
    const text = 'name: x\nfloor: small_loop\nrobot_models:\n  - tug  # the usual\n  - big_tug\nrobots:\n  - { serial: R1, model: tug }\n'
    expect(partLinks(text).map(l => [l.line, l.start, l.end, l.kind, l.key])).toEqual([
      [2, 8, 18, 'floor', 'small_loop'],
      [4, 5, 8, 'robot_model', 'tug'],
      [5, 5, 12, 'robot_model', 'big_tug'],
      [7, 26, 29, 'robot_model', 'tug'],
    ])
    expect(partLinks('robot_models: [tug, big_tug]\n').map(l => [l.start, l.key])).toEqual([[16, 'tug'], [21, 'big_tug']])
    expect(partLinks(undefined)).toEqual([])
  })

  it('jumps from a scenario to its floor on the Sites page, and to a robot model on the Robot models page', async () => {
    const fetchMock = serve()
    const linked = { ...DETAIL, draft_yaml: 'name: ward_b\nfloor: small_loop\nrobot_models: [tug]\n' }
    const inner = fetchMock.getMockImplementation()
    fetchMock.mockImplementation(async (url, options) => (url === '/api/sim/scenarios/ward_b/'
      ? { ok: true, status: 200, json: async () => linked } : inner(url, options)))
    const first = render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: /ward_b/ }))
    await screen.findByText('No problems.')
    fireEvent.click(await screen.findByRole('button', { name: 'tug' }))
    expect(await screen.findByRole('region', { name: 'Robot model tug' })).toBeTruthy()
    expect(window.location.pathname + window.location.search).toBe('/site/robot-models?key=tug')
    first.unmount()

    window.history.replaceState({}, '', '/site/simulation/definition')
    render(<App />)
    await screen.findByText('No problems.')   // ward_b again, remembered
    fireEvent.click(await screen.findByRole('button', { name: 'small_loop' }))
    // A library floor's key: opened where it is on the Sites page.
    await waitFor(() => expect(window.location.pathname).toBe('/site/sites'))
    expect(decodeURIComponent(window.location.search)).toBe('?floor=Library small_loop / Ground')
  })

  it('comes back to what was open last time', async () => {
    serve()
    const first = render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: /ward_b/ }))
    await screen.findByText('No problems.')
    first.unmount()

    const second = render(<App />)
    expect(await screen.findByRole('heading', { name: 'ward_b' })).toBeTruthy()
    second.unmount()

    // One that has gone since is forgotten, without a fuss.
    localStorage.setItem('fms.scenarios.last', JSON.stringify({ kind: 'scenario', scenario: 'gone' }))
    render(<App />)
    expect(await screen.findByText(/Choose a scenario/)).toBeTruthy()
    await waitFor(() => expect(JSON.parse(localStorage.getItem('fms.scenarios.last')).scenario).toBeNull())
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('lets the panels be dragged wider or narrower, and remembers', async () => {
    serve()
    const { unmount } = render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: /ward_b/ }))
    await screen.findByText('No problems.')
    const list = screen.getByRole('separator', { name: 'Resize the list' })
    fireEvent.mouseDown(list, { clientX: 224 })
    fireEvent.mouseMove(window, { clientX: 324 })
    fireEvent.mouseUp(window)
    expect(list.getAttribute('aria-valuenow')).toBe('324')
    const side = screen.getByRole('separator', { name: 'Resize the checks and preview' })
    fireEvent.keyDown(side, { key: 'ArrowLeft' })   // the bar moves left: the right column grows
    expect(side.getAttribute('aria-valuenow')).toBe('432')
    unmount()
    render(<App />)
    expect((await screen.findByRole('separator', { name: 'Resize the list' })).getAttribute('aria-valuenow')).toBe('324')
    fireEvent.doubleClick(screen.getByRole('separator', { name: 'Resize the list' }))
    expect(screen.getByRole('separator', { name: 'Resize the list' }).getAttribute('aria-valuenow')).toBe('224')
  })

  it('lets someone without site.simulations look but not change', async () => {
    serve({ me: { ...ME, capabilities: [] } })
    render(<App />)
    expect(screen.queryByRole('button', { name: 'New scenario' })).toBeNull()
    fireEvent.click(await screen.findByRole('button', { name: /ward_b/ }))
    await screen.findByText('No problems.')
    expect((await screen.findByTestId('yaml')).readOnly).toBe(true)
    expect(screen.queryByRole('button', { name: /Publish/ })).toBeNull()
  })

  it('runs the draft that is open, and turns to the Run view, showing it on the operator map', async () => {
    const fetchMock = serve()
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: /ward_b/ }))
    await screen.findByText('No problems.')
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Run' })) })
    expect(screen.queryByLabelText('Run mode')).toBeNull()
    expect(runAsked(fetchMock)).toEqual({ scenario: 'ward_b', mode: 'live', version: 'draft' })
    const map = await screen.findByTitle('Operator map: run 12')
    expect(window.location.pathname).toBe('/site/simulation/run')
    expect(map.getAttribute('src')).toMatch(/^http:\/\/localhost:5278\/operator\/map\?floor=4&fleet_token=tok&fleet_user=/)
    expect(screen.getByText(/on Sim ward_b \/ Ground/)).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Run' }).getAttribute('aria-current')).toBe('page')
  })

  it('opens a scenario from the old address, ?name= and all', async () => {
    serve()
    window.history.replaceState({}, '', '/site/scenarios?name=ward_b')
    render(<App />)
    expect(await screen.findByRole('heading', { name: 'ward_b' })).toBeTruthy()
    expect(window.location.pathname).toBe('/site/simulation/definition')
  })

  it('runs the published version shown, or a library scenario as it is', async () => {
    let fetchMock = serve()
    const { unmount } = render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: /ward_b/ }))
    fireEvent.click(await screen.findByRole('button', { name: 'v1' }))
    await waitFor(() => expect(screen.getByTestId('yaml').value).toBe('name: ward_b\n# v1\n'))
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Run' })) })
    expect(runAsked(fetchMock)).toEqual({ scenario: 'ward_b', mode: 'live', version: '1' })
    unmount()
    vi.restoreAllMocks()
    window.history.replaceState({}, '', '/site/simulation/definition')
    fetchMock = serve()
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: /crossing_paths/ }))
    await screen.findByText(/read-only here/)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Run' })) })
    expect(runAsked(fetchMock)).toEqual({ scenario: 'crossing_paths', mode: 'live' })
  })

  it('waits for a first run to set up its floor, then shows the map on it', async () => {
    const fetchMock = serve()
    const inner = fetchMock.getMockImplementation()
    let checks = 0
    fetchMock.mockImplementation(async (url, options = {}) => {
      const json = (body, status = 200) => ({ ok: true, status, json: async () => body })
      if (url === '/api/sim/runs/' && options.method === 'POST') return json({ id: 13, location: null, status: 'requested' }, 201)
      if (url === '/api/sim/runs/live/') {
        checks += 1
        return json({ run: { id: 13, scenario_name: 'ward_b', status: 'running', stop_requested: false,
          location: checks > 2 ? { site: 'Sim ward_b', floor: 'Ground', floor_id: 5 } : null } })
      }
      return inner(url, options)
    })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: /ward_b/ }))
    await screen.findByText('No problems.')
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Run' })) })
    expect(await screen.findByText(/Run 13 \(ward_b\) is setting up its floor/)).toBeTruthy()
    const map = await screen.findByTitle('Operator map: run 13', {}, { timeout: 6000 })
    expect(map.getAttribute('src')).toMatch(/\/operator\/map\?floor=5&/)
    expect(screen.queryByText(/is setting up its floor/)).toBeNull()
  }, 10000)

  it('says how the run shown has ended, and with no run going says how to start one', async () => {
    const fetchMock = serve()
    const inner = fetchMock.getMockImplementation()
    let going = true
    fetchMock.mockImplementation(async (url, options = {}) => {
      const json = (body) => ({ ok: true, status: 200, json: async () => body })
      if (url === '/api/sim/runs/live/') return json({ run: going ? { id: 9, scenario_name: 'crossing_paths', status: 'running', stop_requested: false, location: { site: 'Library crossing', floor: 'Ground', floor_id: 3 } } : null })
      if (url === '/api/sim/runs/9/') return json({ id: 9, scenario_name: 'crossing_paths', status: 'failed', result: { failure: 'the broker went away' } })
      return inner(url, options)
    })
    window.history.replaceState({}, '', '/site/simulation/run')
    render(<App />)
    expect(await screen.findByTitle('Operator map: run 9')).toBeTruthy()
    going = false
    expect(await screen.findByText(/Run 9 \(crossing_paths\) has failed: the broker went away/, {}, { timeout: 4000 })).toBeTruthy()
    expect(screen.queryByTitle('Operator map: run 9')).toBeNull()
    expect(screen.getByRole('link', { name: 'See its results' }).getAttribute('href')).toBe('/site/simulation/results')
    expect(screen.getByText(/Start one from/)).toBeTruthy()
  }, 10000)

  it('stops the run it started, then says when it has ended', async () => {
    const fetchMock = serve()
    const inner = fetchMock.getMockImplementation()
    let stopped = false
    let checksSinceStop = 0
    fetchMock.mockImplementation(async (url, options = {}) => {
      if (url === '/api/sim/runs/12/stop/') { stopped = true; return { ok: true, status: 200, json: async () => ({ id: 12 }) } }
      if (url === '/api/sim/runs/live/' && stopped) {   // stopping at first, then ended
        checksSinceStop += 1
        const run = checksSinceStop > 1 ? null : { id: 12, scenario_name: 'ward_b', status: 'running', stop_requested: true }
        return { ok: true, status: 200, json: async () => ({ run }) }
      }
      return inner(url, options)
    })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: /ward_b/ }))
    await screen.findByText('No problems.')
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Run' })) })
    await screen.findByTitle('Operator map: run 12')
    fireEvent.click(screen.getByRole('link', { name: 'Definition' }))
    fireEvent.click(await screen.findByRole('button', { name: /ward_b/ }))
    await act(async () => { fireEvent.click(await screen.findByRole('button', { name: 'Stop Run 12' })) })
    expect(stopped).toBe(true)
    expect(screen.getByText('Stopping run 12…')).toBeTruthy()
    expect(await screen.findByText('Run 12 has ended', {}, { timeout: 3000 })).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Stop Run 12' })).toBeNull()
  })

  it('offers to stop a run already going, and takes the button away when it ends of its own accord', async () => {
    const fetchMock = serve()
    const inner = fetchMock.getMockImplementation()
    let going = true
    fetchMock.mockImplementation(async (url, options = {}) => (url === '/api/sim/runs/live/'
      ? { ok: true, status: 200, json: async () => ({ run: going ? { id: 9, scenario_name: 'crossing_paths', status: 'running', stop_requested: false } : null }) }
      : inner(url, options)))
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: /ward_b/ }))
    expect(await screen.findByRole('button', { name: 'Stop Run 9' })).toBeTruthy()
    going = false
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Stop Run 9' })).toBeNull(), { timeout: 3000 })
    expect(screen.queryByText(/Run 9 has ended/)).toBeNull()
  })

  it('stays on Definition, saying why, if the run is refused', async () => {
    const fetchMock = serve()
    const inner = fetchMock.getMockImplementation()
    fetchMock.mockImplementation(async (url, options = {}) => (url === '/api/sim/runs/' && options.method === 'POST'
      ? { ok: false, status: 400, json: async () => ({ detail: 'ward_b has nothing to run yet.' }) }
      : inner(url, options)))
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: /ward_b/ }))
    await screen.findByText('No problems.')
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Run' })) })
    expect(await screen.findByText('ward_b has nothing to run yet.')).toBeTruthy()
    expect(window.location.pathname).toBe('/site/simulation/definition')
  })

  it('offers to stop a live run that is in the way, and says when it has ended', async () => {
    const fetchMock = serve()
    const inner = fetchMock.getMockImplementation()
    let stopped = false
    fetchMock.mockImplementation(async (url, options = {}) => {
      if (url === '/api/sim/runs/' && options.method === 'POST') return { ok: false, status: 409, json: async () => ({ detail: 'Run 7 (crossing_paths) is still going: only one live run at a time.', running: { id: 7, scenario_name: 'crossing_paths', stopping: false } }) }
      if (url === '/api/sim/runs/7/stop/') { stopped = true; return { ok: true, status: 200, json: async () => ({ id: 7 }) } }
      if (url === '/api/sim/runs/7/') return { ok: true, status: 200, json: async () => ({ id: 7, status: stopped ? 'stopped' : 'running' }) }
      return inner(url, options)
    })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: /ward_b/ }))
    await screen.findByText('No problems.')
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Run' })) })
    expect(await screen.findByText(/Run 7 \(crossing_paths\) is still going/)).toBeTruthy()
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Stop run 7' })) })
    expect(stopped).toBe(true)
    expect(screen.getByText('Stopping run 7…')).toBeTruthy()
    expect(await screen.findByText('Run 7 has ended: press Run again', {}, { timeout: 3000 })).toBeTruthy()
    expect(screen.queryByText(/is still going/)).toBeNull()
    expect(screen.getByRole('button', { name: 'Run' })).toBeTruthy()
  })

  it('offers no run while there are problems, nor to someone who may not run simulations', async () => {
    serve({ check: () => BROKEN })
    const { unmount } = render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: /ward_b/ }))
    await screen.findByText(/Line 2: Station Ward/)
    expect(screen.getByRole('button', { name: 'Run' }).disabled).toBe(true)
    unmount()
    vi.restoreAllMocks()
    serve({ me: { ...ME, capabilities: [] } })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: /ward_b/ }))
    await screen.findByText('No problems.')
    expect(screen.queryByRole('button', { name: 'Run' })).toBeNull()
  })
})
