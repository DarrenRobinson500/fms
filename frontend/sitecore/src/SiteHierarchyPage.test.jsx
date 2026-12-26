import { cleanup, configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'

configure({ asyncUtilTimeout: 4000 })   // the first page of a file is slow to appear on a busy machine

const ME = { id: 1, display_name: 'Sam', apps: ['site'], capabilities: ['site.sites'] }
const VERSION = { id: 5, number: 3, status: 'published', is_current: true, width_cells: 0, height_cells: 0,
  resolution_m: 0.05, origin_x_m: 0, origin_y_m: 0 }
const GRAPH = { nodes: [{ key: 'n1', x_m: 1, y_m: 2, station: 'Pharmacy' }, { key: 'n2', x_m: 9, y_m: 2 }], edges: [], zones: [] }

// A fake server that keeps what is added and changed.
function serve(me = ME, versions = [VERSION]) {
  const db = {
    sites: [{ id: 1, name: 'Hospital', time_zone: 'Australia/Sydney' }],
    floors: [{ id: 11, site: 1, name: 'First', level: 1, station_count: 0 }, { id: 10, site: 1, name: 'Ground', level: 0, station_count: 1 }],
    stations: [{ id: 100, floor: 10, name: 'Pharmacy', kind: 'pickup', x_m: 1, y_m: 2, theta_rad: 0, is_active: true }],
  }
  const sent = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, { method = 'GET', body } = {}) => {
    const ok = (data, status = 200) => ({ ok: true, status, json: async () => data })
    const [, table, id] = url.match(/^\/api\/site\/(sites|floors|stations)\/(\d+)?/) || []
    if (method !== 'GET') {
      const data = JSON.parse(body)
      sent.push({ method, url, data })
      if (method === 'PATCH') return ok(Object.assign(db[table].find(r => r.id === Number(id)), data))
      const row = { id: 500 + sent.length, station_count: 0, is_active: true, ...data }
      db[table].push(row)
      return ok(row, 201)
    }
    if (url === '/api/auth/me/') return ok(me)
    if (url.startsWith('/api/map/versions/?')) return ok(versions)
    if (/^\/api\/map\/versions\/\d+\/graph\/$/.test(url)) return ok(GRAPH)
    if (table === 'stations') return ok(db.stations.filter(s => url.endsWith(`=${s.floor}`)))
    return ok(table ? db[table] : [])
  })
  return sent
}

const row = (name) => screen.findByRole('button', { name: new RegExp(`^${name}`) })
const openRow = async (name) => fireEvent.click(await screen.findByRole('button', { name: `Open ${name}` }))
const fill = (form, values) => Object.entries(values).forEach(([label, value]) =>
  fireEvent.change(within(form).getByLabelText(label), { target: { value } }))

describe('site hierarchy', () => {
  beforeEach(() => {
    localStorage.clear()
    localStorage.setItem('fleet_token', 'tok')
    window.history.replaceState({}, '', '/site/')
  })
  afterEach(() => { cleanup(); vi.restoreAllMocks() })

  it('starts as a list of sites, and opens to floors by level, then stations', async () => {
    serve()
    render(<App />)
    await row('Hospital')
    expect(screen.queryByText('Ground')).toBeNull()
    await openRow('Hospital')
    const ground = await row('Ground')
    expect(ground.compareDocumentPosition(await row('First')) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(screen.queryByText('Pharmacy')).toBeNull()
    await openRow('Ground')
    expect((await row('Pharmacy')).textContent).toContain('Pickup')
    fireEvent.click(screen.getByRole('button', { name: 'Close Hospital' }))
    expect(screen.queryByText('Ground')).toBeNull()
  })

  it('shows the map of the floor selected, without opening it', async () => {
    serve()
    render(<App />)
    await openRow('Hospital')
    fireEvent.click(await row('Ground'))
    expect(await screen.findByRole('img', { name: 'Map of Ground' })).toBeTruthy()
    expect(screen.getByText(/The live map, v3/)).toBeTruthy()
    expect(screen.queryByTestId('station-ring')).toBeNull()
    expect(screen.getByRole('button', { name: 'Open Ground' })).toBeTruthy()
  })

  it('shows the last three versions as tablets, and the map of the one clicked, which only a draft lets you edit', async () => {
    const was = (id, number) => ({ ...VERSION, id, number, is_current: false })
    const draft = { ...VERSION, id: 6, number: null, status: 'draft', is_current: false, based_on: 4 }
    serve({ ...ME, capabilities: ['site.maps'] }, [draft, VERSION, was(4, 2), was(3, 1)])
    render(<App />)
    await openRow('Hospital')
    fireEvent.click(await row('Ground'))
    const versions = within(await screen.findByRole('group', { name: 'Map versions' }))
    expect(versions.getAllByRole('button').map(b => b.textContent)).toEqual(['v2 · Superseded', 'v3 · Published', 'v4 · Draft'])
    expect(versions.getByRole('button', { name: 'v3 · Published' }).getAttribute('aria-pressed')).toBe('true')
    expect(screen.queryByRole('button', { name: 'Edit' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'v2 · Superseded' }))
    expect(await screen.findByText(/An earlier map, v2/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Edit' })).toBeNull()
    expect(globalThis.fetch.mock.calls.some(([url]) => url === '/api/map/versions/4/graph/')).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: 'v4 · Draft' }))
    expect(await screen.findByRole('button', { name: 'Edit' })).toBeTruthy()
    expect(screen.getByText(/publishing it would undo what v3 changed/)).toBeTruthy()   // it was started from v2
  })

  describe('publishing the draft', () => {
    const DRAFT = { ...VERSION, id: 6, number: null, status: 'draft', is_current: false, based_on: 5 }
    const CLEAR = { findings: [], zones_changed: false, edited_by_you: true }
    const PUBLISHER = { ...ME, capabilities: ['site.maps', 'site.map_publish'] }
    // The fake server with the checks given, and publishing that works.
    const openDraft = async (checks, me = PUBLISHER) => {
      const versions = [DRAFT, VERSION]
      serve(me, versions)
      const rest = globalThis.fetch.getMockImplementation()
      const sent = []
      globalThis.fetch.mockImplementation(async (url, options = {}) => {
        const ok = (data) => ({ ok: true, status: 200, json: async () => data })
        if (url.endsWith('/6/checks/')) return ok(checks)
        if (!url.endsWith('/6/publish/')) return rest(url, options)
        sent.push(JSON.parse(options.body))
        const v4 = { ...DRAFT, number: 4, status: 'published', is_current: true }
        versions.splice(0, 2, { ...DRAFT, id: 7, based_on: 6 }, v4, { ...VERSION, is_current: false })
        return ok(v4)
      })
      render(<App />)
      await openRow('Hospital')
      fireEvent.click(await row('Ground'))
      const draft = await screen.findByRole('button', { name: 'v4 · Draft' })
      expect(screen.queryByRole('button', { name: 'Publish' })).toBeNull()   // the published one is selected
      fireEvent.click(draft)
      await screen.findByText(/stays in use until/)
      return sent
    }
    const button = () => screen.getByRole('button', { name: 'Publish' })

    it('asks, with the warnings, then publishes and shows the published map', async () => {
      const sent = await openDraft({ ...CLEAR, findings: [{ level: 'warning', message: 'Node n1 is on an occupied cell.' }] })
      await waitFor(() => expect(button().disabled).toBe(false))
      fireEvent.click(button())
      const question = await screen.findByRole('dialog', { name: 'Publish v4?' })
      expect(question.textContent).toContain('The checks found 1 warning:')
      expect(within(question).getByText('Node n1 is on an occupied cell.')).toBeTruthy()
      fireEvent.click(within(question).getByRole('button', { name: 'Cancel' }))
      expect(screen.queryByRole('dialog')).toBeNull()
      expect(sent).toEqual([])
      fireEvent.click(button())
      fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Publish' }))
      expect(await screen.findByText(/The live map, v4/)).toBeTruthy()
      expect(sent).toEqual([{ reason: '', acknowledge_warnings: true }])
      expect(screen.getByRole('button', { name: 'v5 · Draft' })).toBeTruthy()
      expect(screen.queryByRole('button', { name: 'Publish' })).toBeNull()
    })

    it.each([
      ['an error', { ...CLEAR, findings: [{ level: 'error', message: 'The version has no robot scan.' }] }, /no robot scan/],
      ['zones this person changed', { ...CLEAR, zones_changed: true }, /someone else must publish it/],
    ])('is disabled, and says why, for %s', async (_, checks, why) => {
      await openDraft(checks)
      expect(await screen.findByText(why)).toBeTruthy()
      expect(button().disabled).toBe(true)
    })

    it('is not shown to someone who may not publish', async () => {
      await openDraft(CLEAR, { ...ME, capabilities: ['site.maps'] })
      expect(screen.queryByRole('button', { name: 'Publish' })).toBeNull()
    })
  })

  it('says so when a floor has no map', async () => {
    serve(ME, [])
    render(<App />)
    await openRow('Hospital')
    fireEvent.click(await row('Ground'))
    expect(await screen.findByText(/No map for this floor yet/)).toBeTruthy()
  })

  it('rings the station selected on its floor\'s map, and changes it', async () => {
    const sent = serve()
    render(<App />)
    await openRow('Hospital')
    await openRow('Ground')
    fireEvent.click(await row('Pharmacy'))
    expect(await screen.findByTestId('station-ring')).toBeTruthy()
    const form = screen.getByRole('form', { name: 'Station details' })
    expect(within(form).getByRole('button', { name: 'Save' }).disabled).toBe(true)
    fill(form, { 'x (m)': '4' })
    fireEvent.click(within(form).getByLabelText('Active'))
    fireEvent.click(within(form).getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Inactive')).toBeTruthy()
    expect(sent).toEqual([{ method: 'PATCH', url: '/api/site/stations/100/',
      data: { name: 'Pharmacy', kind: 'pickup', x_m: 4, y_m: 2, theta_rad: 0, is_active: false } }])
  })

  it('adds a site and a floor where they belong, and selects each; stations are not added in the tree', async () => {
    const sent = serve()
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: '+ Add site' }))
    let form = screen.getByRole('form', { name: 'New site' })
    fill(form, { Name: 'Clinic' })
    fireEvent.click(within(form).getByRole('button', { name: 'Add site' }))
    await waitFor(async () => expect((await row('Clinic')).getAttribute('aria-pressed')).toBe('true'))

    await openRow('Clinic')
    fireEvent.click(screen.getByRole('button', { name: '+ Add floor' }))
    form = screen.getByRole('form', { name: 'New floor' })
    fill(form, { Name: 'Basement', Level: '-1' })
    fireEvent.click(within(form).getByRole('button', { name: 'Add floor' }))
    await waitFor(async () => expect((await row('Basement')).getAttribute('aria-pressed')).toBe('true'))

    await openRow('Basement')
    expect(await screen.findByText('No stations yet.')).toBeTruthy()
    expect(screen.queryByRole('button', { name: '+ Add station' })).toBeNull()

    expect(sent.map(s => s.data)).toEqual([
      { name: 'Clinic', time_zone: 'Australia/Sydney' },
      { site: 501, name: 'Basement', level: -1 },
    ])
  })

  it('sets whether a blocked robot of the site sends a picture', async () => {
    const sent = serve()
    render(<App />)
    fireEvent.click(await row('Hospital'))
    const box = await screen.findByRole('checkbox', { name: /blocked or stuck sends a picture/ })
    expect(box.checked).toBe(false)
    fireEvent.click(box)
    await waitFor(() => expect(box.checked).toBe(true))
    expect(sent).toEqual([{ method: 'PATCH', url: '/api/site/sites/1/', data: { camera_on_blocked: true } }])
  })

  it('comes back to the rows left open and the station left selected', async () => {
    serve()
    const first = render(<App />)
    await openRow('Hospital')
    await openRow('Ground')
    fireEvent.click(await row('Pharmacy'))
    first.unmount()
    render(<App />)
    expect((await row('Pharmacy')).getAttribute('aria-pressed')).toBe('true')
    expect(await screen.findByTestId('station-ring')).toBeTruthy()
  })

  it('opens as usual when what was left selected is no longer there', async () => {
    localStorage.setItem('fms.sites.place', JSON.stringify({ open: { 'site-9': true, 'floor-99': true },
      selected: { kind: 'station', id: 999, floor: 99 } }))
    serve()
    render(<App />)
    await row('Hospital')
    expect(screen.getByText('Select a floor to see its map.')).toBeTruthy()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('makes the map wide enough for the label of a station at its edge', async () => {
    GRAPH.nodes.push({ key: 'n3', x_m: 20, y_m: 2, station: 'Sterile services' })
    serve()
    render(<App />)
    await openRow('Hospital')
    fireEvent.click(await row('Ground'))
    const map = await screen.findByRole('img', { name: 'Map of Ground' })
    GRAPH.nodes.pop()
    const [left, , width] = map.getAttribute('viewBox').split(' ').map(Number)
    const label = within(map).getAllByText('Sterile services').find(e => e.tagName === 'text')
    const end = Number(label.getAttribute('x')) + 16 * 0.6 * Number(label.getAttribute('font-size'))
    expect(left + width).toBeGreaterThan(end)
  })

  it('resizes the two sides by the divider, and keeps the width', async () => {
    serve()
    const first = render(<App />)
    const bar = () => screen.findByRole('separator', { name: 'Resize the list of sites' })
    fireEvent.mouseDown(await bar(), { clientX: 520 })
    fireEvent.mouseMove(window, { clientX: 400 })
    fireEvent.mouseUp(window)
    expect((await bar()).getAttribute('aria-valuenow')).toBe('400')
    first.unmount()
    render(<App />)
    expect((await bar()).getAttribute('aria-valuenow')).toBe('400')
    fireEvent.doubleClick(await bar())
    expect((await bar()).getAttribute('aria-valuenow')).toBe('520')
  })

  it('is read-only without the site.sites permission', async () => {
    serve({ ...ME, capabilities: [] })
    render(<App />)
    await openRow('Hospital')
    await openRow('Ground')
    fireEvent.click(await row('Pharmacy'))
    expect(screen.getByText(/changing it needs the Site admin function/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: /Add/ })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Save' })).toBeNull()
  })
})
