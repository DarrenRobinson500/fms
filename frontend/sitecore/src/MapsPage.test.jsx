import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'

const ME = { id: 1, display_name: 'Sam', apps: ['site'], capabilities: ['site.maps', 'site.map_publish'] }
const base = { floor: 10, resolution_m: 0.1, origin_x_m: 0, origin_y_m: 0, width_cells: 100, height_cells: 60,
  node_count: 2, edge_count: 1, zone_count: 0, reason: '', created_by: 'sam@fleet.test', updated_at: 't' }
const V1 = { ...base, id: 1, number: 1, status: 'published', is_current: false, published_by: 'sam@fleet.test' }
const V2 = { ...base, id: 2, number: 2, status: 'published', is_current: true, published_by: 'sam@fleet.test' }
const DRAFT = { ...base, id: 3, number: null, status: 'draft', is_current: false, published_by: null }
const GRAPH = {
  format: 'fleet-route-graph/1',
  nodes: [{ key: 'A', x_m: 1, y_m: 1, kind: 'station', station: 'Pharmacy' }, { key: 'B', x_m: 8, y_m: 1, kind: 'waypoint', station: null }],
  edges: [{ from: 'A', to: 'B', width_m: 1.2, max_speed_mps: 1, one_way: false }],
  zones: [],
}
const CHECKS = (warnings) => ({
  summary: { error: 0, warning: warnings.length, info: 0 },
  findings: warnings.map(message => ({ level: 'warning', code: 'edge_occupied', message, refs: { edges: ['A-B'] } })),
  zones_changed: false,
})

function serve({ me = ME, checks = CHECKS([]) } = {}) {
  const routes = {
    '/api/auth/me/': me,
    '/api/site/sites/': [{ id: 1, name: 'Hospital' }],
    '/api/site/floors/?site=1': [{ id: 10, site: 1, name: 'Ground', level: 0 }],
    '/api/map/versions/?floor=10': [DRAFT, V2, V1],
  }
  return vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options = {}) => {
    const json = (body, status = 200) => ({ ok: status < 400, status, json: async () => body, blob: async () => new Blob() })
    if (options.method === 'POST' || options.method === 'PUT') return json({ id: 3, ...DRAFT }, 200)
    if (url.endsWith('/graph/')) return json(GRAPH)
    if (url.endsWith('/checks/')) return json(checks)
    return json(routes[url] ?? [])
  })
}

const sent = (fetchMock, suffix) => fetchMock.mock.calls.find(([u, o]) => u.endsWith(suffix) && o?.method)

describe('maps', () => {
  beforeEach(() => {
    localStorage.clear()
    localStorage.setItem('fleet_token', 'tok')
    window.history.replaceState({}, '', '/site/maps')
  })
  afterEach(() => vi.restoreAllMocks())

  it('lists the floor\'s versions and opens the current one with its preview', async () => {
    serve()
    render(<App />)
    expect(await screen.findByText('Draft 3')).toBeTruthy()
    expect(screen.getByRole('cell', { name: 'Current' })).toBeTruthy()
    expect(await screen.findByRole('img', { name: 'Map v2' })).toBeTruthy()
    expect(await screen.findByText('0 error(s), 0 warning(s), 0 note(s)')).toBeTruthy()
    // A published version that is current cannot be rolled back to; v1 can.
    expect(screen.queryByRole('button', { name: /Roll back/ })).toBeNull()
  })

  it('publishes a draft only once its warnings are acknowledged', async () => {
    const fetchMock = serve({ checks: CHECKS(['Edge A-B crosses an occupied cell.']) })
    render(<App />)
    fireEvent.click(await screen.findByText('Draft 3'))
    const publish = await screen.findByRole('button', { name: 'Publish' })
    await screen.findByText(/Edge A-B crosses an occupied cell/)
    expect(publish.disabled).toBe(true)
    fireEvent.click(screen.getByLabelText(/I have read the 1 warning/))
    fireEvent.change(screen.getByLabelText('Reason for this change'), { target: { value: 'new corridor' } })
    fireEvent.click(publish)
    await waitFor(() => expect(sent(fetchMock, '/versions/3/publish/')).toBeTruthy())
    expect(JSON.parse(sent(fetchMock, '/versions/3/publish/')[1].body)).toEqual({ reason: 'new corridor', acknowledge_warnings: true })
  })

  it('rolls back to an earlier version with a reason', async () => {
    const fetchMock = serve()
    render(<App />)
    fireEvent.click(await screen.findByText('v1'))
    const button = await screen.findByRole('button', { name: 'Roll back to v1' })
    expect(button.disabled).toBe(true)
    fireEvent.change(screen.getByLabelText('Reason for this change'), { target: { value: 'v2 blocks the lift' } })
    fireEvent.click(button)
    await waitFor(() => expect(sent(fetchMock, '/floors/10/rollback/')).toBeTruthy())
    expect(JSON.parse(sent(fetchMock, '/floors/10/rollback/')[1].body)).toEqual({ version: 1, reason: 'v2 blocks the lift' })
  })

  it('uploads a ROS map as multipart', async () => {
    const fetchMock = serve()
    render(<App />)
    await screen.findByText('Draft 3')
    fireEvent.change(screen.getByLabelText('YAML file'), { target: { files: [new File(['resolution: 0.05'], 'f.yaml')] } })
    fireEvent.change(screen.getByLabelText('Image'), { target: { files: [new File(['P5'], 'f.pgm')] } })
    // Submitted directly: jsdom does not count files set this way as filling a required input.
    fireEvent.submit(screen.getByRole('button', { name: 'Upload' }).closest('form'))
    await waitFor(() => expect(fetchMock.mock.calls.some(([u, o]) => u === '/api/map/versions/' && o?.method === 'POST')).toBe(true))
    const [, options] = fetchMock.mock.calls.find(([u, o]) => u === '/api/map/versions/' && o?.method === 'POST')
    expect(options.body instanceof FormData).toBe(true)
    expect(options.headers['Content-Type']).toBeUndefined()
    expect(options.body.get('floor')).toBe('10')
  })

  it('is read-only without the map permissions', async () => {
    serve({ me: { ...ME, capabilities: [] } })
    render(<App />)
    expect(await screen.findByText(/changing them needs the Site admin function/)).toBeTruthy()
    await screen.findByText('Draft 3')
    expect(screen.queryByRole('button', { name: 'Upload' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'New draft from this' })).toBeNull()
  })
})
