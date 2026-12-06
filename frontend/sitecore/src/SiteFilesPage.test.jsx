import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'

// Monaco cannot run here: a text box stands in for it.
vi.mock('./components/monacoSetup', () => ({ setSchema: () => {} }))
vi.mock('@monaco-editor/react', () => ({
  default: ({ value, onChange }) => <textarea data-testid="yaml" value={value} onChange={e => onChange?.(e.target.value)} />,
}))

const ME = { id: 1, display_name: 'Sam', apps: ['site'], capabilities: ['site.sites', 'site.maps'] }
const FILE = 'site: Hospital\nfloors: []\n'
const PLAN = {
  errors: [], token: 'abc',
  actions: [
    { what: 'Site Hospital', do: 'unchanged', detail: '' },
    { what: 'Station Ward 4 on Ground', do: 'create', detail: 'dropoff at (8, 5)' },
    { what: 'Route graph of Ground', do: 'draft', detail: 'a new draft from map v1' },
    { what: 'Station Ward 3 on Ground', do: 'keep', detail: 'not in the file: kept (an import never deletes)' },
  ],
}

function serve({ me = ME, plan = PLAN } = {}) {
  return vi.spyOn(globalThis, 'fetch').mockImplementation(async (url) => {
    const json = (body, status = 200) => ({ ok: status < 400, status, json: async () => body })
    if (url === '/api/auth/me/') return json(me)
    if (url === '/api/site/sites/') return json([{ id: 1, name: 'Hospital' }])
    if (url === '/api/site/site-file/plan/') return json(plan)
    if (url === '/api/site/site-file/apply/') return json(PLAN)
    return json([])
  })
}

const sent = (fetchMock, url) => fetchMock.mock.calls.find(([u, o]) => u === url && o?.method === 'POST')

describe('site files', () => {
  beforeEach(() => {
    localStorage.clear()
    localStorage.setItem('fleet_token', 'tok')
    window.history.replaceState({}, '', '/site/site-files')
  })
  afterEach(() => vi.restoreAllMocks())

  it('plans an import, shows what would change, and applies that plan', async () => {
    const fetchMock = serve()
    render(<App />)
    fireEvent.change(await screen.findByTestId('yaml'), { target: { value: FILE } })
    fireEvent.click(screen.getByRole('button', { name: 'Plan' }))
    const plan = within(await screen.findByRole('table', { name: 'Plan' }))
    expect(plan.getByText('New draft map')).toBeTruthy()
    expect(plan.getByText('not in the file: kept (an import never deletes)')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Apply 2 change(s)' }))
    expect(await screen.findByText('Applied 2 change(s).')).toBeTruthy()
    expect(JSON.parse(sent(fetchMock, '/api/site/site-file/apply/')[1].body)).toEqual({ yaml: FILE, token: 'abc' })
  })

  it('lists problems and offers no apply', async () => {
    serve({ plan: { errors: ['Floor Ground, station 1: kind is one of charger, dropoff.'], actions: [], token: null } })
    render(<App />)
    fireEvent.change(await screen.findByTestId('yaml'), { target: { value: FILE } })
    fireEvent.click(screen.getByRole('button', { name: 'Plan' }))
    expect(await screen.findByText(/kind is one of/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: /Apply/ })).toBeNull()
  })

  it('a changed file needs a new plan', async () => {
    serve()
    render(<App />)
    fireEvent.change(await screen.findByTestId('yaml'), { target: { value: FILE } })
    fireEvent.click(screen.getByRole('button', { name: 'Plan' }))
    await screen.findByRole('table', { name: 'Plan' })
    fireEvent.change(await screen.findByTestId('yaml'), { target: { value: FILE + '# more' } })
    await waitFor(() => expect(screen.queryByRole('table', { name: 'Plan' })).toBeNull())
  })

  it('exports without site.sites, but does not import', async () => {
    serve({ me: { ...ME, capabilities: [] } })
    render(<App />)
    expect(await screen.findByRole('button', { name: 'Download site file' })).toBeTruthy()
    expect(screen.getByText('Importing a site file needs the Site admin function.')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Plan' })).toBeNull()
  })
})
