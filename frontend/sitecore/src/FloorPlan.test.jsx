import { cleanup, configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'

vi.mock('./components/monacoSetup', () => ({ setSchema: () => {} }))
vi.mock('@monaco-editor/react', () => ({ default: ({ value }) => <textarea data-testid="yaml" value={value} readOnly /> }))

configure({ asyncUtilTimeout: 4000 })   // the first page of a file is slow to appear on a busy machine

const ME = { id: 1, display_name: 'Sam', apps: ['site'], capabilities: ['site.maps', 'site.sites'] }
const PLAN = { floor: 10, name: 'floor plan.png', sha256: 'abc', width_px: 1000, height_px: 500, m_per_px: null, x_m: null, y_m: null, theta_rad: null }
const ALIGNED = { ...PLAN, m_per_px: 0.01, x_m: 0, y_m: 5, theta_rad: 0 }
const STATION = (id, name, x_m, y_m) => ({ id, floor: 10, name, kind: 'pickup', x_m, y_m, theta_rad: 0, is_active: true })
const DRAFT = { id: 3, floor: 10, number: null, status: 'draft', is_current: false, width_cells: 0, height_cells: 0, resolution_m: null,
  origin_x_m: 0, origin_y_m: 0, node_count: 2, edge_count: 0, zone_count: 0, reason: '', updated_at: 't' }
const GRAPH = { nodes: [{ key: 'A', x_m: 1, y_m: 1, station: 'Pharmacy' }, { key: 'B', x_m: 9, y_m: 4, station: null }], edges: [], zones: [] }

// A fake server that keeps the floor's plan; returns what was sent to change things.
function serve({ plan = null, versions = [DRAFT], me = ME } = {}) {
  const sent = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, { method = 'GET', body } = {}) => {
    const ok = (data, status = 200) => ({ ok: true, status, json: async () => data, blob: async () => new Blob() })
    if (method !== 'GET') sent.push({ method, url, body: typeof body === 'string' ? JSON.parse(body) : body })
    if (url.endsWith('/plan/')) {
      if (method === 'PUT') plan = { ...PLAN }
      if (method === 'PATCH') plan = { ...plan, ...JSON.parse(body) }
      if (method === 'DELETE') { plan = null; return ok(null, 204) }
      return ok({ plan })
    }
    if (method !== 'GET') return ok(DRAFT, 201)
    if (url === '/api/auth/me/') return ok(me)
    if (url === '/api/site/sites/') return ok([{ id: 1, name: 'Hospital' }])
    if (url.startsWith('/api/site/floors/')) return ok([{ id: 10, site: 1, name: 'Ground', level: 0, station_count: 2 }])
    if (url === '/api/site/stations/?floor=10') return ok([STATION(1, 'Pharmacy', 1, 1), STATION(2, 'Ward 3', 8, 2)])
    if (url === '/api/map/versions/?floor=10') return ok(versions)
    if (url.endsWith('/graph/')) return ok(GRAPH)
    if (url.endsWith('/graph/yaml/')) return ok({ yaml: 'nodes: {}' })
    if (url.endsWith('/checks/')) return ok({ summary: { error: 0, warning: 0, info: 0 }, findings: [] })
    return ok([])
  })
  return sent
}
const file = (name) => ({ target: { files: [new File(['x'], name)] } })
const set = (label, value) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
// The Sites page with the floor Ground selected, as the browser would have kept it.
const openGround = () => {
  localStorage.setItem('fms.sites.place', JSON.stringify({ open: { 'site-1': true }, selected: { kind: 'floor', id: 10 } }))
  window.history.replaceState({}, '', '/site/sites')
  return render(<App />)
}
const openImageBox = async () => fireEvent.click(await screen.findByRole('button', { name: 'Floor image' }))

describe('floor plans', () => {
  beforeEach(() => {
    localStorage.clear()
    localStorage.setItem('fleet_token', 'tok')
    URL.createObjectURL = () => 'blob:picture'
    URL.revokeObjectURL = () => {}
  })
  afterEach(() => {
    cleanup()
    vi.restoreAllMocks()
    delete URL.createObjectURL
    delete URL.revokeObjectURL
  })

  it('takes a picture, works out its height from the width typed, and shows it behind the map', async () => {
    const sent = serve()
    openGround()
    await openImageBox()
    fireEvent.change(await screen.findByLabelText('Floor plan picture'), file('floor plan.png'))
    await screen.findByLabelText('Width (m)')
    const save = screen.getByRole('button', { name: 'Save' })
    expect(save.disabled).toBe(true)
    set('Width (m)', '10')
    expect(screen.getByLabelText('Height (m)').value).toBe('5')
    set('Height (m)', '8')   // or the other way round
    expect(screen.getByLabelText('Width (m)').value).toBe('16')
    set('Height (m)', '')
    expect(save.disabled).toBe(true)
    set('Width (m)', '10')
    expect(await screen.findByTestId('loose-Ward 3')).toBeTruthy()   // drawn with the stations before it is saved
    fireEvent.click(save)
    expect(await screen.findByRole('img', { name: 'Map of Ground' })).toBeTruthy()
    expect((await screen.findByTestId('floor-plan')).getAttribute('href')).toBe('blob:picture')
    expect(screen.queryByTestId('loose-Pharmacy')).toBeNull()   // on the route graph already
    expect(sent.find(s => s.method === 'PATCH').body).toEqual({ m_per_px: 0.01, x_m: 0, y_m: 5, theta_rad: 0 })
  })

  it('straightens a plan that was saved at an angle, and moves its corner', async () => {
    const sent = serve({ plan: { ...ALIGNED, theta_rad: 0.3 } })
    openGround()
    fireEvent.click(await screen.findByRole('button', { name: 'Change the image\'s size' }))
    expect(screen.getByLabelText('Width (m)').value).toBe('10')
    set('Corner x (m)', '-2')
    set('Corner y (m)', '1')
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(sent[0]?.body).toEqual({ m_per_px: 0.01, x_m: -2, y_m: 6, theta_rad: 0 }))
  })

  it('removes the plan only when asked twice', async () => {
    const sent = serve({ plan: ALIGNED })
    openGround()
    await screen.findByTestId('floor-plan')
    await openImageBox()
    fireEvent.click(screen.getByRole('button', { name: 'Remove' }))
    expect(sent).toEqual([])
    fireEvent.click(screen.getByRole('button', { name: 'Remove the plan' }))
    await waitFor(() => expect(screen.queryByTestId('floor-plan')).toBeNull())
    expect(sent[0].method).toBe('DELETE')
    expect(screen.getByRole('img', { name: 'Map of Ground' })).toBeTruthy()   // the map is still there
  })

  it('shows the plan on the Sites page under the floor selected, and not to change without site.maps', async () => {
    serve({ plan: ALIGNED, me: { ...ME, capabilities: [] } })
    window.history.replaceState({}, '', '/site/sites')
    const { unmount } = render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Open Hospital' }))
    fireEvent.click(await screen.findByRole('button', { name: /^Ground/ }))
    expect(await screen.findByTestId('floor-plan')).toBeTruthy()
    expect(await screen.findByTestId('loose-Ward 3')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Floor image' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Change the image\'s size' })).toBeNull()
    unmount()
  })

  it('adds a floor image on the Sites page to a floor with no map, and gives it its size there', async () => {
    const sent = serve({ versions: [] })
    window.history.replaceState({}, '', '/site/sites')
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Open Hospital' }))
    fireEvent.click(await screen.findByRole('button', { name: /^Ground/ }))
    expect(await screen.findByRole('button', { name: 'Add floor image' })).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Floor image'), file('floor plan.png'))
    expect(await screen.findByLabelText('Corner x (m)')).toBeTruthy()
    set('Width (m)', '20')
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByTestId('floor-plan')).toBeTruthy()
    expect(await screen.findByText(/Floor plan only: this floor has no map yet/)).toBeTruthy()
    expect(sent.map(s => s.method)).toEqual(['PUT', 'PATCH'])
  })

  it('does not offer to add a floor image without site.maps', async () => {
    serve({ versions: [], me: { ...ME, capabilities: ['site.sites'] } })
    window.history.replaceState({}, '', '/site/sites')
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Open Hospital' }))
    fireEvent.click(await screen.findByRole('button', { name: /^Ground/ }))
    expect(await screen.findByText('No map for this floor yet.')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Add floor image' })).toBeNull()
  })

  it('starts a draft without a scan, and reloads the map into that draft later', async () => {
    let sent = serve({ versions: [], plan: ALIGNED })
    const { unmount } = openGround()
    fireEvent.click(await screen.findByRole('button', { name: '+ Draft' }))
    await waitFor(() => expect(sent[0]).toEqual({ method: 'POST', url: '/api/map/versions/', body: { floor: 10, without_scan: true, reason: '' } }))
    unmount()
    vi.mocked(globalThis.fetch).mockRestore()
    sent = serve()
    openGround()
    fireEvent.click(await screen.findByRole('button', { name: 'Edit' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Reload map' }))
    expect((await screen.findByLabelText(/Put it in Draft 3/)).checked).toBe(true)
    fireEvent.change(screen.getByLabelText('YAML file'), file('f.yaml'))
    fireEvent.change(screen.getByLabelText('Image'), file('f.pgm'))
    const upload = within(screen.getByLabelText('YAML file').closest('form')).getByRole('button', { name: 'Upload' })
    fireEvent.submit(upload.closest('form'))
    await waitFor(() => expect(sent[0]).toMatchObject({ method: 'PUT', url: '/api/map/versions/3/grid/' }))
  })
})
