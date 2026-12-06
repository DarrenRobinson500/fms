import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'

const ME = { id: 1, display_name: 'Sam', apps: ['site'], capabilities: ['site.robot_models'] }
const MODEL = { id: 2, name: 'Tug', footprint_length_m: 1, footprint_width_m: 0.6, min_run_width_m: 0.9,
  max_speed_mps: 1.2, payload_kg: 100, capabilities: ['transport'], battery_capacity_wh: 1200,
  charge_opportunistic_pct: 60, charge_must_pct: 25, charge_critical_pct: 15, charge_reserve_pct: 15 }

function serve() {
  return vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options = {}) => {
    const json = (body, status = 200) => ({ ok: status < 400, status, json: async () => body })
    if (url === '/api/auth/me/') return json(ME)
    if (url === '/api/robot/models/' && !options.method) return json([MODEL])
    return json({ ...MODEL, id: 3 }, options.method === 'POST' ? 201 : 200)
  })
}

const sent = (fetchMock, method) => fetchMock.mock.calls.filter(([, o]) => o?.method === method)
  .map(([url, o]) => [url, JSON.parse(o.body)])

describe('robot models', () => {
  beforeEach(() => {
    localStorage.clear()
    localStorage.setItem('fleet_token', 'tok')
    window.history.replaceState({}, '', '/site/robot-models')
  })
  afterEach(() => vi.restoreAllMocks())

  it('shows each model\'s battery and charge levels', async () => {
    serve()
    render(<App />)
    expect(await screen.findByText('1200 Wh')).toBeTruthy()
    expect(screen.getByText('60 / 25 / 15% (reserve 15%)')).toBeTruthy()
  })

  it('changes a model\'s charge levels', async () => {
    const fetchMock = serve()
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Charge levels' }))
    fireEvent.change(screen.getByLabelText('Tug: Charge when idle below (%)'), { target: { value: '50' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save levels' }))
    await waitFor(() => expect(sent(fetchMock, 'PATCH')).toEqual([['/api/robot/models/2/', {
      charge_opportunistic_pct: 50, charge_must_pct: 25, charge_critical_pct: 15, charge_reserve_pct: 15 }]]))
  })

  it('adds a model with the specification\'s charge levels unless changed', async () => {
    const fetchMock = serve()
    render(<App />)
    await screen.findByText('1200 Wh')
    for (const [label, value] of [['Name', 'Small tug'], ['Length (m)', '0.9'], ['Width (m)', '0.5'],
      ['Min run width (m)', '0.8'], ['Max speed (m/s)', '1'], ['Battery (Wh)', '400']]) {
      fireEvent.change(screen.getByLabelText(label), { target: { value } })
    }
    fireEvent.click(screen.getByRole('button', { name: 'Add model' }))
    await waitFor(() => expect(sent(fetchMock, 'POST')).toHaveLength(1))
    const [[, body]] = sent(fetchMock, 'POST')
    expect(body).toMatchObject({ name: 'Small tug', battery_capacity_wh: 400, charge_opportunistic_pct: 60,
      charge_must_pct: 25, charge_critical_pct: 15, charge_reserve_pct: 15, power_idle_w: 20 })
  })

  it('adds a model with locking compartments', async () => {
    const fetchMock = serve()
    render(<App />)
    await screen.findByText('1200 Wh')
    for (const [label, value] of [['Name', 'Four-bay tug'], ['Length (m)', '1'], ['Width (m)', '0.6'],
      ['Min run width (m)', '0.9'], ['Max speed (m/s)', '1'], ['Compartments', '4']]) {
      fireEvent.change(screen.getByLabelText(label), { target: { value } })
    }
    fireEvent.click(screen.getByLabelText('Compartments lock'))
    fireEvent.click(screen.getByRole('button', { name: 'Add model' }))
    await waitFor(() => expect(sent(fetchMock, 'POST')).toHaveLength(1))
    expect(sent(fetchMock, 'POST')[0][1]).toMatchObject({ compartments: 4, compartments_lock: true })
  })
})
