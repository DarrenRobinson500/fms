import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'

const ME = { id: 1, display_name: 'Sam', apps: ['site'], capabilities: ['site.simulations'] }
const SCENARIOS = { scenarios: [{ id: 1, name: 'twenty_robots', description: 'Twenty tugs on one ring.' }],
  problems: { broken: 'twenty_robots.yaml: duration_s: Field required' } }
const RUN = { id: 7, scenario_name: 'twenty_robots', mode: 'live', seed: 42, speed: 20, status: 'running',
  stop_requested: false, result: {}, location: { site: 'Sim twenty', floor: 'Ring hall', floor_id: 3 } }
const DONE = { ...RUN, id: 6, mode: 'headless', status: 'finished', location: null,
  result: { robots: 20, sim_seconds: 300, wall_seconds: 0.9, speed_achieved: 330, trace_sha256: '6b8f119e048ab9d7' } }

function serve(me = ME) {
  return vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options = {}) => {
    const json = (body, status = 200) => ({ ok: true, status, json: async () => body })
    if (url === '/api/auth/me/') return json(me)
    if (url === '/api/sim/scenarios/') return json(SCENARIOS)
    if (url === '/api/sim/runs/' && options.method === 'POST') return json(RUN, 201)
    if (url === '/api/sim/runs/') return json([RUN, DONE])
    if (url.endsWith('/stop/')) return json({ ...RUN, stop_requested: true })
    if (options.method === 'DELETE') return { ok: true, status: 204, json: async () => ({}) }
    return json([])
  })
}

describe('simulator', () => {
  beforeEach(() => {
    localStorage.clear()
    localStorage.setItem('fleet_token', 'tok')
    window.history.replaceState({}, '', '/site/simulator')
  })
  afterEach(() => vi.restoreAllMocks())

  it('lists runs with their results and scenarios that cannot be used', async () => {
    serve()
    render(<App />)
    expect(await screen.findByText(/20 robots, 300 s simulated in 0.9 s \(330×\)/)).toBeTruthy()
    expect(screen.getByText(/broken.yaml cannot be used/)).toBeTruthy()
  })

  it('deletes a run that has ended once asked to confirm, but not one still running', async () => {
    const fetchMock = serve()
    render(<App />)
    await screen.findByText('Sim twenty: Ring hall')
    expect(screen.getAllByRole('button', { name: 'Delete' })).toHaveLength(1)   // run 6 only: 7 is running
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
    fireEvent.click(screen.getByRole('button', { name: 'No' }))
    expect(fetchMock.mock.calls.some(([, o]) => o?.method === 'DELETE')).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
    expect(screen.getByText(/Delete run 6\?/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Yes' }))
    await waitFor(() => expect(screen.queryByText(/330×/)).toBeNull())
    expect(fetchMock.mock.calls.find(([, o]) => o?.method === 'DELETE')[0]).toBe('/api/sim/runs/6/')
  })

  it('shows where each run is, as the operator map names the floor', async () => {
    serve()
    render(<App />)
    expect(await screen.findByText('Sim twenty: Ring hall')).toBeTruthy()
    expect(screen.getAllByRole('columnheader').map(h => h.textContent)).toContain('Location')
  })

  it('starts a run with only the values given', async () => {
    const fetchMock = serve()
    render(<App />)
    await screen.findByRole('option', { name: 'twenty_robots' })
    fireEvent.change(screen.getByLabelText('Scenario'), { target: { value: 'twenty_robots' } })
    fireEvent.change(screen.getByLabelText('Speed'), { target: { value: '20' } })
    fireEvent.click(screen.getByRole('button', { name: 'Start run' }))
    await waitFor(() => expect(fetchMock.mock.calls.some(([u, o]) => u === '/api/sim/runs/' && o?.method === 'POST')).toBe(true))
    const [, options] = fetchMock.mock.calls.find(([u, o]) => u === '/api/sim/runs/' && o?.method === 'POST')
    expect(JSON.parse(options.body)).toEqual({ scenario: 'twenty_robots', mode: 'live', speed: 20 })
  })

  it('stops a running run', async () => {
    const fetchMock = serve()
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Stop' }))
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => u === '/api/sim/runs/7/stop/')).toBe(true))
  })

  it('is read-only without site.simulations', async () => {
    serve({ ...ME, capabilities: [] })
    render(<App />)
    await screen.findByText(/20 robots/)
    expect(screen.queryByRole('button', { name: 'Start run' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull()
  })
})
