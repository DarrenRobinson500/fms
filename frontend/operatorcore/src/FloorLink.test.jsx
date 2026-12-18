import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { FLOOR_KEY } from './pages/MapPage'
import { serve, useFakeSockets } from './testing'

const OPERATOR = { id: 1, display_name: 'Olive', apps: ['operator'], capabilities: [] }
const FLOORS = [{ id: 7, name: 'Ground', site: 1, level: 0 }, { id: 8, name: 'Sim ward', site: 2, level: 0 }]

// Another app (the Scenarios page's Run) links to the map with ?floor=<id>.
const NO_MAP = () => [{ detail: 'This floor has no map yet.' }, 404]

describe('a link to the map with a floor', () => {
  beforeEach(() => {
    localStorage.clear()
    localStorage.setItem('fleet_token', 'tok')
    localStorage.setItem(FLOOR_KEY, '7')
    useFakeSockets()
  })
  afterEach(() => {
    cleanup()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('opens the map on that floor, remembers it, and takes it out of the address', async () => {
    serve({ 'GET /api/auth/me/': OPERATOR, 'GET /api/site/floors/': FLOORS, 'GET /api/map/floors/8/current/': NO_MAP })
    window.history.replaceState({}, '', '/operator/map?floor=8')
    render(<App />)
    await waitFor(() => expect(screen.getByLabelText(/floor/i).value).toBe('8'))
    expect(localStorage.getItem(FLOOR_KEY)).toBe('8')
    expect(window.location.search).toBe('')
  })
})
