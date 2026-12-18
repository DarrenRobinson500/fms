import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'

const OVERVIEW = {
  works_on: 'North (all floors)', apps: ['operator'],
  counts: { robots: { real: 3, simulated: 2 }, operator: { robots_online: 4, alerts_open: 1, robots_stopped: 2 } },
  processes: { web: { state: 'running', detail: '' }, fleetcore: { state: 'halted', detail: 'No new work is being released' },
    vdabridge: { state: 'running', detail: '' }, broker: { state: 'running', detail: '' },
    workers: { state: 'down', detail: 'No worker running' } },
}

// fetch by address: the sign-in answer, then the overview's figures.
function serve(login) {
  return vi.spyOn(globalThis, 'fetch').mockImplementation(async (url) => {
    if (url === '/api/fleet/overview/') return { ok: true, status: 200, json: async () => OVERVIEW }
    if (url === '/api/auth/logout/') return { ok: true, status: 204, json: async () => null }
    return login()
  })
}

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

  it('signs in, keeps the token and shows the overview of the whole system', async () => {
    const fetchMock = serve(async () => ({
      ok: true, json: async () => ({ token: 'tok', user: { id: 1, email: 'op@fleet.test', apps: ['operator'] } }),
    }))
    render(<App />)
    fill()
    expect(await screen.findByRole('group', { name: 'The fleet management system' })).toBeTruthy()
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ email: 'op@fleet.test', password: 'secret' })
    expect(localStorage.getItem('fleet_token')).toBe('tok')
    expect(window.location.assign).not.toHaveBeenCalled()
  })

  it('goes back to the page that sent them here', async () => {
    window.location.search = '?next=http://localhost:5280/site/maps'
    serve(async () => ({ ok: true, json: async () => ({ token: 't', user: { apps: ['site'] } }) }))
    render(<App />)
    fill()
    await waitFor(() => expect(window.location.assign).toHaveBeenCalled())
    expect(window.location.assign.mock.calls[0][0]).toContain('http://localhost:5280/site/maps')
  })

  it('asks for a new password first when someone else set theirs', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce({ ok: true, json: async () => ({ token: 't', user: { must_change_password: true } }) })
      .mockResolvedValueOnce({ ok: true, json: async () => ({ user: { must_change_password: false, apps: ['operator'] } }) })
      .mockResolvedValue({ ok: true, status: 200, json: async () => OVERVIEW })
    render(<App />)
    fill()
    fireEvent.change(await screen.findByLabelText('New password'), { target: { value: 'my-own-pass-1' } })
    fireEvent.change(screen.getByLabelText('New password again'), { target: { value: 'my-own-pass-1' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save and carry on' }))
    expect(await screen.findByRole('group', { name: 'The fleet management system' })).toBeTruthy()
    expect(fetchMock.mock.calls[1][0]).toBe('/api/auth/change-password/')
    expect(fetchMock.mock.calls[1][1].headers.Authorization).toBe('Token t')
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
    serve(async () => ({ ok: true, json: async () => ({ token: 't', user: {} }) }))
    render(<App />)
    fill()
    expect(await screen.findByRole('group', { name: 'The fleet management system' })).toBeTruthy()
    expect(window.location.assign).not.toHaveBeenCalled()
  })
})

describe('overview', () => {
  beforeEach(() => {
    localStorage.clear()
    localStorage.setItem('fleet_token', 'tok')
    localStorage.setItem('fleet_user', JSON.stringify({ display_name: 'Olive', apps: ['operator'],
      functions: [{ id: 5, code: 'OPERATOR', name: 'Fleet operator' }] }))
    delete window.location
    window.location = { search: '', origin: 'http://localhost:5277', href: 'http://localhost:5277/auth/', assign: vi.fn() }
  })
  afterEach(() => vi.restoreAllMocks())

  it('shows who is signed in, where they work, and opens only their apps', async () => {
    serve(async () => ({ ok: false, json: async () => ({}) }))
    render(<App />)
    await screen.findByText('● Halted')
    expect(screen.queryByText(/Works on/)).toBeNull()
    expect(screen.getByText(/Signed in as Olive · Fleet operator/)).toBeTruthy()
    const operator = screen.getByRole('link', { name: 'Open Operator' })
    expect(operator.getAttribute('href')).toContain('/operator/')
    expect(operator.textContent).toContain('4 online · 1 open alert · 2 stopped')
    // Built but not theirs: drawn as built, with no link and nothing said about functions.
    expect(screen.queryByRole('link', { name: 'Open People' })).toBeNull()
    expect(screen.getByTestId('card-People').textContent).not.toMatch(/not in your functions/i)
    expect(screen.getByTestId('card-People').className).toContain('bg-primary')
  })

  it('shows whether each part of the fleet engine is up, and what is wrong', async () => {
    serve(async () => ({ ok: false, json: async () => ({}) }))
    render(<App />)
    await screen.findByText('● Halted')
    await waitFor(() => expect(screen.getByTestId('card-fleetcore').textContent).toContain('● Halted'))
    expect(screen.getByTestId('card-vdabridge').textContent).toContain('● Running')
    expect(screen.queryByTestId('card-Robots')).toBeNull()
    // The broker runs on the fleet server, in the engine, and the frame says so.
    expect(screen.getByTestId('card-MQTT broker').textContent).toContain('● Running')
    expect(screen.getByText('FLEET SERVER · ON SITE')).toBeTruthy()
    expect(screen.getByText('FLEET ENGINE · RUNS IN THE BACKGROUND')).toBeTruthy()
    const problems = screen.getByTestId('process-problems').textContent
    expect(problems).toContain('fleetcore: halted, No new work is being released')
    expect(problems).toContain('workers: down, No worker running')
  })

  it('draws the flow and a key, with no switch to hide it', async () => {
    serve(async () => ({ ok: false, json: async () => ({}) }))
    render(<App />)
    await screen.findByText('● Halted')
    expect(screen.getByText('requests, commands')).toBeTruthy()
    expect(screen.queryByRole('button', { name: /flow/i })).toBeNull()
    expect(screen.queryByText('Built, not in your functions')).toBeNull()
    expect(screen.queryByText('Runs on its own')).toBeNull()
    expect(screen.getByTestId('card-fleetcore').className).toContain('bg-primary')
    for (const key of ['Built', 'Planned']) {
      expect(screen.getByText(key)).toBeTruthy()
    }
  })

  it('shows the ICD between the FMS and the robots, and the robot software under it', async () => {
    serve(async () => ({ ok: false, json: async () => ({}) }))
    render(<App />)
    await screen.findByText('● Halted')
    // Without Documents in their functions, the ICD is shown the same but is not a link.
    expect(screen.queryByRole('link', { name: 'Open Interface Control Document (ICD)' })).toBeNull()
    expect(screen.getByTestId('card-Interface Control Document (ICD)').textContent).not.toMatch(/not in your functions/i)
    // The layers show when they start, not who builds them.
    // Built in amr and running in simulation: drawn as built, saying so. The firmware is still planned.
    expect(screen.getByTestId('card-Autonomy · ROS 2 and Nav2').textContent).toContain('Built · in simulation')
    expect(screen.getByTestId('card-Autonomy · ROS 2 and Nav2').className).toContain('bg-primary')
    expect(screen.getByTestId('card-VDA 5050 adapter').className).toContain('bg-primary')
    expect(screen.getByTestId('card-Firmware · STM32H7').className).toContain('border-dashed')
    expect(screen.getByTestId('card-Robot simulation · Gazebo').className).toContain('bg-primary')
    expect(screen.getByText('ROBOT SOFTWARE')).toBeTruthy()
    expect(screen.getByTestId('card-VDA 5050 adapter').textContent).not.toContain('Claude Code')
    expect(screen.queryByText('Planned, no owner yet')).toBeNull()
    expect(screen.getByTestId('card-Robot simulation · Gazebo').textContent).toContain('desktop PC')
  })

  it('says what each box is when the pointer is over it', async () => {
    serve(async () => ({ ok: false, json: async () => ({}) }))
    render(<App />)
    await screen.findByText('● Halted')
    const boxes = document.querySelectorAll('[data-testid^="card-"]')
    expect(boxes.length).toBe(22)
    for (const box of boxes) {
      fireEvent.mouseOver(box)
      expect(screen.getByRole('tooltip').textContent, box.dataset.testid).toBe(box.dataset.hint)
    }
    fireEvent.mouseOver(screen.getByTestId('card-MQTT broker'))
    expect(screen.getByRole('tooltip').textContent).toContain('post office')
    fireEvent.mouseOver(screen.getByTestId('card-vdabridge'))
    expect(screen.getByRole('tooltip').textContent).toContain('Translates between the robots and the FMS')
    // Off the boxes, it goes.
    fireEvent.mouseOver(screen.getByTestId('fleet-server'))
    expect(screen.queryByRole('tooltip')).toBeNull()
  })

  it('opens the ICD and the robot computer specification in Documents for those who may', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue({ ok: true, status: 200, json: async () => ({ ...OVERVIEW, apps: ['operator', 'docs'] }) })
    render(<App />)
    const icd = await screen.findByRole('link', { name: 'Open Interface Control Document (ICD)' })
    expect(icd.getAttribute('href')).toContain('/docs/ref/DOC-0002')
    expect(screen.getByRole('link', { name: 'AMR Onboard Compute Specification' }).getAttribute('href')).toContain('/docs/ref/DOC-0003')
    expect(screen.queryByTestId('card-Robot computer')).toBeNull()
    expect(screen.queryByTestId('card-Robot software plan')).toBeNull()
  })

  it('links the kitchen and customer mock-ups for everyone, each in a new tab', async () => {
    serve(async () => ({ ok: false, json: async () => ({}) }))
    render(<App />)
    await screen.findByText('● Halted')
    const kitchen = screen.getByRole('link', { name: 'Open the Orders · kitchen mock-up' })
    expect(kitchen.getAttribute('href')).toContain('/orders/')
    expect(kitchen.getAttribute('target')).toBe('_blank')
    const menu = screen.getByRole('link', { name: 'Open the Customer · menu mock-up' })
    expect(menu.getAttribute('href')).toContain('/customer/')
    expect(menu.textContent).toContain('Mock-up')
  })

  it('splits Site setup from Site testing, which opens at the simulator', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue({ ok: true, status: 200,
      json: async () => ({ ...OVERVIEW, apps: ['site'], counts: { ...OVERVIEW.counts, site: { map_changes_to_review: 2 } } }) })
    render(<App />)
    const setup = await screen.findByRole('link', { name: 'Open Site setup' })
    expect(setup.textContent).toContain('2 map changes to review')
    const testing = screen.getByRole('link', { name: 'Open Site testing' })
    expect(testing.getAttribute('href')).toContain('/site/simulator')
    expect(testing.textContent).not.toContain('map change')
  })

  it('signs out back to the sign-in form', async () => {
    serve(async () => ({ ok: false, json: async () => ({}) }))
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Sign out' }))
    expect(await screen.findByRole('button', { name: 'Sign in' })).toBeTruthy()
    expect(localStorage.getItem('fleet_token')).toBeNull()
  })
})
