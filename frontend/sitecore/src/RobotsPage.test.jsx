import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { REFRESH_MS } from './pages/RobotsPage'

const ME = { id: 1, display_name: 'Sam', apps: ['site'], capabilities: ['site.robots', 'operator.robot_status'] }
const LIVE_ON = { online: true, silent_for_s: 0.3, battery: 64, charging: false, x: 3.21, y: 5, map_id: 'floor-2-v1',
  operating_mode: 'AUTOMATIC', e_stop: 'NONE', errors: [] }
const robot = (live, status = 'active') => ({ id: 1, name: 'Tug 1', manufacturer: 'acme', serial: 'R1', model: 2,
  model_name: 'Tug', is_virtual: true, status, live })

function serve({ me = ME, robots = [robot(LIVE_ON)], unregistered = [] } = {}) {
  const state = { robots }
  const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options = {}) => {
    const json = (body, status = 200) => ({ ok: true, status, json: async () => body })
    if (options.method === 'POST') return json({ ...state.robots[0], status: 'maintenance' })
    if (url === '/api/auth/me/') return json(me)
    if (url === '/api/robot/robots/') return json(state.robots)
    if (url === '/api/robot/robots/unregistered/') return json(unregistered)
    if (url === '/api/robot/models/') return json([{ id: 2, name: 'Tug' }])
    return json([])
  })
  return { fetchMock, state }
}

describe('robots', () => {
  beforeEach(() => {
    localStorage.clear()
    localStorage.setItem('fleet_token', 'tok')
    window.history.replaceState({}, '', '/site/robots')
  })
  afterEach(() => {
    vi.useRealTimers()
    vi.restoreAllMocks()
  })

  it('shows each robot with what it is saying now', async () => {
    serve()
    render(<App />)
    expect(await screen.findByText('Online')).toBeTruthy()
    expect(screen.getByText('64%')).toBeTruthy()
    expect(screen.getByText('3.21, 5.00 (floor-2-v1)')).toBeTruthy()
    expect(screen.getByText('(virtual)')).toBeTruthy()
  })

  it('shows a robot offline once the server says so, without reloading the page', async () => {
    const { state } = serve()
    render(<App />)
    await screen.findByText('Online')
    vi.useFakeTimers({ shouldAdvanceTime: true })
    state.robots = [robot({ ...LIVE_ON, online: false, silent_for_s: 2.6, errors: [{ type: 'bumperContact', level: 'FATAL' }] })]
    await act(async () => { vi.advanceTimersByTime(REFRESH_MS) })
    await waitFor(() => expect(screen.getByText(/silent 2.6 s/)).toBeTruthy())
    expect(screen.getByText('bumperContact (fatal)')).toBeTruthy()
  })

  it('puts a robot into maintenance with a reason', async () => {
    const { fetchMock } = serve()
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Maintenance' }))
    fireEvent.change(screen.getByLabelText('Reason for Tug 1'), { target: { value: 'lamp change' } })
    fireEvent.click(screen.getByRole('button', { name: 'Start' }))
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => u === '/api/robot/robots/1/maintenance/')).toBe(true))
    const [, options] = fetchMock.mock.calls.find(([u]) => u === '/api/robot/robots/1/maintenance/')
    expect(JSON.parse(options.body)).toEqual({ maintenance: true, reason: 'lamp change' })
  })

  it('offers to register a robot that is talking but unknown', async () => {
    serve({ robots: [], unregistered: [{ key: 'acme/R7', last_seen: 1, topic: 'uagv/v2/acme/R7/state' }] })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Register' }))
    await waitFor(() => expect(screen.getByLabelText('Serial number').value).toBe('R7'))
    expect(screen.getByLabelText('Manufacturer').value).toBe('acme')
  })

  it('is read-only without the permissions', async () => {
    serve({ me: { ...ME, capabilities: [] } })
    render(<App />)
    await screen.findByText('Online')
    expect(screen.queryByRole('button', { name: 'Maintenance' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Register robot' })).toBeNull()
  })
})
