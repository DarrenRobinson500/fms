import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'

const ADMIN = { id: 1, display_name: 'Ada', apps: ['people', 'site'], capabilities: ['people.users'], is_admin: true }
const MANAGER = { ...ADMIN, display_name: 'Max', is_admin: false }
const REGISTRY = {
  apps: [{ key: 'operator', label: 'Operator' }, { key: 'site', label: 'Site setup' }, { key: 'people', label: 'People' }],
  capabilities: [{ key: 'site.sites', app: 'site', label: 'Sites, floors and stations' }],
  roles: [{ key: 'staff', label: 'Staff' }, { key: 'admin', label: 'Admin' }],
  sites: [{ id: 1, name: 'North', floors: [{ id: 10, name: 'Ground' }, { id: 11, name: 'First' }] },
    { id: 2, name: 'South', floors: [{ id: 20, name: 'Ground' }] }],
}
const FUNCTIONS = [{ id: 5, code: 'OPERATOR', name: 'Fleet operator', description: '', is_active: true, parent: null,
  app_access: ['operator'], capabilities: [], holders: 1 }]
const PEOPLE = [{ id: 2, email: 'olive@fleet.test', first_name: 'Olive', last_name: '', role: 'staff', functions: [5],
  is_active: true, must_change_password: false, sites: [], floors: [] },
  { id: 4, email: 'sam@fleet.test', first_name: 'Sam', last_name: '', role: 'staff', functions: [5],
    is_active: true, must_change_password: false, sites: [1], floors: [20] }]
const AUDIT = { count: 1, next: null, previous: null, results: [{ id: 9, at: '2026-12-04T01:00:00Z', user: { email: 'ada@fleet.test' },
  action: 'update', object_type: 'site.station', object_id: '3', object_repr: 'Pharmacy', before: { name: 'A' }, after: { name: 'B' }, reason: '' }] }

function serve(me) {
  const routes = {
    '/api/auth/me/': me, '/api/core/registry/': REGISTRY, '/api/core/functions/': FUNCTIONS,
    '/api/core/users/': PEOPLE, '/api/core/audit/?page=1': AUDIT,
  }
  return vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options = {}) => {
    if (options.method) return { ok: true, status: 200, json: async () => ({ id: 3, ...JSON.parse(options.body || '{}') }) }
    return { ok: true, status: 200, json: async () => routes[url] }
  })
}

describe('people', () => {
  beforeEach(() => {
    localStorage.clear()
    localStorage.setItem('fleet_token', 'tok')
  })
  afterEach(() => { cleanup(); vi.restoreAllMocks() })

  it('lists people with their functions', async () => {
    window.history.replaceState({}, '', '/coreadmin/people')
    serve(ADMIN)
    render(<App />)
    expect(await screen.findByText('olive@fleet.test')).toBeTruthy()
    expect(screen.getAllByRole('cell', { name: 'Fleet operator' }).length).toBe(2)
    expect(screen.getByRole('cell', { name: 'Everywhere' })).toBeTruthy()
    expect(screen.getByRole('cell', { name: 'North, South / Ground' })).toBeTruthy()
  })

  it('sets where a person works: a whole site covers its floors', async () => {
    window.history.replaceState({}, '', '/coreadmin/people')
    const fetchMock = serve(ADMIN)
    render(<App />)
    await screen.findByText('olive@fleet.test')
    fireEvent.click(screen.getAllByRole('button', { name: 'Edit' })[0])
    const row = screen.getByRole('button', { name: 'Save' }).closest('tr')
    fireEvent.click(within(row).getByLabelText('North / First'))
    fireEvent.click(within(row).getByLabelText('South / Ground'))
    fireEvent.click(within(row).getByLabelText('North (all floors)'))   // covers North / First, which is dropped
    fireEvent.click(within(row).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(fetchMock.mock.calls.some(([, o]) => o?.method === 'PATCH')).toBe(true))
    const [url, options] = fetchMock.mock.calls.find(([, o]) => o?.method === 'PATCH')
    expect(url).toBe('/api/core/users/2/')
    expect(JSON.parse(options.body)).toMatchObject({ sites: [1], floors: [20] })
  })

  it('adds a person with a first password and functions', async () => {
    window.history.replaceState({}, '', '/coreadmin/people')
    const fetchMock = serve(ADMIN)
    render(<App />)
    await screen.findByText('olive@fleet.test')
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'new@fleet.test' } })
    fireEvent.change(screen.getByLabelText('First password'), { target: { value: 'first-pass-123' } })
    fireEvent.click(screen.getAllByLabelText('Fleet operator')[0])
    fireEvent.click(screen.getByRole('button', { name: 'Add person' }))
    await waitFor(() => expect(fetchMock.mock.calls.some(([, o]) => o?.method === 'POST')).toBe(true))
    const [url, options] = fetchMock.mock.calls.find(([, o]) => o?.method === 'POST')
    expect(url).toBe('/api/core/users/')
    expect(JSON.parse(options.body)).toMatchObject({ email: 'new@fleet.test', password: 'first-pass-123', functions: [5] })
  })

  it('lets an administrator change what a function may do', async () => {
    window.history.replaceState({}, '', '/coreadmin/functions')
    const fetchMock = serve(ADMIN)
    render(<App />)
    fireEvent.click(await screen.findByLabelText('Sites, floors and stations'))
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(fetchMock.mock.calls.some(([, o]) => o?.method === 'PATCH')).toBe(true))
    const [url, options] = fetchMock.mock.calls.find(([, o]) => o?.method === 'PATCH')
    expect(url).toBe('/api/core/functions/5/')
    expect(JSON.parse(options.body).capabilities).toEqual(['site.sites'])
  })

  it('shows a manager the authority but does not let them change it', async () => {
    window.history.replaceState({}, '', '/coreadmin/functions')
    serve(MANAGER)
    render(<App />)
    expect((await screen.findByLabelText('Sites, floors and stations')).disabled).toBe(true)
    expect(screen.getByText(/Only an administrator can change/)).toBeTruthy()
    expect(screen.queryByText('Audit log')).toBeNull()
  })

  it('shows the audit log to an administrator', async () => {
    window.history.replaceState({}, '', '/coreadmin/audit')
    serve(ADMIN)
    render(<App />)
    expect(await screen.findByText('1 changes')).toBeTruthy()
    expect(screen.getByText('ada@fleet.test')).toBeTruthy()
  })
})
