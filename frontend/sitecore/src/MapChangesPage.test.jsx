import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'

const ME = { id: 1, display_name: 'Sam', apps: ['site'], capabilities: ['site.maps', 'site.map_publish'] }
const V1 = { id: 1, floor: 10, number: 1, status: 'published', is_current: true, resolution_m: 0.2, origin_x_m: 0,
  origin_y_m: 0, width_cells: 140, height_cells: 120, updated_at: 't' }
const GRAPH = {
  nodes: [{ key: 'G01', x_m: 6, y_m: 12, station: null }, { key: 'ST', x_m: 2, y_m: 8.5, station: 'Store' }],
  edges: [{ from: 'G01', to: 'ST', width_m: 1.2, one_way: false }], zones: [],
}
const SHELF = { id: 5, floor: 10, kind: 'obstacle', klass: 'static', status: 'proposed', x_m: 4, y_m: 10.25,
  radius_m: 0.5, edges: [['G01', 'ST', 0.1]], first_seen: '2027-01-15T08:10:00Z', last_seen: '2027-01-16T09:00:00Z',
  passes: 3, robots: ['MS01', 'MS02'], reason: '', published_number: null,
  evidence: [{ robot: 'MS01', started_at: '2027-01-15T08:10:00Z', sightings: 9, x_m: 4.01, y_m: 10.24, confidence: 0.8 }] }
const STALENESS = { max_unobserved_s: 604800, patrol_from_s: 453600, over_limit: 1,
  edges: [{ a: 'G01', b: 'ST', seen_at: null, age_s: 700000 }] }
const FINDINGS = [{ level: 'warning', message: 'Store cannot be reached from the rest of the graph.' }]

function serve({ me = ME } = {}) {
  return vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options = {}) => {
    const json = (body, status = 200) => ({ ok: status < 400, status, json: async () => body, blob: async () => new Blob() })
    if (url === '/api/auth/me/') return json(me)
    if (url === '/api/site/sites/') return json([{ id: 1, name: 'Hospital' }])
    if (url === '/api/site/floors/?site=1') return json([{ id: 10, site: 1, name: 'Ground', level: 0 }])
    if (url.startsWith('/api/map/changes/?')) return json([SHELF])
    if (url === '/api/map/changes/5/') return json(SHELF)
    if (url === '/api/map/changes/5/approve/') {
      const body = JSON.parse(options.body)
      if (!body.acknowledge_warnings) return json({ detail: 'The checks found 1 warning(s).', findings: FINDINGS }, 400)
      return json({ change: { ...SHELF, status: 'approved', published_number: 2 }, version: { id: 2 }, missions_rejected: [] })
    }
    if (url === '/api/map/changes/5/reject/') return json({ change: { ...SHELF, status: 'rejected' } })
    if (url === '/api/map/floors/10/current/') return json({ floor: 10, version: V1, sequence: 1 })
    if (url.endsWith('/graph/')) return json(GRAPH)
    if (url === '/api/map/floors/10/staleness/') return json(STALENESS)
    return json([])
  })
}

describe('map changes', () => {
  beforeEach(() => {
    localStorage.clear()
    localStorage.setItem('fleet_token', 'tok')
    window.history.replaceState({}, '', '/site/map-changes')
  })
  afterEach(() => vi.restoreAllMocks())

  it('shows a proposal with its evidence over the current map, and how stale the edges are', async () => {
    serve()
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: '5' }))
    expect(await screen.findByText('Map change 5')).toBeTruthy()
    expect(screen.getByTestId('change-overlay')).toBeTruthy()
    expect(screen.getByText('MS01')).toBeTruthy()
    expect(screen.getByText(/Seen on 3 pass\(es\) by MS01, MS02/)).toBeTruthy()
    expect(screen.getByText(/1 of 1 edge\(s\) unobserved for longer than 7.0 days/)).toBeTruthy()
  })

  it('approves only once the warnings have been read', async () => {
    const fetchMock = serve()
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: '5' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Approve into a new version' }))
    expect(await screen.findByText(FINDINGS[0].message)).toBeTruthy()
    fireEvent.click(screen.getByLabelText('I have read the warnings'))
    fireEvent.click(screen.getByRole('button', { name: 'Approve into a new version' }))
    expect(await screen.findByText(/In version v2/)).toBeTruthy()
    const calls = fetchMock.mock.calls.filter(([u]) => u === '/api/map/changes/5/approve/')
    expect(calls.map(([, o]) => JSON.parse(o.body).acknowledge_warnings)).toEqual([false, true])
  })

  it('offers no decisions without the permissions', async () => {
    serve({ me: { ...ME, capabilities: [] } })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: '5' }))
    await screen.findByText('Map change 5')
    expect(screen.queryByRole('button', { name: 'Approve into a new version' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Reject' })).toBeNull()
  })
})
