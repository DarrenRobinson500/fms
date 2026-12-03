import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'

const fill = () => {
  fireEvent.change(screen.getByLabelText('Email'), { target: { value: ' Op@Fleet.Test ' } })
  fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'secret' } })
  fireEvent.click(screen.getByRole('button', { name: 'Sign in' }))
}

describe('sign in', () => {
  beforeEach(() => {
    localStorage.clear()
    delete window.location
    window.location = { search: '', origin: 'http://localhost:5277', href: 'http://localhost:5277/auth/', assign: vi.fn() }
  })
  afterEach(() => vi.restoreAllMocks())

  it('signs in, keeps the token and goes to the operator screen', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue({
      ok: true, json: async () => ({ token: 'tok', user: { id: 1, email: 'op@fleet.test' } }),
    })
    render(<App />)
    fill()
    await waitFor(() => expect(window.location.assign).toHaveBeenCalled())
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ email: 'op@fleet.test', password: 'secret' })
    expect(localStorage.getItem('fleet_token')).toBe('tok')
    expect(window.location.assign.mock.calls[0][0]).toContain('/operator/')
  })

  it('shows why a sign-in was refused', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue({
      ok: false, json: async () => ({ non_field_errors: ['Invalid credentials.'] }),
    })
    render(<App />)
    fill()
    expect((await screen.findByRole('alert')).textContent).toBe('Invalid credentials.')
    expect(localStorage.getItem('fleet_token')).toBeNull()
  })

  it('does not follow a next address on another site', async () => {
    window.location.search = '?next=https://evil.example.com/'
    vi.spyOn(globalThis, 'fetch').mockResolvedValue({ ok: true, json: async () => ({ token: 't', user: {} }) })
    render(<App />)
    fill()
    await waitFor(() => expect(window.location.assign).toHaveBeenCalled())
    expect(window.location.assign.mock.calls[0][0]).not.toContain('evil')
  })
})
