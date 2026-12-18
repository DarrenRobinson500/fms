import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { formatValue } from './pages/KpisPage'
import { posts, serve, useFakeSockets } from './testing'

const OPERATOR = { id: 1, display_name: 'Olive', apps: ['operator'], capabilities: [] }
const FLOORS = [{ id: 7, name: 'Ground', site: 1, site_name: 'North', level: 0 }]
const KPIS = [
  { name: 'transport_delivered', area: 'Transport', label: 'Deliveries', unit: 'count', snapshot: false },
  { name: 'transport_on_time_pct', area: 'Transport', label: 'On-time delivery', unit: '%', snapshot: false },
  { name: 'fleet_distance_km', area: 'Fleet', label: 'Distance driven', unit: 'km', snapshot: false },
  { name: 'map_proposals_open', area: 'Map', label: 'Proposals waiting', unit: 'count', snapshot: true },
]
const DAYS = [{ date: '2026-03-02', computed_at: '2026-03-03T00:15:00Z',
  values: { transport_delivered: 178, transport_on_time_pct: null, fleet_distance_km: 10.375, map_proposals_open: 2 },
  details: {} }]
const EVENTS = [
  { at: '2026-03-02T01:05:00Z', source: 'mission', kind: 'delivered', summary: 'Transport mission 4: in_transit to delivered', detail: {} },
  { at: '2026-03-02T01:04:00Z', source: 'robot', kind: 'error', summary: 'Tug 1: error bumperContact (FATAL)', detail: {} },
]

function api(extra = {}) {
  return serve({
    'GET /api/auth/me/': OPERATOR,
    'GET /api/site/floors/': FLOORS,
    'GET /api/fleet/status/': { stopped: [], alerts_open: 0, alerts_critical: 0 },
    'GET /api/telemetry/kpis/': { floor: 7, kpis: KPIS, days: DAYS },
    'GET /api/telemetry/exports/': [{ id: 1, date: '2026-03-02', status: 'exported', files: [{ rows: 40 }, { rows: 2 }], error: '' }],
    'GET /api/telemetry/events/': { events: EVENTS, next_before: '2026-03-02T01:04:00Z' },
    ...extra,
  })
}

const at = (path) => window.history.replaceState({}, '', `/operator${path}`)

describe('telemetry', () => {
  beforeEach(() => {
    localStorage.clear()
    localStorage.setItem('fleet_token', 'tok')
    useFakeSockets()
  })
  afterEach(() => {
    cleanup()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('shows a floor\'s KPIs by area and day, with the exports', async () => {
    const fetchMock = api()
    at('/kpis')
    render(<App />)
    const table = await screen.findByRole('table', { name: 'KPIs' })
    expect(within(table).getByText('Transport')).toBeTruthy()
    expect(within(table).getByText('178')).toBeTruthy()
    expect(within(table).getByText('10.38 km')).toBeTruthy()
    expect(within(table).getByText('–')).toBeTruthy()   // nothing to measure
    expect(screen.getByText(/files written \(Snowflake not set up\)/)).toBeTruthy()
    expect(screen.getByText(/42 rows/)).toBeTruthy()
    const asked = fetchMock.mock.calls.map(([u]) => u).find(u => u.startsWith('/api/telemetry/kpis/'))
    expect(asked).toMatch(/floor=7&from=\d{4}-\d\d-\d\d&to=\d{4}-\d\d-\d\d/)
  })

  it('works a day out again', async () => {
    const fetchMock = api({ 'POST /api/telemetry/kpis/compute/': { floor: 7, kpis: KPIS, days: DAYS } })
    at('/kpis')
    render(<App />)
    await screen.findByRole('table', { name: 'KPIs' })
    fireEvent.change(screen.getByLabelText('Day to work out'), { target: { value: '2026-03-02' } })
    fireEvent.click(screen.getByRole('button', { name: 'Work out again' }))
    await waitFor(() => expect(posts(fetchMock)).toEqual([['/api/telemetry/kpis/compute/', { floor: 7, date: '2026-03-02' }]]))
  })

  it('lists events newest first, by source, a page at a time', async () => {
    const fetchMock = api()
    at('/events')
    render(<App />)
    const list = await screen.findByRole('list', { name: 'Events' })
    expect(within(list).getByText('Tug 1: error bumperContact (FATAL)')).toBeTruthy()
    fireEvent.click(screen.getByLabelText('Traffic'))
    await waitFor(() => {
      const last = fetchMock.mock.calls.map(([u]) => u).filter(u => u.startsWith('/api/telemetry/events/')).pop()
      expect(decodeURIComponent(last)).toContain('source=mission,robot,map,audit')
    })
    fireEvent.click(screen.getByRole('button', { name: 'Older' }))
    await waitFor(() => {
      const last = fetchMock.mock.calls.map(([u]) => u).filter(u => u.startsWith('/api/telemetry/events/')).pop()
      expect(decodeURIComponent(last)).toContain('before=2026-03-02T01:04:00Z')
    })
  })

  it('formats each unit', () => {
    expect(formatValue(87.456, '%')).toBe('87.5%')
    expect(formatValue(68, 's')).toBe('68 s')
    expect(formatValue(300, 's')).toBe('5.0 min')
    expect(formatValue(null, '%')).toBe('–')
    expect(formatValue(15.992, 'h')).toBe('16.0 h')
  })
})
