import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { useFakeSockets } from './testing'

describe('operator shell', () => {
  beforeEach(() => {
    localStorage.clear()
    useFakeSockets()
    window.history.replaceState({}, '', '/operator/')
  })
  afterEach(() => {
    cleanup()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('shows who is signed in, as the server says', async () => {
    localStorage.setItem('fleet_token', 'tok')
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue({
      ok: true, status: 200, json: async () => ({ id: 1, email: 'op@fleet.test', display_name: 'Olive Operator', apps: ['operator', 'site'] }),
    })
    render(<App />)
    expect((await screen.findByTestId('who')).textContent).toBe('Olive Operator')
    expect(fetchMock.mock.calls[0][0]).toBe('/api/auth/me/')
    expect(fetchMock.mock.calls[0][1].headers.Authorization).toBe('Token tok')
  })

  it('links to the other apps the person may open, and only those', async () => {
    localStorage.setItem('fleet_token', 'tok')
    vi.spyOn(globalThis, 'fetch').mockResolvedValue({
      ok: true, status: 200, json: async () => ({ id: 1, display_name: 'Sam', apps: ['operator', 'site'] }),
    })
    render(<App />)
    expect(await screen.findByText('Site setup')).toBeTruthy()
    expect(screen.queryByText('People')).toBeNull()
    expect(screen.getByRole('link', { name: 'Home' }).getAttribute('href')).toMatch(/\/auth\//)
  })

  it('tells someone without the operator app that their functions do not include it', async () => {
    localStorage.setItem('fleet_token', 'tok')
    vi.spyOn(globalThis, 'fetch').mockResolvedValue({
      ok: true, status: 200, json: async () => ({ id: 1, display_name: 'Pat', apps: ['people'] }),
    })
    render(<App />)
    expect((await screen.findByRole('alert')).textContent).toContain("don't include Operator")
  })

  it('sends someone not signed in to sign in, without asking the server', () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch')
    const original = window.location
    delete window.location
    window.location = { href: 'http://localhost:5278/operator/', search: '' }
    render(<App />)
    expect(window.location.href).toContain('/auth/?next=')
    expect(fetchMock).not.toHaveBeenCalled()
    window.location = original
  })
})
