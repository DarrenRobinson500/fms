import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'

const ME = { id: 1, display_name: 'Sam', apps: ['operator', 'site'], capabilities: ['site.sites'] }
const SITES = [{ id: 1, name: 'Hospital', time_zone: 'Australia/Sydney' }]
const FLOORS = [{ id: 10, site: 1, name: 'Ground', level: 0, station_count: 1 }]
const STATIONS = [{ id: 100, floor: 10, name: 'Pharmacy', kind: 'pickup', x_m: 1, y_m: 2, theta_rad: 0, is_active: true }]

// A fake server: answers by address, and records what was sent.
function serve(me = ME) {
  const routes = {
    '/api/auth/me/': me,
    '/api/site/sites/': SITES,
    '/api/site/floors/?site=1': FLOORS,
    '/api/site/stations/?floor=10': STATIONS,
  }
  return vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options = {}) => {
    if (options.method === 'POST') return { ok: true, status: 201, json: async () => ({ id: 101, ...JSON.parse(options.body) }) }
    return { ok: true, status: 200, json: async () => routes[url] ?? [] }
  })
}

// The page the hierarchy replaced (SiteHierarchyPage.test.jsx), kept at /sites-old.
describe('site setup, the old page', () => {
  beforeEach(() => {
    localStorage.clear()
    localStorage.setItem('fleet_token', 'tok')
    window.history.replaceState({}, '', '/site/sites-old')
  })
  afterEach(() => { cleanup(); vi.restoreAllMocks() })

  it('shows a site, its floors, and a floor\'s stations', async () => {
    serve()
    render(<App />)
    fireEvent.click(await screen.findByText('Ground (level 0) · 1 stations'))
    expect(await screen.findByText('Pharmacy')).toBeTruthy()
    expect(screen.getByText('Pharmacy').closest('tr').textContent).toContain('Pickup')
  })

  it('adds a station to the chosen floor', async () => {
    const fetchMock = serve()
    render(<App />)
    fireEvent.click(await screen.findByText('Ground (level 0) · 1 stations'))
    await screen.findByText('Pharmacy')
    const form = screen.getByRole('button', { name: 'Add station' }).closest('tr')
    const field = (label) => form.querySelector(`[aria-label="${label}"]`)
    fireEvent.change(field('Name'), { target: { value: 'Charger 1' } })
    fireEvent.change(field('Kind'), { target: { value: 'charger' } })
    fireEvent.change(field('x (m)'), { target: { value: '4.5' } })
    fireEvent.change(field('y (m)'), { target: { value: '-2' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add station' }))
    await waitFor(() => expect(fetchMock.mock.calls.some(([u, o]) => u === '/api/site/stations/' && o?.method === 'POST')).toBe(true))
    const [, options] = fetchMock.mock.calls.find(([u, o]) => u === '/api/site/stations/' && o?.method === 'POST')
    expect(JSON.parse(options.body)).toEqual({ floor: 10, name: 'Charger 1', kind: 'charger', x_m: 4.5, y_m: -2, theta_rad: 0 })
  })

  it('is read-only without the site.sites permission', async () => {
    serve({ ...ME, capabilities: [] })
    render(<App />)
    expect(await screen.findByText(/changing it needs the Site admin function/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Add site' })).toBeNull()
  })
})
