import { cleanup, act, configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { readGraph } from './graphText'

vi.mock('./components/monacoSetup', () => ({ setSchema: () => {} }))
vi.mock('@monaco-editor/react', () => ({
  default: ({ value, onChange }) => <textarea data-testid="yaml" value={value} onChange={e => onChange?.(e.target.value)} />,
}))

// jsdom has no pointer events: a mouse event carries what is used of one.
if (!window.PointerEvent) window.PointerEvent = class extends MouseEvent {}

configure({ asyncUtilTimeout: 4000 })   // the first page of a file is slow to appear on a busy machine

const ME = { id: 1, display_name: 'Sam', apps: ['site'], capabilities: ['site.maps', 'site.sites', 'site.map_publish'] }
const DRAFT = { id: 3, floor: 11, number: null, status: 'draft', is_current: false, width_cells: 0, height_cells: 0, resolution_m: null,
  origin_x_m: 0, origin_y_m: 0, node_count: 0, edge_count: 0, zone_count: 0, reason: '', updated_at: 't' }
const V1 = { ...DRAFT, id: 1, number: 1, status: 'published', is_current: true }
const STATION = { id: 1, floor: 11, name: 'Ward 3', kind: 'pickup', x_m: 8, y_m: 6, theta_rad: 0, is_active: true }
const TWO = 'nodes:\n  A: [2, 2]\n  B: [10, 2]\nedges:\n  - [A, B, 1.5]\nstations: []\n'

// A fake server that reads the YAML as the page does. Returns what was sent to change things.
function serve({ text = 'nodes:\n  {}\nedges: []\nstations: []\n', versions = [DRAFT] } = {}) {
  const sent = []
  let stations = [STATION]
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, { method = 'GET', body } = {}) => {
    const ok = (data, status = 200) => ({ ok: true, status, json: async () => data, blob: async () => new Blob() })
    const data = typeof body === 'string' ? JSON.parse(body) : body
    if (url.endsWith('/graph/yaml/check/')) return ok({ errors: [], warnings: [], graph: readGraph(data.yaml) })
    if (method !== 'GET') {
      sent.push({ method, url, data })
      if (url === '/api/site/stations/') {
        if (stations.some(s => s.name === data.name)) return { ok: false, status: 400, json: async () => ({ detail: 'That name is taken.' }) }
        stations = [...stations, { id: 50, is_active: true, ...data }]
        return ok(stations[stations.length - 1], 201)
      }
      if (url === '/api/site/stations/50/') {
        stations = stations.map(s => (s.id === 50 ? { ...s, ...data } : s))
        return ok(stations.find(s => s.id === 50))
      }
      if (url.endsWith('/graph/yaml/')) text = data.yaml
      else versions = [DRAFT, ...versions]
      return ok(DRAFT, 201)
    }
    if (url === '/api/auth/me/') return ok(ME)
    if (url === '/api/site/sites/') return ok([{ id: 1, name: 'Other' }, { id: 2, name: 'Hospital' }])
    if (url === '/api/site/floors/' || url === '/api/site/floors/?site=2') return ok([{ id: 10, site: 2, name: 'Ground', level: 0, station_count: 0 }, { id: 11, site: 2, name: 'First', level: 1, station_count: 1 }])
    if (url === '/api/site/stations/?floor=11') return ok(stations)
    if (url === '/api/map/versions/?floor=11') return ok(versions)
    if (url.endsWith('/graph/yaml/')) return ok({ yaml: text })
    if (url.endsWith('/graph/')) return ok(readGraph(text))
    if (url.endsWith('/checks/')) return ok({ summary: { error: 0, warning: 0, info: 0 }, findings: [] })
    return ok(url.endsWith('/plan/') ? { plan: null } : [])
  })
  return sent
}

// The Sites page with the floor First selected, Edit on and its YAML shown.
const open = async () => {
  localStorage.setItem('fms.sites.place', JSON.stringify({ open: { 'site-2': true }, selected: { kind: 'floor', id: 11 } }))
  window.history.replaceState({}, '', '/site/sites')
  render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: 'Edit' }))
  await screen.findByRole('group', { name: 'What a click does' })
  fireEvent.click(screen.getByRole('button', { name: 'YAML' }))
  await screen.findByTestId('yaml')
  await screen.findByText('Ward 3')
}
const map = () => screen.getByRole('img', { name: 'Map of First' })
// Screen places are 10 to the metre, y down from 0.
const at = (x, y) => ({ clientX: x * 10, clientY: -y * 10, button: 0 })
const press = (x, y) => fireEvent.pointerDown(map(), at(x, y))
const click = (x, y) => { press(x, y); fireEvent.pointerUp(map(), at(x, y)) }
const yaml = () => screen.getByTestId('yaml').value
const drawn = () => {
  const g = readGraph(yaml())
  return [g.nodes.map(n => `${n.key} ${n.x_m},${n.y_m}${n.station ? ` ${n.station}` : ''}`), g.edges.map(e => `${e.from}-${e.to} ${e.width_m}`)]
}

describe('drawing the route graph', () => {
  beforeEach(() => {
    localStorage.clear()
    localStorage.setItem('fleet_token', 'tok')
    SVGElement.prototype.getScreenCTM = () => ({ inverse: () => null })
    SVGElement.prototype.createSVGPoint = () => ({ x: 0, y: 0, matrixTransform() { return { x: this.x / 10, y: this.y / 10 } } })
  })
  afterEach(() => {
    cleanup()
    vi.restoreAllMocks()
    delete SVGElement.prototype.getScreenCTM
    delete SVGElement.prototype.createSVGPoint
  })

  it('places nodes joined in turn, at a station when one is clicked, and saves the YAML', async () => {
    const sent = serve()
    await open()
    expect(screen.getByRole('button', { name: 'Draw' }).getAttribute('aria-pressed')).toBe('true')   // nothing drawn yet
    click(2, 2)
    click(8, 2.05)      // nearly level: made level
    click(8.05, 6.05)   // the station
    click(8, 6)         // the same place again: the path ends
    fireEvent.change(screen.getByLabelText('Path width (m)'), { target: { value: '2' } })
    click(5, 2)         // on the path: a branch off it
    click(5, 8)
    expect(drawn()).toEqual([['N1 2,2', 'N2 8,2', 'N3 8,6 Ward 3', 'N4 5,2', 'N5 5,8'], ['N1-N4 1.2', 'N4-N2 1.2', 'N2-N3 1.2', 'N4-N5 2']])
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }))
    expect(drawn()[0]).toHaveLength(4)
    const text = yaml()
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(sent).toHaveLength(1))
    expect(sent).toEqual([{ method: 'PUT', url: '/api/map/versions/3/graph/yaml/', data: { yaml: text, reason: '' } }])
    await waitFor(() => expect(screen.getByRole('button', { name: 'Edit' }).getAttribute('aria-pressed')).toBe('false'))   // a save turns it off
    expect(readGraph(text).nodes).toHaveLength(4)
  })

  it('drags a node, and changes and deletes what is selected', async () => {
    serve({ text: TWO })
    await open()
    press(2, 2)
    fireEvent.pointerMove(map(), at(3, 5))
    fireEvent.pointerUp(map(), at(3, 5))
    expect(drawn()[0]).toEqual(['A 3,5', 'B 10,2'])
    const node = screen.getByRole('group', { name: 'Node A' })
    fireEvent.change(within(node).getByLabelText('Node'), { target: { value: 'B' } })
    fireEvent.blur(within(node).getByLabelText('Node'))
    expect(screen.getByRole('alert').textContent).toContain('already a node called B')
    fireEvent.change(within(node).getByLabelText('Node'), { target: { value: 'Lobby' } })
    fireEvent.blur(within(node).getByLabelText('Node'))
    fireEvent.change(screen.getByLabelText('Use an existing station'), { target: { value: 'Ward 3' } })
    expect(drawn()).toEqual([['Lobby 3,5 Ward 3', 'B 10,2'], ['Lobby-B 1.5']])

    click(6.5, 3.5)   // half way along the path
    const path = screen.getByRole('group', { name: 'Path Lobby to B' })
    fireEvent.click(within(path).getByRole('checkbox'))
    fireEvent.change(within(path).getByLabelText('Width (m)'), { target: { value: '2' } })
    fireEvent.blur(within(path).getByLabelText('Width (m)'))
    expect(yaml()).toContain('[Lobby, B, 2, {one_way: true}]')
    fireEvent.keyDown(window, { key: 'Delete' })
    expect(drawn()[1]).toEqual([])
    click(10, 2)
    fireEvent.click(screen.getByRole('button', { name: 'Delete node' }))
    expect(drawn()[0]).toEqual(['Lobby 3,5 Ward 3'])
  })

  it('undoes the latest node with Ctrl+Z and carries on from the one before, but not while typing', async () => {
    serve()
    await open()
    const undo = (target = document.body) => fireEvent.keyDown(target, { key: 'z', ctrlKey: true })
    click(2, 2)
    click(5, 2)
    click(5, 4)
    undo(screen.getByTestId('yaml'))
    undo(screen.getByLabelText('Path width (m)'))
    expect(drawn()[0]).toHaveLength(3)
    undo()
    expect(drawn()).toEqual([['N1 2,2', 'N2 5,2'], ['N1-N2 1.2']])
    click(7, 2)
    expect(drawn()).toEqual([['N1 2,2', 'N2 5,2', 'N3 7,2'], ['N1-N2 1.2', 'N2-N3 1.2']])
    for (let i = 0; i < 5; i++) undo()   // more than there is to undo
    expect(drawn()).toEqual([[], []])
    click(3, 3)
    expect(drawn()).toEqual([['N1 3,3'], []])
  })

  it('asks for a mistake in the YAML to be put right before drawing on it', async () => {
    serve({ text: TWO })
    await open()
    fireEvent.click(screen.getByRole('button', { name: 'Draw' }))
    fireEvent.change(screen.getByTestId('yaml'), { target: { value: 'nodes: [' } })
    click(5, 5)
    expect(screen.getByRole('alert').textContent).toContain('The YAML has a mistake')
    expect(yaml()).toBe('nodes: [')
    await act(async () => {})
  })

  const selectFloor = () => {
    localStorage.setItem('fms.sites.place', JSON.stringify({ open: { 'site-2': true }, selected: { kind: 'floor', id: 11 } }))
    window.history.replaceState({}, '', '/site/sites')
    render(<App />)
  }
  const openSites = async () => {
    selectFloor()
    const edit = await screen.findByRole('button', { name: 'Edit' })
    expect(screen.queryByRole('group', { name: 'What a click does' })).toBeNull()   // hidden until Edit is on
    expect(screen.queryByRole('button', { name: 'Save' })).toBeNull()
    fireEvent.click(edit)
    await screen.findByRole('group', { name: 'What a click does' })
  }
  const floorMap = () => screen.getByRole('img', { name: 'Map of First' })
  const clickFloor = (x, y) => { fireEvent.pointerDown(floorMap(), at(x, y)); fireEvent.pointerUp(floorMap(), at(x, y)) }

  it('draws and saves on the Sites page, and asks before another floor is opened over it', async () => {
    const sent = serve({ text: TWO })
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    await openSites()
    await screen.findByText('Saved')
    fireEvent.click(screen.getByRole('button', { name: 'Draw' }))
    clickFloor(4, 4)
    fireEvent.click(screen.getByRole('button', { name: /^Ground/ }))
    expect(confirm).toHaveBeenCalledOnce()
    expect(floorMap()).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Edit' }).getAttribute('aria-pressed')).toBe('false'))   // a save turns it off
    expect(screen.queryByText('Not saved')).toBeNull()
    expect(readGraph(sent[0].data.yaml).nodes.map(n => n.key)).toEqual(['A', 'B', 'N1'])
    fireEvent.click(screen.getByRole('button', { name: /^Ground/ }))
    expect(confirm).toHaveBeenCalledOnce()
    expect(await screen.findByText('No map for this floor yet.')).toBeTruthy()
  })

  it('keeps what is drawn when Edit is turned off, and says it is not saved', async () => {
    const sent = serve({ text: TWO })
    await openSites()
    await screen.findByText('Saved')
    fireEvent.click(screen.getByRole('button', { name: 'Draw' }))
    clickFloor(4, 4)
    fireEvent.click(screen.getByRole('button', { name: 'Edit' }))
    expect(screen.queryByRole('button', { name: 'Save' })).toBeNull()
    expect(screen.getByText('Not saved')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Publish' }).disabled).toBe(true)
    expect(screen.getByText('Save the drawing first.')).toBeTruthy()
    clickFloor(6, 6)   // draws nothing now
    fireEvent.click(screen.getByRole('button', { name: 'Edit' }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Save' }).disabled).toBe(false))
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Edit' }).getAttribute('aria-pressed')).toBe('false'))   // a save turns it off
    expect(readGraph(sent[0].data.yaml).nodes.map(n => n.key)).toEqual(['A', 'B', 'N1'])
  })

  it('converts a node to a station and back, and moves the station to a node moved since', async () => {
    const sent = serve({ text: TWO })
    await openSites()
    clickFloor(10, 2)
    fireEvent.click(await screen.findByRole('button', { name: 'Convert to station' }))
    const form = within(screen.getByRole('form', { name: 'Convert to station' }))
    expect(form.getByLabelText('Station name').value).toBe('B')
    expect(form.getByLabelText('Heading (rad)').value).toBe('0')   // arriving from A, to its left
    const convert = (name) => {
      fireEvent.change(form.getByLabelText('Station name'), { target: { value: name } })
      fireEvent.click(form.getByRole('button', { name: 'Convert' }))
    }
    fireEvent.change(form.getByLabelText('Kind'), { target: { value: 'charger' } })
    convert('Ward 3')
    expect((await form.findByRole('alert')).textContent).toContain('taken')
    convert('Charger 1')
    const back = await screen.findByRole('button', { name: 'Convert back to node' })
    expect(sent[1]).toEqual({ method: 'POST', url: '/api/site/stations/',
      data: { floor: 11, name: 'Charger 1', kind: 'charger', x_m: 10, y_m: 2, theta_rad: 0 } })
    expect(screen.queryByText(/from this node/)).toBeNull()

    fireEvent.pointerDown(floorMap(), at(10, 2))
    fireEvent.pointerMove(floorMap(), at(10, 5))
    fireEvent.pointerUp(floorMap(), at(10, 5))
    expect(await screen.findByText(/The station is 3.0 m from this node/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Move station here' }))
    await waitFor(() => expect(screen.queryByText(/from this node/)).toBeNull())
    expect(sent[2]).toEqual({ method: 'PATCH', url: '/api/site/stations/50/', data: { x_m: 10, y_m: 5 } })

    fireEvent.click(back.isConnected ? back : screen.getByRole('button', { name: 'Convert back to node' }))
    expect(screen.getByRole('button', { name: 'Convert to station' })).toBeTruthy()
    expect(screen.getByTestId('loose-Charger 1')).toBeTruthy()   // kept, on no node
    fireEvent.change(screen.getByLabelText('Use an existing station'), { target: { value: 'Charger 1' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(sent).toHaveLength(4))
    expect(readGraph(sent[3].data.yaml).nodes.find(n => n.key === 'B').station).toBe('Charger 1')
  })

  it('makes a draft of the published map when there is none, and asks before leaving a drawing not saved', async () => {
    const sent = serve({ versions: [V1], text: TWO })
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    selectFloor()
    expect(await screen.findByText(/The live map, v1/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Edit' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '+ Draft' }))
    expect(await screen.findByText(/The live map, v1, stays in use/)).toBeTruthy()
    expect(sent.map(s => s.url)).toEqual(['/api/map/versions/1/draft/'])
    expect(screen.queryByRole('button', { name: '+ Draft' })).toBeNull()
    const edit = await screen.findByRole('button', { name: 'Edit' })
    expect(edit.getAttribute('aria-pressed')).toBe('false')
    fireEvent.click(edit)
    fireEvent.click(await screen.findByRole('button', { name: 'Draw' }))
    clickFloor(4, 4)
    fireEvent.click(screen.getByRole('button', { name: 'v1 · Published' }))
    expect(confirm).toHaveBeenCalledOnce()
    expect(screen.getByRole('button', { name: 'v2 · Draft' }).getAttribute('aria-pressed')).toBe('true')
    confirm.mockReturnValue(true)
    fireEvent.click(screen.getByRole('button', { name: 'v1 · Published' }))
    await screen.findByText(/The live map, v1\./)
    fireEvent.click(screen.getByRole('button', { name: 'v2 · Draft' }))   // Edit was on when it was left
    await screen.findByText(/The live map, v1, stays in use/)
    expect(screen.getByRole('button', { name: 'Edit' }).getAttribute('aria-pressed')).toBe('false')
    expect(sent).toHaveLength(1)
  })
})
