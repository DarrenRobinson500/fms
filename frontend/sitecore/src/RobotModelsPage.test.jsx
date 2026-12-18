import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'

// Monaco cannot run here: a text box stands in for it.
vi.mock('./components/monacoSetup', () => ({ setSchema: () => {} }))
vi.mock('@monaco-editor/react', () => ({
  default: ({ value, onChange, options }) => (
    <textarea data-testid="yaml" value={value} readOnly={options?.readOnly} onChange={e => onChange?.(e.target.value)} />
  ),
}))

const ME = { id: 1, display_name: 'Sam', apps: ['site'], capabilities: ['site.robot_models'] }
const ROW = { id: 2, key: 'ward_tug', name: 'Ward tug', footprint_length_m: 1, footprint_width_m: 0.6, min_run_width_m: 0.9,
  max_speed_mps: 1.2, payload_kg: 100, compartments: 1, capabilities: ['transport'], battery_capacity_wh: 1200,
  charge_opportunistic_pct: 60, charge_must_pct: 25, charge_critical_pct: 15, charge_reserve_pct: 15 }
const DOC = { name: 'ward_tug', kind: 'robot_model', source: 'site', description: 'Ward tug', version: 1, draft: 2 }
const LIB = { name: 'tug', kind: 'robot_model', source: 'library', description: 'Sim tug', version: null, draft: null }
const NEW = { name: 'quick_tug', kind: 'robot_model', source: 'site', description: 'Quick tug', version: null, draft: 1 }
const DETAIL = { ...DOC, yaml: 'name: Ward tug\n', draft_yaml: 'name: Ward tug\n', draft_sha256: 'sha-loaded', versions: [
  { number: 2, status: 'draft' }, { number: 1, status: 'published', published_by_name: 'Sam', reason: 'first' }] }

function serve() {
  return vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options = {}) => {
    const json = (body, status = 200) => ({ ok: status < 400, status, json: async () => body })
    if (url === '/api/auth/me/') return json(ME)
    if (url === '/api/robot/models/') return json([ROW, { ...ROW, id: 3, key: 'tug', name: 'Sim tug' }])
    if (url === '/api/sim/robot-models/' && options.method === 'POST') return json({ ...NEW, versions: [] }, 201)
    if (url === '/api/sim/robot-models/') return json({ scenarios: [DOC, LIB, NEW], problems: {} })
    if (url === '/api/sim/robot-models/check/') return json({ errors: [], warnings: [] })
    if (url === '/api/sim/robot-models/ward_tug/') return json(DETAIL)
    if (url === '/api/sim/robot-models/ward_tug/draft/') return json({ draft: 2, draft_sha256: 'sha-saved' })
    if (url === '/api/sim/robot-models/ward_tug/publish/') return json({ version: { number: 2 }, scenario: DETAIL })
    if (url === '/api/sim/robot-models/ward_tug/charge/') return json({ version: { number: 2 }, scenario: DETAIL })
    if (url === '/api/sim/robot-models/quick_tug/') return json({ ...NEW, draft_yaml: 'name: Quick tug\n', versions: [] })
    return json({})
  })
}

const sent = (fetchMock, method, path) => fetchMock.mock.calls.filter(([u, o]) => o?.method === method && (!path || u === path))
  .map(([url, o]) => [url, JSON.parse(o.body)])

describe('robot models', () => {
  beforeEach(() => {
    localStorage.clear()
    localStorage.setItem('fleet_token', 'tok')
    window.history.replaceState({}, '', '/site/robot-models')
  })
  afterEach(() => { cleanup(); vi.restoreAllMocks() })

  it('lists every model by key, with its battery and charge levels, and the drafts never published', async () => {
    serve()
    render(<App />)
    expect(await screen.findAllByText('1200 Wh')).toHaveLength(2)
    expect(screen.getAllByText('60 / 25 / 15% (reserve 15%)')).toHaveLength(2)
    expect(screen.getByText('ward_tug')).toBeTruthy()
    expect(screen.getByText(/Quick tug: not published yet/)).toBeTruthy()
    // Charge levels are a quick change of the site's own models; the library's are changed in the repository.
    expect(screen.getAllByRole('button', { name: 'Charge levels' })).toHaveLength(1)
  })

  it('publishes new charge levels as a version, with a reason', async () => {
    const fetchMock = serve()
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Charge levels' }))
    fireEvent.change(screen.getByLabelText('Ward tug: Charge when idle below (%)'), { target: { value: '50' } })
    fireEvent.change(screen.getByLabelText('Ward tug: reason for the new levels'), { target: { value: 'longer shifts' } })
    fireEvent.click(screen.getByRole('button', { name: 'Publish levels' }))
    await waitFor(() => expect(sent(fetchMock, 'POST', '/api/sim/robot-models/ward_tug/charge/')).toEqual([[
      '/api/sim/robot-models/ward_tug/charge/', { reason: 'longer shifts', charge: {
        opportunistic_pct: 50, must_pct: 25, critical_pct: 15, reserve_pct: 15 } }]]))
  })

  it('opens a model: its versions, its YAML typed into and saved, and Publish with a reason', async () => {
    const fetchMock = serve()
    render(<App />)
    fireEvent.click(await screen.findByText('ward_tug'))
    const editor = await screen.findByRole('region', { name: 'Robot model ward_tug' })
    const versions = within(editor).getByRole('group', { name: 'Robot model versions' })
    expect(within(versions).getByRole('button', { name: 'v1 · Published' })).toBeTruthy()
    expect(within(versions).getByRole('button', { name: 'v2 · Draft' }).getAttribute('aria-pressed')).toBe('true')
    const box = await within(editor).findByTestId('yaml')
    expect(box.value).toBe('name: Ward tug\n')
    fireEvent.change(box, { target: { value: 'name: Ward tug\nmax_speed_mps: 1\n' } })
    await waitFor(() => expect(sent(fetchMock, 'PUT')).toEqual([['/api/sim/robot-models/ward_tug/draft/',
      { yaml: 'name: Ward tug\nmax_speed_mps: 1\n', base: 'sha-loaded' }]]), { timeout: 2500 })
    fireEvent.click(within(editor).getByRole('button', { name: 'Publish' }))
    fireEvent.change(screen.getByLabelText('Reason for publishing'), { target: { value: 'slower in wards' } })
    fireEvent.click(screen.getByRole('button', { name: 'Publish v2' }))
    await waitFor(() => expect(sent(fetchMock, 'POST', '/api/sim/robot-models/ward_tug/publish/')).toEqual([[
      '/api/sim/robot-models/ward_tug/publish/', { yaml: 'name: Ward tug\nmax_speed_mps: 1\n', reason: 'slower in wards' }]]))
    expect(window.location.search).toBe('?key=ward_tug')
  })

  it('starts a new model as a draft from the boxes in the last row, with the charge levels of the specification', async () => {
    const fetchMock = serve()
    render(<App />)
    await screen.findByText('ward_tug')
    for (const [label, value] of [['Key', 'quick_tug'], ['Name', 'Quick tug'], ['Length (m)', '0.9'], ['Width (m)', '0.5'],
      ['Min run width (m)', '0.8'], ['Max speed (m/s)', '1'], ['Compartments', '4'], ['Battery (Wh)', '400']]) {
      fireEvent.change(screen.getByLabelText(label), { target: { value } })
    }
    fireEvent.click(screen.getByLabelText('Compartments lock'))
    fireEvent.click(screen.getByRole('button', { name: 'Start a draft' }))
    await waitFor(() => expect(sent(fetchMock, 'POST', '/api/sim/robot-models/')).toHaveLength(1))
    const [[, body]] = sent(fetchMock, 'POST', '/api/sim/robot-models/')
    expect(body.name).toBe('quick_tug')
    expect(body.yaml).toBe('name: Quick tug\nfootprint_length_m: 0.9\nfootprint_width_m: 0.5\nmin_run_width_m: 0.8\n'
      + 'max_speed_mps: 1\npayload_kg: 0\ncompartments: 4\ncompartments_lock: true\ncapabilities: []\n'
      + 'battery: {capacity_wh: 400, idle_w: 20, drive_w: 150, lamp_w: 0, charge_w: 500}\n'
      + 'charge: {opportunistic_pct: 60, must_pct: 25, critical_pct: 15, reserve_pct: 15}\n')
    expect(await screen.findByRole('region', { name: 'Robot model quick_tug' })).toBeTruthy()
  })

  it('shows a library model read-only', async () => {
    const fetchMock = serve()
    const inner = fetchMock.getMockImplementation()
    fetchMock.mockImplementation(async (url, options) => (url === '/api/sim/robot-models/tug/'
      ? { ok: true, status: 200, json: async () => ({ ...LIB, yaml: 'name: Sim tug\n', versions: [] }) } : inner(url, options)))
    render(<App />)
    fireEvent.click(await screen.findByText('tug'))
    const editor = await screen.findByRole('region', { name: 'Robot model tug' })
    expect((await within(editor).findByTestId('yaml')).readOnly).toBe(true)
    expect(within(editor).getByText(/library: changed in scenarios\/robot_models/)).toBeTruthy()
    expect(within(editor).queryByRole('button', { name: 'Publish' })).toBeNull()
  })
})
