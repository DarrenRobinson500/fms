import { cleanup, configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'

// What the Sites page took over from the Maps, Site files, Map changes and Robots pages: a site's Export, Import and
// robots; a floor's map changes; and, with Edit on for a draft, every version, Scan, YAML and Reload map.

// Monaco cannot run here: a text box stands in for it.
vi.mock('./components/monacoSetup', () => ({ setSchema: () => {} }))
vi.mock('@monaco-editor/react', () => ({
  default: ({ value, onChange, options }) => (
    <textarea data-testid="yaml" value={value} readOnly={options?.readOnly} onChange={e => onChange?.(e.target.value)} />
  ),
}))

configure({ asyncUtilTimeout: 4000 })   // the first page of a file is slow to appear on a busy machine

const EVERYTHING = ['site.sites', 'site.maps', 'site.map_publish', 'site.robots', 'operator.robot_status']
const ME = { id: 1, display_name: 'Sam', apps: ['site'], capabilities: EVERYTHING }
const base = { floor: 10, resolution_m: 0.1, origin_x_m: 0, origin_y_m: 0, width_cells: 100, height_cells: 60,
  node_count: 2, edge_count: 1, zone_count: 0, reason: '', updated_at: 't' }
const V1 = { ...base, id: 1, number: 1, status: 'published', is_current: false }
const V2 = { ...base, id: 2, number: 2, status: 'published', is_current: false }
const V3 = { ...base, id: 4, number: 3, status: 'published', is_current: true }
const DRAFT = { ...base, id: 3, number: null, status: 'draft', is_current: false, based_on: 4, next_number: 4 }
const GRAPH = {
  nodes: [{ key: 'A', x_m: 1, y_m: 1, station: 'Pharmacy' }, { key: 'B', x_m: 8, y_m: 1, station: null }],
  edges: [{ from: 'A', to: 'B', width_m: 1.2, one_way: false }], zones: [],
}
const YAML = 'nodes:\n  A: [1, 1]\n  B: [8, 1]\nedges:\n  - [A, B, 1.2]\nstations:\n  - {name: Pharmacy, node: A}\n'
const SIM_FLOOR_TEXT = 'nodes:\n  A: [1, 1]\n'
const LIVE = { online: true, x: 4, y: 3, theta: 0, battery: 64 }
const ROBOTS = [
  { id: 1, name: 'Tug 1', model_name: 'Tug', status: 'active', floor: 11, live: LIVE },
  { id: 2, name: 'Tug 2', model_name: 'Tug', status: 'maintenance', floor: 10, live: {} },
  { id: 3, name: 'Elsewhere', model_name: 'Tug', status: 'active', floor: 99, live: {} },
  { id: 4, name: 'New one', model_name: 'Tug', status: 'active', floor: null, live: {} },
]
const PLAN = {
  errors: [], token: 'abc',
  actions: [
    { what: 'Site Hospital', do: 'unchanged', detail: '' },
    { what: 'Station Ward 4 on Ground', do: 'create', detail: 'dropoff at (8, 5)' },
    { what: 'Route graph of Ground', do: 'draft', detail: 'a new draft from map v1' },
    { what: 'Station Ward 3 on Ground', do: 'keep', detail: 'not in the file: kept (an import never deletes)' },
  ],
}
const SHELF = { id: 5, floor: 10, kind: 'obstacle', klass: 'static', status: 'proposed', x_m: 4, y_m: 1,
  radius_m: 0.5, edges: [['A', 'B', 0.1]], first_seen: '2027-01-15T08:10:00Z', last_seen: '2027-01-16T09:00:00Z',
  passes: 3, robots: ['MS01', 'MS02'], reason: '', published_number: null,
  evidence: [{ robot: 'MS01', started_at: '2027-01-15T08:10:00Z', sightings: 9, x_m: 4.01, y_m: 1.02, confidence: 0.8 }] }
const STALENESS = { max_unobserved_s: 604800, patrol_from_s: 453600, over_limit: 1, edges: [{ a: 'A', b: 'B', seen_at: null, age_s: 700000 }] }
const WARNING = [{ level: 'warning', message: 'Pharmacy cannot be reached from the rest of the graph.' }]
const CHECKS = { summary: { error: 0, warning: 1, info: 0 }, findings: [{ level: 'warning', message: 'Edge A-B is narrow.', refs: {} }],
  zones_changed: false, edited_by_you: false }

function serve({ me = ME, versions = [DRAFT, V3, V2, V1], plan = PLAN, scans = [], scan = null } = {}) {
  return vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options = {}) => {
    const json = (body, status = 200) => ({ ok: status < 400, status, json: async () => body, blob: async () => new Blob() })
    const body = typeof options.body === 'string' ? JSON.parse(options.body) : options.body
    if (url === '/api/auth/me/') return json(me)
    if (url === '/api/site/sites/') return json([{ id: 1, name: 'Hospital', time_zone: 'Australia/Sydney' }])
    if (url === '/api/site/floors/') return json([{ id: 10, site: 1, name: 'Ground', level: 0, station_count: 0 },
      { id: 11, site: 1, name: 'First', level: 1, station_count: 0 }])
    if (url === '/api/site/site-file/plan/') return json(plan)
    if (url === '/api/site/site-file/apply/') return json(PLAN)
    if (url === '/api/robot/robots/' && !options.method) return json(ROBOTS)
    if (url === '/api/robot/robots/unregistered/') return json([{ key: 'acme/R7', last_seen: 1 }])
    if (url === '/api/robot/models/') return json([{ id: 2, name: 'Tug' }])
    if (url.endsWith('/maintenance/')) return json({ ...ROBOTS[0], status: 'maintenance' })
    if (url.startsWith('/api/map/versions/?floor=')) return json(versions.map(v => ({ ...v, floor: Number(url.split('=')[1]) })))
    if (url.startsWith('/api/map/changes/?')) return json([SHELF])
    if (url === '/api/map/changes/5/') return json(SHELF)
    if (url === '/api/map/changes/5/approve/') {
      if (!body.acknowledge_warnings) return json({ detail: 'The checks found 1 warning(s).', findings: WARNING }, 400)
      return json({ change: { ...SHELF, status: 'approved', published_number: 4 }, version: { id: 9 }, missions_rejected: [] })
    }
    if (url.endsWith('/current/')) return json({ floor: 10, version: V3, sequence: 1 })
    if (url.endsWith('/staleness/')) return json(STALENESS)
    if (url.endsWith('/try-in-scenario/')) return json({ kind: 'scenario', name: body.name }, 201)
    if (scan && url === `/api/map/scans/${scan.id}/`) return json(scan)
    if (url.endsWith('/scans/')) return json({ scans, robots: [{ id: 1, name: 'Tug 1', why_not: null }] })
    if (url.endsWith('/graph/yaml/check/')) return json({ errors: [], warnings: [], graph: GRAPH })
    if (url.endsWith('/graph/yaml/') && !options.method) return json({ yaml: YAML })
    if (url.endsWith('/checks/')) return json(CHECKS)
    if (url.endsWith('/graph/')) return json(GRAPH)
    if (url.endsWith('/plan/')) return json({ plan: null })
    if (options.method) return json(DRAFT, 201)
    return json([])
  })
}

const posted = (fetchMock, test) => fetchMock.mock.calls.filter(([u, o]) => o?.method && test(u))
const place = (selected) => {
  localStorage.setItem('fms.sites.place', JSON.stringify({ open: { 'site-1': true }, selected }))
  window.history.replaceState({}, '', '/site/sites')
  render(<App />)
}

describe('the Sites page', () => {
  beforeEach(() => {
    localStorage.clear()
    localStorage.setItem('fleet_token', 'tok')
  })
  // Unmount before fetch is restored: the page's reads after an import, and its robots poll, would otherwise
  // reach the real fetch once a test has ended.
  afterEach(() => { cleanup(); vi.restoreAllMocks() })

  it('has no Maps, Site files, Map changes or Robots pages', async () => {
    serve()
    window.history.replaceState({}, '', '/site/maps')
    render(<App />)
    await screen.findByRole('link', { name: 'Sites' })
    await waitFor(() => expect(window.location.pathname).toBe('/site/sites'))
    for (const name of ['Maps', 'Site files', 'Map changes', 'Robots']) expect(screen.queryByRole('link', { name })).toBeNull()
  })

  describe('a site', () => {
    it('imports a site file: plans it, shows what would change, and applies that plan', async () => {
      const fetchMock = serve()
      place({ kind: 'site', id: 1 })
      expect(await screen.findByRole('button', { name: 'Export' })).toBeTruthy()
      expect(screen.queryByText(/Time zone/)).toBeNull()
      fireEvent.click(screen.getByRole('button', { name: 'Import' }))
      fireEvent.change(await screen.findByTestId('yaml'), { target: { value: 'site: Hospital\n' } })
      fireEvent.click(screen.getByRole('button', { name: 'Plan' }))
      const plan = within(await screen.findByRole('table', { name: 'Plan' }))
      expect(plan.getByText('New draft map')).toBeTruthy()
      fireEvent.click(screen.getByRole('button', { name: 'Apply 2 change(s)' }))
      expect(await screen.findByText('Applied 2 change(s).')).toBeTruthy()
      const [[, options]] = posted(fetchMock, u => u === '/api/site/site-file/apply/')
      expect(JSON.parse(options.body)).toEqual({ yaml: 'site: Hospital\n', token: 'abc' })
    })

    it('lists the problems in a site file and offers no apply', async () => {
      serve({ plan: { errors: ['Floor Ground, station 1: kind is one of charger, dropoff.'], actions: [], token: null } })
      place({ kind: 'site', id: 1 })
      fireEvent.click(await screen.findByRole('button', { name: 'Import' }))
      fireEvent.change(await screen.findByTestId('yaml'), { target: { value: 'site: Hospital\n' } })
      fireEvent.click(screen.getByRole('button', { name: 'Plan' }))
      expect(await screen.findByText(/kind is one of/)).toBeTruthy()
      expect(screen.queryByRole('button', { name: /Apply/ })).toBeNull()
    })

    it('has a Robots row first, with how many there are, which lists the robots on its floors', async () => {
      serve()
      place({ kind: 'site', id: 1 })
      expect(screen.queryByRole('region', { name: 'Robots' })).toBeNull()   // not on the site's own panel
      const robotsRow = await screen.findByRole('button', { name: 'Robots 2' })
      expect(robotsRow.compareDocumentPosition(screen.getByRole('button', { name: /^Ground/ })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
      fireEvent.click(robotsRow)
      expect(await screen.findByRole('region', { name: 'Robots · Hospital' })).toBeTruthy()
      expect(await screen.findByRole('button', { name: 'Tug 1' })).toBeTruthy()
    })

    it('lists the robots on its floors, with their model and floor, and puts one into maintenance', async () => {
      const fetchMock = serve()
      place({ kind: 'robots', id: 1 })
      const robots = within(await screen.findByRole('region', { name: 'Robots' }))
      await robots.findByRole('button', { name: 'Tug 1' })
      const rows = robots.getAllByRole('row').slice(1).map(r => r.textContent)
      expect(rows[0]).toContain('TugFirst')
      expect(rows[1]).toContain('Tug 2 (maintenance)TugGround')
      expect(robots.queryByText('Elsewhere')).toBeNull()   // on another site's floor
      expect(robots.queryByText('New one')).toBeNull()     // on no floor yet
      fireEvent.click(robots.getAllByRole('button', { name: 'Maintenance' })[0])
      fireEvent.change(screen.getByLabelText('Reason for Tug 1'), { target: { value: 'lamp change' } })
      fireEvent.click(screen.getByRole('button', { name: 'Start' }))
      await waitFor(() => expect(posted(fetchMock, u => u.endsWith('/maintenance/'))).toHaveLength(1))
      const [[url, options]] = posted(fetchMock, u => u.endsWith('/maintenance/'))
      expect([url, JSON.parse(options.body)]).toEqual(['/api/robot/robots/1/maintenance/', { maintenance: true, reason: 'lamp change' }])
      expect(robots.getByRole('button', { name: 'Return to service' })).toBeTruthy()   // Tug 2's
    })

    it('shows a robot clicked on its floor, where it is', async () => {
      serve()
      place({ kind: 'robots', id: 1 })
      fireEvent.click(await screen.findByRole('button', { name: 'Tug 1' }))
      expect(await screen.findByRole('region', { name: 'Tug 1 · First' })).toBeTruthy()
      const marker = await screen.findByTestId('robot-marker')
      expect(marker.querySelector('circle').getAttribute('cx')).toBe('4')
      expect(marker.querySelector('circle').getAttribute('cy')).toBe('-3')
    })

    it('says when where a robot is is not known', async () => {
      serve()
      place({ kind: 'robot', id: 2, floor: 10 })
      expect(await screen.findByText('Where Tug 2 is on this floor is not known now.')).toBeTruthy()
      expect(screen.queryByTestId('robot-marker')).toBeNull()
    })

    it('offers to register a robot that is talking but unknown', async () => {
      serve()
      place({ kind: 'robots', id: 1 })
      fireEvent.click(await screen.findByRole('button', { name: 'Register' }))
      await waitFor(() => expect(screen.getByLabelText('Serial number').value).toBe('R7'))
      expect(screen.getByLabelText('Manufacturer').value).toBe('acme')
    })

    it('exports without the permissions, but does not import, register or set maintenance', async () => {
      serve({ me: { ...ME, capabilities: [] } })
      place({ kind: 'site', id: 1 })
      expect(await screen.findByRole('button', { name: 'Export' })).toBeTruthy()
      expect(screen.queryByRole('button', { name: 'Import' })).toBeNull()
      fireEvent.click(screen.getByRole('button', { name: /^Robots/ }))
      await screen.findByRole('button', { name: 'Tug 1' })
      expect(screen.queryByRole('button', { name: 'Maintenance' })).toBeNull()
      expect(screen.queryByRole('button', { name: '+ Register a robot' })).toBeNull()
    })
  })

  describe('a floor\'s map changes', () => {
    it('are hidden until asked for, then show a proposal over the current map, and how stale the edges are', async () => {
      serve()
      place({ kind: 'floor', id: 10 })
      const toggle = await screen.findByRole('button', { name: 'Map changes' })
      expect(toggle.getAttribute('aria-pressed')).toBe('false')
      expect(screen.queryByRole('region', { name: 'Map changes' })).toBeNull()
      fireEvent.click(toggle)
      fireEvent.click(await screen.findByRole('button', { name: '5' }))
      expect(await screen.findByText('Map change 5')).toBeTruthy()
      expect(screen.getByTestId('change-overlay')).toBeTruthy()
      expect(screen.getByText(/Seen on 3 pass\(es\) by MS01, MS02/)).toBeTruthy()
      expect(screen.getByText(/1 of 1 edge\(s\) unobserved for longer than 7.0 days/)).toBeTruthy()
    })

    it('approve only once the warnings have been read', async () => {
      const fetchMock = serve()
      place({ kind: 'floor', id: 10 })
      fireEvent.click(await screen.findByRole('button', { name: 'Map changes' }))
      fireEvent.click(await screen.findByRole('button', { name: '5' }))
      fireEvent.click(await screen.findByRole('button', { name: 'Approve into a new version' }))
      expect(await screen.findByText(WARNING[0].message)).toBeTruthy()
      fireEvent.click(screen.getByLabelText('I have read the warnings'))
      fireEvent.click(screen.getByRole('button', { name: 'Approve into a new version' }))
      expect(await screen.findByText(/In version v4/)).toBeTruthy()
      const calls = posted(fetchMock, u => u === '/api/map/changes/5/approve/')
      expect(calls.map(([, o]) => JSON.parse(o.body).acknowledge_warnings)).toEqual([false, true])
    })

    it('offer no decisions without the permissions', async () => {
      serve({ me: { ...ME, capabilities: [] } })
      place({ kind: 'floor', id: 10 })
      fireEvent.click(await screen.findByRole('button', { name: 'Map changes' }))
      fireEvent.click(await screen.findByRole('button', { name: '5' }))
      await screen.findByText('Map change 5')
      expect(screen.queryByRole('button', { name: 'Approve into a new version' })).toBeNull()
      expect(screen.queryByRole('button', { name: 'Reject' })).toBeNull()
    })
  })

  describe('a draft with Edit on', () => {
    const openDraft = async (me = ME) => {
      const fetchMock = serve({ me })
      place({ kind: 'floor', id: 10 })
      fireEvent.click(await screen.findByRole('button', { name: 'v4 · Draft' }))
      fireEvent.click(await screen.findByRole('button', { name: 'Edit' }))
      await screen.findByRole('group', { name: 'What a click does' })
      return fetchMock
    }

    it('offers its tools only with Edit on', async () => {
      serve()
      place({ kind: 'floor', id: 10 })
      fireEvent.click(await screen.findByRole('button', { name: 'v4 · Draft' }))
      await screen.findByRole('button', { name: 'Edit' })
      for (const name of ['Scan', 'YAML', 'Reload map', 'Show all versions']) expect(screen.queryByRole('button', { name })).toBeNull()
      expect(screen.getByRole('button', { name: 'Map changes' })).toBeTruthy()
    })

    it('shows every version, at the left of the tablets, and keeps them shown when an old one is opened', async () => {
      await openDraft()
      const versions = () => within(screen.getByRole('group', { name: 'Map versions' }))
      expect(versions().getAllByRole('button').map(b => b.textContent))
        .toEqual(['Show all versions', 'v2 · Superseded', 'v3 · Published', 'v4 · Draft'])
      fireEvent.click(versions().getByRole('button', { name: 'Show all versions' }))
      expect(versions().getAllByRole('button').map(b => b.textContent))
        .toEqual(['Show all versions', 'v1 · Superseded', 'v2 · Superseded', 'v3 · Published', 'v4 · Draft'])
      fireEvent.click(versions().getByRole('button', { name: 'v1 · Superseded' }))
      expect(await screen.findByText(/An earlier map, v1/)).toBeTruthy()
      expect(versions().getByRole('button', { name: 'v1 · Superseded' }).getAttribute('aria-pressed')).toBe('true')
    })

    const showAll = () => fireEvent.click(within(screen.getByRole('group', { name: 'Map versions' })).getByRole('button', { name: 'Show all versions' }))

    it('rolls back to an earlier version with a reason, from every version shown', async () => {
      const fetchMock = await openDraft()
      showAll()
      fireEvent.click(screen.getByRole('button', { name: 'v1 · Superseded' }))
      const button = await screen.findByRole('button', { name: 'Roll back to v1' })
      expect(button.disabled).toBe(true)
      expect(screen.queryByRole('button', { name: 'Delete draft' })).toBeNull()
      fireEvent.change(screen.getByLabelText('Reason for rolling back'), { target: { value: 'v3 blocks the lift' } })
      fireEvent.click(button)
      await waitFor(() => expect(posted(fetchMock, u => u.endsWith('/floors/10/rollback/'))).toHaveLength(1))
      const [[, options]] = posted(fetchMock, u => u.endsWith('/floors/10/rollback/'))
      expect(JSON.parse(options.body)).toEqual({ version: 1, reason: 'v3 blocks the lift' })
    })

    it('offers no roll back to the live map, and deletes the draft, with Edit on, once confirmed', async () => {
      const fetchMock = serve()
      place({ kind: 'floor', id: 10 })
      fireEvent.click(await screen.findByRole('button', { name: 'v4 · Draft' }))
      await screen.findByRole('button', { name: 'Edit' })
      expect(screen.queryByRole('button', { name: 'Delete draft' })).toBeNull()   // only while editing
      fireEvent.click(screen.getByRole('button', { name: 'Edit' }))
      fireEvent.click(await screen.findByRole('button', { name: 'Delete draft' }))
      let dialog = within(screen.getByRole('dialog'))
      expect(dialog.getByRole('heading').textContent).toMatch(/^Delete Draft v4 of /)
      fireEvent.click(dialog.getByRole('button', { name: 'Cancel' }))
      expect(screen.queryByRole('dialog')).toBeNull()
      expect(posted(fetchMock, u => u.endsWith('/versions/3/'))).toHaveLength(0)
      fireEvent.click(screen.getByRole('button', { name: 'Delete draft' }))
      dialog = within(screen.getByRole('dialog'))
      fireEvent.change(dialog.getByLabelText(/Reason/), { target: { value: 'start again from v3' } })
      fireEvent.click(dialog.getByRole('button', { name: 'Delete draft' }))
      await waitFor(() => expect(posted(fetchMock, u => u.endsWith('/versions/3/'))).toHaveLength(1))
      const [[, options]] = posted(fetchMock, u => u.endsWith('/versions/3/'))
      expect([options.method, JSON.parse(options.body)]).toEqual(['DELETE', { reason: 'start again from v3' }])
      fireEvent.click(await screen.findByRole('button', { name: 'v3 · Published' }))
      await screen.findByText(/The live map, v3/)
      expect(screen.queryByRole('button', { name: /Roll back/ })).toBeNull()
    })

    it('tries the floor in a new draft scenario, with site.simulations', async () => {
      const fetchMock = await openDraft({ ...ME, capabilities: [...EVERYTHING, 'site.simulations'] })
      showAll()
      fireEvent.change(await screen.findByLabelText('Scenario name'), { target: { value: 'ground_trial' } })
      fireEvent.click(screen.getByRole('button', { name: 'Make a draft scenario' }))
      expect(await screen.findByText(/Made ground_trial/)).toBeTruthy()
      expect(screen.getByRole('link', { name: 'Open it' }).getAttribute('href')).toBe('/site/simulation/definition?name=ground_trial')
      const [[, options]] = posted(fetchMock, u => u.endsWith('/versions/3/try-in-scenario/'))
      expect(JSON.parse(options.body)).toEqual({ name: 'ground_trial' })
    })

    it('opens the floor a link names, as Site / Floor', async () => {
      serve()
      localStorage.removeItem('fms.sites.place')
      window.history.replaceState({}, '', `/site/sites?floor=${encodeURIComponent('Hospital / Ground')}`)
      render(<App />)
      expect(await screen.findByRole('heading', { name: 'Ground · level 0' })).toBeTruthy()
      await waitFor(() => expect(window.location.search).toBe(''))
    })

    it('offers nothing to do with a version until every version is shown, nor simulating without site.simulations', async () => {
      await openDraft()
      expect(screen.queryByRole('button', { name: /Roll back/ })).toBeNull()
      showAll()
      fireEvent.click(screen.getByRole('button', { name: 'v1 · Superseded' }))
      expect(await screen.findByRole('button', { name: 'Roll back to v1' })).toBeTruthy()
      expect(screen.queryByLabelText('Scenario name')).toBeNull()
    })

    it('shows a draft\'s re-scan results without Edit, highlighted while changes are to decide', async () => {
      const done = { id: 8, robot_name: 'GZ01', status: 'done', from_map: { id: 4, number: 3 } }
      const scan = { ...done, from_map: { id: 4, number: 3, resolution_m: 0.2, origin: [0, 0, 0], width_cells: 50, height_cells: 50 },
        comparison: { compared_m2: 80 }, differences_png: null, differences: [
          { id: 1, kind: 'added', label: 'New wall or object', area_m2: 0.2, centre: [1, 1], box: [0.8, 0.8, 1.2, 1.2], edges: [], nodes: [], decision: 'pending' },
          { id: 2, kind: 'removed', label: 'Wall or object gone', area_m2: 0.4, centre: [3, 3], box: [2.8, 2.8, 3.2, 3.2], edges: [], nodes: [], decision: 'rejected' }] }
      serve({ scans: [done], scan })
      place({ kind: 'floor', id: 10 })
      fireEvent.click(await screen.findByRole('button', { name: 'v4 · Draft' }))
      const results = within(await screen.findByRole('region', { name: 'Re-scan results' }))
      expect(await results.findByText('Re-scan results · 1 change to decide')).toBeTruthy()
      expect(await results.findByText(/2 changes found/)).toBeTruthy()
      expect(results.getByRole('button', { name: 'Accept 1' })).toBeTruthy()   // deciding needs no Edit
    })

    it('scans the draft with a robot', async () => {
      await openDraft()
      fireEvent.click(screen.getByRole('button', { name: 'Scan' }))
      const scan = within(await screen.findByRole('region', { name: 'Scan with a robot' }))
      expect((await scan.findByLabelText('Robot')).value).toBe('1')
      expect(scan.getByRole('button', { name: 'Start scan' })).toBeTruthy()
    })

    it('edits the route graph as YAML with the checks', async () => {
      const fetchMock = await openDraft()
      fireEvent.click(screen.getByRole('button', { name: 'YAML' }))
      const box = within(await screen.findByRole('region', { name: 'Route graph and zones' }))
      await waitFor(() => expect(box.getByTestId('yaml').value).toBe(YAML))
      expect(box.getByTestId('yaml').readOnly).toBe(false)
      expect(await box.findByText('Edge A-B is narrow.')).toBeTruthy()
      fireEvent.change(box.getByTestId('yaml'), { target: { value: SIM_FLOOR_TEXT } })
      fireEvent.change(box.getByLabelText('Reason for the change'), { target: { value: 'new bay' } })
      await waitFor(() => expect(box.getByRole('button', { name: 'Save to draft' }).disabled).toBe(false))
      fireEvent.click(box.getByRole('button', { name: 'Save to draft' }))
      await waitFor(() => expect(posted(fetchMock, u => u.endsWith('/versions/3/graph/yaml/'))).toHaveLength(1))
      const [[, options]] = posted(fetchMock, u => u.endsWith('/versions/3/graph/yaml/'))
      expect(JSON.parse(options.body)).toEqual({ yaml: SIM_FLOOR_TEXT, reason: 'new bay' })
    })

    it('reloads the map from a ROS map, as a new draft unless asked to put it in this one', async () => {
      const fetchMock = await openDraft()
      fireEvent.click(screen.getByRole('button', { name: 'Reload map' }))
      const form = within(await screen.findByRole('form', { name: 'Reload the map' }))
      expect(form.getByLabelText(/Put it in Draft v4/).checked).toBe(false)   // it has a scan already
      fireEvent.change(form.getByLabelText('YAML file'), { target: { files: [new File(['resolution: 0.05'], 'f.yaml')] } })
      fireEvent.change(form.getByLabelText('Image'), { target: { files: [new File(['P5'], 'f.pgm')] } })
      // Submitted directly: jsdom does not count files set this way as filling a required input.
      fireEvent.submit(form.getByRole('button', { name: 'Upload' }).closest('form'))
      await waitFor(() => expect(posted(fetchMock, u => u === '/api/map/versions/')).toHaveLength(1))
      const [[, options]] = posted(fetchMock, u => u === '/api/map/versions/')
      expect(options.body instanceof FormData).toBe(true)
      expect(options.body.get('floor')).toBe('10')
      await waitFor(() => expect(screen.queryByRole('form', { name: 'Reload the map' })).toBeNull())
    })
  })
})
