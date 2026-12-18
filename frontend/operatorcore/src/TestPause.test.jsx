import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { posts, serve, useFakeSockets } from './testing'

const TESTER = { id: 1, display_name: 'Tess', apps: ['operator'], capabilities: ['operator.fleet_stop', 'site.simulations'] }
const OPERATOR = { id: 2, display_name: 'Olive', apps: ['operator'], capabilities: ['operator.fleet_stop'] }

function api({ me = TESTER, pause = { available: true, paused: false, frozen_at: null }, extra = {} } = {}) {
  return serve({
    'GET /api/auth/me/': me,
    'GET /api/fleet/status/': { stopped: [], alerts_open: 0, alerts_critical: 0 },
    'GET /api/sim/pause/': () => pause,
    ...extra,
  })
}

describe('test pause', () => {
  beforeEach(() => {
    localStorage.clear()
    localStorage.setItem('fleet_token', 'tok')
    useFakeSockets()
    window.history.replaceState({}, '', '/operator/missions')
  })
  afterEach(() => {
    cleanup()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('pauses everything, then resumes', async () => {
    const fetchMock = api({ extra: {
      'POST /api/sim/pause/': (url, options) => {
        const paused = JSON.parse(options.body).paused
        return { available: true, paused, frozen_at: paused ? 1800000000 : null }
      },
    } })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: /Pause \(test\)/ }))
    expect((await screen.findByText(/Test pause: everything is frozen/))).toBeTruthy()
    fireEvent.click(await screen.findByRole('button', { name: /Resume \(test\)/ }))
    await screen.findByRole('button', { name: /Pause \(test\)/ })
    expect(screen.queryByText(/Test pause: everything is frozen/)).toBeNull()
    expect(posts(fetchMock)).toEqual([['/api/sim/pause/', { paused: true }], ['/api/sim/pause/', { paused: false }]])
  })

  it('is not there on a site, where the server does not offer it', async () => {
    api({ pause: { available: false, paused: false, frozen_at: null } })
    render(<App />)
    await screen.findByRole('button', { name: 'Stop fleet' })
    expect(screen.queryByRole('button', { name: /\(test\)/ })).toBeNull()
  })

  it('is not offered to someone who may not run simulations, but they are told it is paused', async () => {
    api({ me: OPERATOR, pause: { available: true, paused: true, frozen_at: 1800000000 } })
    render(<App />)
    expect(await screen.findByText(/Test pause: everything is frozen/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: /\(test\)/ })).toBeNull()
  })
})
