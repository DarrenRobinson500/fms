import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'

const ME = { id: 1, display_name: 'Sam', apps: ['site'], capabilities: ['site.simulations'] }
const SCENARIOS = { scenarios: [{ id: 1, name: 'twenty_robots', description: 'Twenty tugs on one ring.' },
  { id: 2, name: 'ward_b_day', source: 'site', runnable: true, version: 2, draft: 3, description: 'Ward B.' }],
  problems: { 'scenarios/broken.yaml': 'twenty_robots.yaml: duration_s: Field required' } }
const RUN = { id: 7, scenario_name: 'twenty_robots', mode: 'live', seed: 42, speed: 20, status: 'running',
  stop_requested: false, result: {}, location: { site: 'Sim twenty', floor: 'Ring hall', floor_id: 3 } }
const DONE = { ...RUN, id: 6, mode: 'headless', status: 'finished', location: null,
  result: { robots: 20, sim_seconds: 300, wall_seconds: 0.9, speed_achieved: 330, trace_sha256: '6b8f119e048ab9d7' } }
const CROSSING = { ...RUN, id: 8, scenario_name: 'crossing_paths', status: 'finished', speed: 10,
  location: { site: 'Sim crossing', floor: 'Grid hall', floor_id: 6 }, result: { robots: 6, sim_seconds: 3600 },
  summary: { robots: 6, sim_seconds: 3600, missions: 120, closed: 113, trips: 113, efficiency: 0.43, lost_s: 9180 } }
const REPORT = { ...CROSSING.summary, actual_s: 16200, empty_floor_s: 7020, wait_for_robot_s: 95.2, to_source_s: 61.4,
  paths: [{ source: 'West 3', destination: 'East 2', trips: 20, shortest_s: 37.0, average_s: 92.5, longest_s: 211.0,
    empty_floor_s: 36.6, lost_average_s: 55.9, lost_total_s: 1118, efficiency: 0.396 }] }

const FEWER = { ...CROSSING, id: 9, location: null, options: { robots: 3, rate: 0.5 }, on_draft: true,
  summary: { ...CROSSING.summary, robots: 3, missions: 60, closed: 60, efficiency: 0.81, lost_s: 1500 } }
const FEWER_REPORT = { ...REPORT, ...FEWER.summary, wait_for_robot_s: 40,
  paths: [{ ...REPORT.paths[0], average_s: 45.0, lost_average_s: 8.4 }] }

let cleared = false

function serve(me = ME) {
  cleared = false
  return vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options = {}) => {
    const json = (body, status = 200) => ({ ok: true, status, json: async () => body })
    if (url === '/api/auth/me/') return json(me)
    if (url === '/api/sim/scenarios/') return json(SCENARIOS)
    if (url === '/api/sim/runs/' && options.method === 'POST') return json(RUN, 201)
    if (url === '/api/sim/runs/' && options.method === 'DELETE') {
      cleared = true
      return json({ deleted: 1, kept: 1 })
    }
    if (url === '/api/sim/runs/' && cleared) return json([RUN])
    if (url === '/api/sim/runs/') return json([RUN, DONE, CROSSING, FEWER])
    if (url === '/api/sim/runs/8/report/') return json(REPORT)
    if (url === '/api/sim/runs/9/report/') return json(FEWER_REPORT)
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
    const running = (await screen.findByText('Sim twenty: Ring hall')).closest('tr')
    expect(within(running).queryByRole('button', { name: 'Delete' })).toBeNull()   // 7 is running
    const done = screen.getByText(/330×/).closest('tr')   // run 6
    fireEvent.click(within(done).getByRole('button', { name: 'Delete' }))
    fireEvent.click(within(done).getByRole('button', { name: 'No' }))
    expect(fetchMock.mock.calls.some(([, o]) => o?.method === 'DELETE')).toBe(false)
    fireEvent.click(within(done).getByRole('button', { name: 'Delete' }))
    expect(screen.getByText(/Delete run 6\?/)).toBeTruthy()
    fireEvent.click(within(done).getByRole('button', { name: 'Yes' }))
    await waitFor(() => expect(screen.queryByText(/330×/)).toBeNull())
    expect(fetchMock.mock.calls.find(([, o]) => o?.method === 'DELETE')[0]).toBe('/api/sim/runs/6/')
  })

  it('clears every run that has ended once asked to confirm', async () => {
    const fetchMock = serve()
    render(<App />)
    await screen.findByText(/330×/)
    fireEvent.click(screen.getByRole('button', { name: 'Clear all' }))
    fireEvent.click(screen.getByRole('button', { name: 'No' }))
    expect(fetchMock.mock.calls.some(([, o]) => o?.method === 'DELETE')).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: 'Clear all' }))
    expect(screen.getByText(/Delete every run that has ended\?/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Yes' }))
    await waitFor(() => expect(screen.queryByText(/330×/)).toBeNull())
    expect(screen.getByText('Sim twenty: Ring hall')).toBeTruthy()   // run 7, still running, stays
    expect(screen.queryByRole('button', { name: 'Clear all' })).toBeNull()   // nothing left to clear
    expect(fetchMock.mock.calls.find(([, o]) => o?.method === 'DELETE')[0]).toBe('/api/sim/runs/')
  })

  it('shows each run\'s robots, time, missions and efficiency, and its paths when chosen', async () => {
    serve()
    render(<App />)
    const row = (await screen.findByText('Sim crossing: Grid hall')).closest('tr')
    for (const text of ['6', '1:00:00', '113 / 120', '43%', '2:33:00']) expect(row.textContent).toContain(text)
    fireEvent.click(screen.getByRole('button', { name: '8' }))
    const report = await screen.findByTestId('run-report')
    await waitFor(() => expect(report.textContent).toContain('West 3'))
    for (const text of ['East 2', '20', '37.0 s', '92.5 s', '211.0 s', '36.6 s', '55.9 s', '18:38', '40%']) {
      expect(report.textContent).toContain(text)
    }
    expect(report.textContent).toMatch(/2:33:00 lost to congestion \(43% efficient\)/)
    fireEvent.click(screen.getByRole('button', { name: 'Close' }))
    expect(screen.queryByTestId('run-report')).toBeNull()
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

  it('runs the draft of a scenario made here when asked, and marks runs that used a draft', async () => {
    const fetchMock = serve()
    render(<App />)
    await screen.findByRole('option', { name: 'ward_b_day (made here, v2, draft v3)' })
    expect(screen.queryByLabelText('Version')).toBeNull()
    fireEvent.change(screen.getByLabelText('Scenario'), { target: { value: 'ward_b_day' } })
    fireEvent.change(screen.getByLabelText('Version'), { target: { value: 'draft' } })
    fireEvent.click(screen.getByRole('button', { name: 'Start run' }))
    await waitFor(() => expect(fetchMock.mock.calls.some(([u, o]) => u === '/api/sim/runs/' && o?.method === 'POST')).toBe(true))
    const [, options] = fetchMock.mock.calls.find(([u, o]) => u === '/api/sim/runs/' && o?.method === 'POST')
    expect(JSON.parse(options.body)).toEqual({ scenario: 'ward_b_day', version: 'draft', mode: 'live' })
    expect(screen.getAllByText('draft')).toHaveLength(1)
  })

  it('offers to stop a live run that is in the way', async () => {
    const fetchMock = serve()
    const inner = fetchMock.getMockImplementation()
    fetchMock.mockImplementation(async (url, options = {}) => {
      if (url === '/api/sim/runs/' && options.method === 'POST') return { ok: false, status: 409, json: async () => ({ detail: 'Run 7 (crossing_paths) is still going: only one live run at a time.', running: { id: 7, scenario_name: 'crossing_paths', stopping: false } }) }
      if (url === '/api/sim/runs/7/') return { ok: true, status: 200, json: async () => ({ id: 7, status: 'stopped' }) }
      return inner(url, options)
    })
    render(<App />)
    await screen.findByRole('option', { name: 'twenty_robots' })
    fireEvent.change(screen.getByLabelText('Scenario'), { target: { value: 'twenty_robots' } })
    fireEvent.click(screen.getByRole('button', { name: 'Start run' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Stop run 7' }))
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => u === '/api/sim/runs/7/stop/')).toBe(true))
    expect(await screen.findByText('Run 7 has ended: press Start run again.', {}, { timeout: 3000 })).toBeTruthy()
  })

  it('starts a run with fewer robots and another mission rate', async () => {
    const fetchMock = serve()
    render(<App />)
    await screen.findByRole('option', { name: 'twenty_robots' })
    fireEvent.change(screen.getByLabelText('Scenario'), { target: { value: 'twenty_robots' } })
    fireEvent.change(screen.getByLabelText('Robots'), { target: { value: '5' } })
    fireEvent.change(screen.getByLabelText('Mission rate'), { target: { value: '1.5' } })
    fireEvent.click(screen.getByRole('button', { name: 'Start run' }))
    await waitFor(() => expect(fetchMock.mock.calls.some(([u, o]) => u === '/api/sim/runs/' && o?.method === 'POST')).toBe(true))
    const [, options] = fetchMock.mock.calls.find(([u, o]) => u === '/api/sim/runs/' && o?.method === 'POST')
    expect(JSON.parse(options.body)).toEqual({ scenario: 'twenty_robots', mode: 'live', robots: 5, rate: 1.5 })
    expect(screen.getByText('3 robot(s), missions ×0.5')).toBeTruthy()
  })

  it('compares runs side by side, path by path', async () => {
    serve()
    render(<App />)
    fireEvent.click(await screen.findByLabelText('Compare run 8'))
    expect(screen.getByRole('button', { name: 'Compare 1 run(s)' }).disabled).toBe(true)
    fireEvent.click(screen.getByLabelText('Compare run 9'))
    fireEvent.click(screen.getByRole('button', { name: 'Compare 2 run(s)' }))
    const table = within(await screen.findByTestId('run-compare'))
    expect(await table.findByText('81%')).toBeTruthy()
    expect(table.getByText('43%')).toBeTruthy()
    expect(table.getByText('crossing_paths (3 robot(s), missions ×0.5)')).toBeTruthy()
    expect(table.getByText('West 3 → East 2')).toBeTruthy()
    expect(table.getByText('92.5 s (55.9 s lost)')).toBeTruthy()
    expect(table.getByText('45.0 s (8.4 s lost)')).toBeTruthy()
  })

  it('takes the duration in minutes and sends it in seconds', async () => {
    const fetchMock = serve()
    render(<App />)
    await screen.findByRole('option', { name: 'twenty_robots' })
    expect(screen.getByText('Duration (min)')).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Scenario'), { target: { value: 'twenty_robots' } })
    fireEvent.change(screen.getByLabelText('Duration'), { target: { value: '90' } })
    fireEvent.click(screen.getByRole('button', { name: 'Start run' }))
    await waitFor(() => expect(fetchMock.mock.calls.some(([u, o]) => u === '/api/sim/runs/' && o?.method === 'POST')).toBe(true))
    const [, options] = fetchMock.mock.calls.find(([u, o]) => u === '/api/sim/runs/' && o?.method === 'POST')
    expect(JSON.parse(options.body).duration_s).toBe(5400)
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
