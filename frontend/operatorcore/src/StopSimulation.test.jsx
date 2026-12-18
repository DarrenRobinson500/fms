import { cleanup, act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { posts, serve, useFakeSockets } from './testing'

const TESTER = { id: 1, display_name: 'Tess', apps: ['operator', 'site'], capabilities: ['site.simulations'] }
const OPERATOR = { id: 2, display_name: 'Olive', apps: ['operator'], capabilities: [] }
const FLOORS = [{ id: 8, name: 'Grid hall', site: 2, site_name: 'Sim charging', level: 0 }]
const RUN = { id: 16, scenario_name: 'charging', status: 'running', stop_requested: false, speed: 2, speed_changeable: true, elapsed_s: 330, duration_s: 3600, location: null }

function api({ me = TESTER, live = () => ({ run: RUN }), extra = {} } = {}) {
  return serve({
    'GET /api/auth/me/': me,
    'GET /api/site/floors/': FLOORS,
    'GET /api/sim/runs/live/': live,
    'GET /api/map/floors/8/current/': () => [{ detail: 'This floor has no map yet.' }, 404],
    ...extra,
  })
}

describe('stop simulation, on the operator map', () => {
  beforeEach(() => {
    localStorage.clear()
    localStorage.setItem('fleet_token', 'tok')
    useFakeSockets()
    window.history.replaceState({}, '', '/operator/map')
  })
  afterEach(() => {
    cleanup()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('stops the live run once asked to confirm, then says it is stopping', async () => {
    let stopped = false
    const fetchMock = api({
      live: () => ({ run: { ...RUN, stop_requested: stopped } }),
      extra: { 'POST /api/sim/runs/16/stop/': () => { stopped = true; return { ...RUN, stop_requested: true } } },
    })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: /Stop simulation/ }))
    expect(document.title).toBe('Map')
    expect(screen.getByText(/Stop the simulation \(run 16, charging\)\?/)).toBeTruthy()
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Yes' })) })
    expect(posts(fetchMock)).toEqual([['/api/sim/runs/16/stop/', {}]])
    expect(await screen.findByText('Stopping the simulation (run 16, charging)…')).toBeTruthy()
  })

  it('changes the speed of the live run', async () => {
    const fetchMock = api({
      extra: { 'POST /api/sim/runs/16/speed/': () => ({ ...RUN, speed: 20 }) },
    })
    render(<App />)
    const select = await screen.findByLabelText('Speed')
    expect(screen.getByText('5 min / 60 min')).toBeTruthy()
    expect(select.value).toBe('2')
    await act(async () => { fireEvent.change(select, { target: { value: '20' } }) })
    expect(posts(fetchMock)).toEqual([['/api/sim/runs/16/speed/', { speed: 20 }]])
    expect(screen.getByLabelText('Speed').value).toBe('20')
  })

  it('offers no speed where it cannot change, nor while the run is stopping', async () => {
    api({ live: () => ({ run: { ...RUN, speed: 1, speed_changeable: false } }) })
    const { unmount } = render(<App />)
    await screen.findByRole('button', { name: /Stop simulation/ })
    expect(screen.queryByLabelText('Speed')).toBeNull()
    unmount()
    vi.restoreAllMocks()
    api({ live: () => ({ run: { ...RUN, stop_requested: true } }) })
    render(<App />)
    await screen.findByText(/Stopping the simulation/)
    expect(screen.queryByLabelText('Speed')).toBeNull()
  })

  it('is not there with no live run, nor for someone who may not run simulations', async () => {
    api({ live: () => ({ run: null }) })
    const { unmount } = render(<App />)
    await screen.findByTestId('feed')
    await waitFor(() => expect(screen.queryByRole('button', { name: /Stop simulation/ })).toBeNull())
    unmount()
    vi.restoreAllMocks()
    api({ me: OPERATOR })
    render(<App />)
    await screen.findByTestId('feed')
    expect(screen.queryByRole('button', { name: /Stop simulation/ })).toBeNull()
    expect(screen.queryByLabelText('Speed')).toBeNull()
  })
})
