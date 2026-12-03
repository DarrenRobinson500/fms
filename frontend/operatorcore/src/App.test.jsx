import { render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'

describe('operator shell', () => {
  beforeEach(() => {
    localStorage.clear()
    window.history.replaceState({}, '', '/operator/')
  })
  afterEach(() => vi.restoreAllMocks())

  it('shows who is signed in, as the server says', async () => {
    localStorage.setItem('fleet_token', 'tok')
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue({
      ok: true, status: 200, json: async () => ({ id: 1, email: 'op@fleet.test', display_name: 'Olive Operator' }),
    })
    render(<App />)
    expect((await screen.findByTestId('who')).textContent).toBe('Olive Operator')
    expect(fetchMock.mock.calls[0][0]).toBe('/api/auth/me/')
    expect(fetchMock.mock.calls[0][1].headers.Authorization).toBe('Token tok')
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
