import { cleanup, act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { FakeSocket, posts, serve, useFakeSockets } from './testing'
import { RECONNECT_MS } from './useFleetFeed'
import { CHANGES_POLL_MS } from './pages/MapPage'

const OPERATOR = { id: 1, display_name: 'Olive', apps: ['operator'],
  capabilities: ['operator.fleet_resume', 'operator.fleet_stop', 'operator.mission_control', 'operator.missions'] }
const REQUESTER = { id: 2, display_name: 'Rae', apps: ['operator'], capabilities: [] }
const FLOORS = [{ id: 7, name: 'Ground', site: 1, site_name: 'North', level: 0 },
  { id: 8, name: 'First', site: 1, site_name: 'North', level: 1 }]
const VERSION = { id: 30, floor: 7, width_cells: 0, height_cells: 0, resolution_m: 0.05, origin_x_m: 0, origin_y_m: 0 }
const GRAPH = {
  nodes: [{ key: 'A', x_m: 0, y_m: 0 }, { key: 'B', x_m: 5, y_m: 0 }, { key: 'C', x_m: 10, y_m: 0, station: 'Pharmacy' }],
  edges: [{ from: 'A', to: 'B' }, { from: 'B', to: 'C' }],
  zones: [{ name: 'Lobby', kind: 'slow', polygon: { coordinates: [[[0, 0], [2, 0], [2, 2], [0, 0]]] } }],
}
const ROBOT = { id: 3, key: 'acme/R1', name: 'Tug 1', online: true, x: 1, y: 0, theta: 0, battery: 82, driving: true,
  stopped: false, errors: [], e_stop: 'NONE', length_m: 1, width_m: 0.6 }
const NOT_STOPPED = { stopped: [], alerts_open: 0, alerts_critical: 0 }

function api({ me = OPERATOR, status = NOT_STOPPED, extra = {} } = {}) {
  return serve({
    'GET /api/auth/me/': me,
    'GET /api/site/floors/': FLOORS,
    'GET /api/fleet/status/': () => status,
    'GET /api/map/floors/7/current/': { floor: 7, version: VERSION },
    'GET /api/map/versions/30/graph/': GRAPH,
    ...extra,
  })
}

function hexToRgb(hex) {
  const [r, g, b] = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16))
  return `rgb(${r}, ${g}, ${b})`
}

function at(path) {
  window.history.replaceState({}, '', `/operator${path}`)
}

describe('operator screen', () => {
  beforeEach(() => {
    localStorage.clear()
    localStorage.setItem('fleet_token', 'tok')
    useFakeSockets()
  })
  afterEach(() => {
    cleanup()
    vi.useRealTimers()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  describe('live map', () => {
    it('opens the feed for the floor and draws what arrives over it', async () => {
      api()
      at('/map')
      render(<App />)
      await screen.findByRole('img', { name: 'Live map' })
      await waitFor(() => expect(FakeSocket.last()?.url).toBe('ws://localhost:3000/ws/fleet/7/?token=tok'))
      const socket = FakeSocket.last()
      act(() => {
        socket.open()
        socket.receive({ type: 'robots', at: 1, robots: [ROBOT, { ...ROBOT, id: 4, key: 'acme/R2', name: 'Tug 2', x: 9 }] })
        socket.receive({ type: 'traffic', robots: { 'acme/R1': { held: ['n:A', 'e:A>B'], route: ['A', 'B', 'C'], released: 1,
          kind: 'mission', waiting_for: 'acme/R2', waiting_s: 12, windows: [] } } })
        socket.receive({ type: 'missions', missions: [
          { id: 55, robot: 3, robot_name: 'Tug 1', kind: 'transport', priority: 'normal', status: 'in_transit',
            source_name: 'Pharmacy', destination_name: 'Ward 3' },
          { id: 56, robot: 4, robot_name: 'Tug 2', kind: 'charge', priority: 'normal', status: 'charging',
            destination_name: 'Charger 1' },
          { id: 57, robot: null, kind: 'transport', priority: 'high', status: 'queued', source_name: 'Stores',
            destination_name: 'Theatres' },
          { id: 50, robot: 3, kind: 'transport', priority: 'normal', status: 'closed', source_name: 'Kitchen',
            destination_name: 'Ward 1' }] })
        socket.receive({ type: 'alerts', alerts: [{ id: 9, severity: 'warning', message: 'Tug 2 is waiting' }] })
      })
      expect(screen.getByTestId('feed').textContent).toBe('Live')
      expect(screen.getByTestId('robot-Tug 1').getAttribute('transform')).toBe('translate(1,0) rotate(0)')
      expect(screen.getByTestId('robot-Tug 2')).toBeTruthy()
      // Every node's name, half the size of a station's name.
      expect(['A', 'B', 'C'].map(k => screen.getByTestId(`node-label-${k}`).textContent)).toEqual(['A', 'B', 'C'])
      const station = screen.getByText('Pharmacy')
      expect(Number(screen.getByTestId('node-label-C').getAttribute('font-size')))
        .toBeCloseTo(Number(station.getAttribute('font-size')) / 2)
      expect(screen.getByTestId('traffic-acme/R1').querySelectorAll('polyline')).toHaveLength(2)   // released and horizon
      expect(screen.getByText('Mission 55: in transit')).toBeTruthy()
      // Where each mission goes: on its robot's row and in the missions list, with those still waiting.
      expect(screen.getAllByText('Pharmacy → Ward 3')).toHaveLength(2)
      expect(screen.getAllByText('Charging at Charger 1')).toHaveLength(2)
      expect(screen.getByText('Stores → Theatres')).toBeTruthy()
      expect(screen.getByText('Waiting for a robot')).toBeTruthy()
      expect(screen.getByText('Missions (3)')).toBeTruthy()   // not the one already closed
      expect(screen.queryByText('Kitchen → Ward 1')).toBeNull()
      expect(screen.getByText('Waiting 12 s for Tug 2')).toBeTruthy()
      expect(screen.getByText('Tug 2 is waiting')).toBeTruthy()
      expect(screen.getByText('Pharmacy')).toBeTruthy()
      // Robots are told apart by colour: each row's swatch is its robot's colour on the map, and the map draws
      // no robot names (they overlapped the stations').
      for (const name of ['Tug 1', 'Tug 2']) {
        const fill = screen.getByTestId(`robot-${name}`).querySelector('rect').getAttribute('fill')
        expect(screen.getByTestId(`colour-${name}`).style.backgroundColor).toBe(hexToRgb(fill))
      }
      expect(screen.getByTestId('colour-Tug 1').style.backgroundColor)
        .not.toBe(screen.getByTestId('colour-Tug 2').style.backgroundColor)
      const labels = [...screen.getByRole('img', { name: 'Live map' }).querySelectorAll('text')].map(t => t.textContent)
      expect(labels.sort()).toEqual(['A', 'B', 'C', 'Pharmacy'])   // stations and nodes, no robot names
    })

    it('draws what robots have seen that the map does not have, with the edges it closes', async () => {
      const spill = { id: 9, kind: 'hazard', klass: 'hazard', status: 'blocking', x_m: 7.5, y_m: 0, radius_m: 0.3,
        passes: 1, edges: [['B', 'C', 0]] }
      const passing = { id: 10, kind: 'obstacle', klass: 'pending', status: 'watching', x_m: 2, y_m: 1, radius_m: 0.3,
        passes: 1, edges: [] }
      api({ extra: { 'GET /api/map/changes/?floor=7&open=1': [spill, passing] } })
      at('/map')
      render(<App />)
      const drawn = await screen.findByTestId('change-9')
      expect(drawn.querySelectorAll('line')).toHaveLength(1)
      expect(drawn.querySelector('title').textContent).toBe('Hazard: blocking, seen on 1 pass(es)')
      expect(screen.queryByTestId('change-10')).toBeNull()   // not yet classified: not drawn
    })

    it('shows a change a robot has just reported within the ICD\'s 5 s', async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true })
      const box = { id: 11, kind: 'obstacle', klass: 'semi_static', status: 'blocking', x_m: 7.5, y_m: 0, radius_m: 0.3,
        passes: 1, edges: [] }
      let open = []
      api({ extra: { 'GET /api/map/changes/?floor=7&open=1': () => open } })
      at('/map')
      render(<App />)
      await screen.findByTestId('node-label-A')
      expect(screen.queryByTestId('change-11')).toBeNull()
      open = [box]
      await act(async () => { vi.advanceTimersByTime(CHANGES_POLL_MS) })
      expect(await screen.findByTestId('change-11')).toBeTruthy()
      expect(CHANGES_POLL_MS).toBeLessThanOrEqual(2000)
      vi.useRealTimers()
    })

    it('moves a robot when a new position arrives, without reloading', async () => {
      api()
      at('/map')
      render(<App />)
      await waitFor(() => expect(FakeSocket.last()).toBeTruthy())
      act(() => FakeSocket.last().receive({ type: 'robots', robots: [ROBOT] }))
      act(() => FakeSocket.last().receive({ type: 'robots', robots: [{ ...ROBOT, x: 4, theta: Math.PI / 2 }] }))
      expect((await screen.findByTestId('robot-Tug 1')).getAttribute('transform')).toBe('translate(4,0) rotate(-90)')
    })

    it('reconnects after a drop, but not when refused', async () => {
      api()
      at('/map')
      render(<App />)
      await waitFor(() => expect(FakeSocket.all).toHaveLength(1))
      vi.useFakeTimers({ shouldAdvanceTime: true })
      act(() => FakeSocket.last().drop(1006))
      await act(async () => { vi.advanceTimersByTime(RECONNECT_MS) })
      expect(FakeSocket.all).toHaveLength(2)
      act(() => FakeSocket.last().drop(4403))
      await act(async () => { vi.advanceTimersByTime(RECONNECT_MS * 2) })
      expect(FakeSocket.all).toHaveLength(2)
      expect(screen.getByTestId('feed').textContent).toContain("don't include Operator")
    })

    it("sets a lost robot's position, with a reason", async () => {
      const me = { ...OPERATOR, capabilities: [...OPERATOR.capabilities, 'operator.robot_status'] }
      const fetchMock = api({ me, extra: { 'POST /api/fleet/robots/3/position/': [{ detail: 'Position sent.' }, 202] } })
      at('/map')
      render(<App />)
      await waitFor(() => expect(FakeSocket.last()).toBeTruthy())
      act(() => FakeSocket.last().receive({ type: 'robots', robots: [{ ...ROBOT, driving: false }] }))
      fireEvent.click(await screen.findByTestId('robot-Tug 1'))
      fireEvent.click(screen.getByText("Set Tug 1's position"))
      expect(screen.getByTestId('new-pose').getAttribute('transform')).toBe('translate(1,0) rotate(0)')
      fireEvent.change(screen.getByLabelText('x (m)'), { target: { value: '5' } })
      fireEvent.change(screen.getByLabelText('Heading (°)'), { target: { value: '90' } })
      expect(screen.getByTestId('new-pose').getAttribute('transform')).toBe('translate(5,0) rotate(-90)')
      expect(screen.getByText('Send position').disabled).toBe(true)   // not without a reason
      fireEvent.change(screen.getByLabelText('Reason for setting the position'), { target: { value: 'pushed by hand' } })
      fireEvent.click(screen.getByText('Send position'))
      await waitFor(() => expect(posts(fetchMock)).toEqual([['/api/fleet/robots/3/position/',
        { x: 5, y: 0, theta: Math.PI / 2, reason: 'pushed by hand' }]]))
      expect(await screen.findByText('Position sent to Tug 1.')).toBeTruthy()
      expect(screen.queryByTestId('new-pose')).toBeNull()
    })

    it('says when a person at the robot has it', async () => {
      api()
      at('/map')
      render(<App />)
      await waitFor(() => expect(FakeSocket.last()).toBeTruthy())
      act(() => FakeSocket.last().receive({ type: 'robots', robots: [
        { ...ROBOT, paused: true, pause_button: true, operating_mode: 'AUTOMATIC' },
        { ...ROBOT, id: 4, key: 'acme/R2', name: 'Tug 2', operating_mode: 'MANUAL' }] }))
      expect(await screen.findByText('Paused at the robot')).toBeTruthy()
      expect(screen.getByText('Manual mode')).toBeTruthy()
    })

    it('offers setting a position only to those allowed', async () => {
      api()
      at('/map')
      render(<App />)
      await waitFor(() => expect(FakeSocket.last()).toBeTruthy())
      act(() => FakeSocket.last().receive({ type: 'robots', robots: [ROBOT] }))
      fireEvent.click(await screen.findByTestId('robot-Tug 1'))
      expect(screen.queryByText("Set Tug 1's position")).toBeNull()
    })

    it('switches floor and remembers it', async () => {
      api({ extra: { 'GET /api/map/floors/8/current/': { floor: 8, version: { ...VERSION, id: 31 } } } })
      at('/map')
      render(<App />)
      fireEvent.change(await screen.findByRole('combobox', { name: 'Floor' }), { target: { value: '8' } })
      await waitFor(() => expect(FakeSocket.last().url).toContain('/ws/fleet/8/'))
      expect(FakeSocket.all[0].closed).toBe(true)
      expect(localStorage.getItem('fleet_floor')).toBe('8')
    })
  })

  describe('fleet stop', () => {
    it('stops the fleet with one click, asking nothing first', async () => {
      const fetchMock = api({ extra: { 'POST /api/fleet/stop/': [{ detail: 'Stop sent to 20 robots.', robots: 20 }, 202] } })
      at('/map')
      render(<App />)
      fireEvent.click(await screen.findByRole('button', { name: 'Stop fleet' }))
      expect((await screen.findByRole('status')).textContent).toBe('Stop sent to 20 robots.')
      expect(posts(fetchMock)).toEqual([['/api/fleet/stop/', { reason: '' }]])
    })

    it('is on every page', async () => {
      api()
      for (const page of ['/missions', '/robots', '/alerts']) {
        at(page)
        const { unmount } = render(<App />)
        expect(await screen.findByRole('button', { name: 'Stop fleet' })).toBeTruthy()
        unmount()
      }
    })

    it('is not offered to someone who may not stop the fleet', async () => {
      api({ me: REQUESTER })
      at('/map')
      render(<App />)
      await screen.findByRole('link', { name: 'Missions' })
      expect(screen.queryByRole('button', { name: 'Stop fleet' })).toBeNull()
    })

    it('resumes every stopped robot at once, those on no floor too, and the banner goes', async () => {
      const status = { stopped: [{ id: 3, key: 'acme/R1', name: 'Tug 1', floor: 7 }, { id: 4, key: 'acme/R2', name: 'New', floor: null }],
        alerts_open: 0, alerts_critical: 0 }
      const fetchMock = api({ status, extra: { 'POST /api/fleet/resume/': () => {
        status.stopped = []
        return [{ robots: ['acme/R1', 'acme/R2'] }, 202]
      } } })
      at('/map')
      render(<App />)
      const banner = await screen.findByRole('alert')
      expect(within(banner).getAllByRole('option').map(o => o.textContent)).toEqual(['All robots (2)', 'North · Ground (1)'])
      fireEvent.change(within(banner).getByRole('textbox', { name: 'Reason for resuming' }), { target: { value: 'all clear' } })
      fireEvent.click(within(banner).getByRole('button', { name: 'Resume all' }))
      await waitFor(() => expect(screen.queryByText(/Fleet stop:/)).toBeNull())
      expect(posts(fetchMock)).toEqual([['/api/fleet/resume/', { reason: 'all clear' }]])
    })

    it('shows a banner while robots are stopped, and resumes a floor with a reason', async () => {
      const status = { stopped: [{ id: 3, key: 'acme/R1', name: 'Tug 1', floor: 7 }], alerts_open: 1, alerts_critical: 1 }
      const fetchMock = api({ status, extra: { 'POST /api/fleet/floors/7/resume/': [{ robots: ['acme/R1'] }, 202] } })
      at('/map')
      render(<App />)
      const banner = await screen.findByRole('alert')
      expect(banner.textContent).toContain('Fleet stop: 1 robot stopped.')
      fireEvent.change(within(banner).getByRole('combobox', { name: 'Robots to resume' }), { target: { value: '7' } })
      const button = within(banner).getByRole('button', { name: 'Resume floor' })
      expect(button.disabled).toBe(true)
      fireEvent.change(within(banner).getByRole('textbox', { name: 'Reason for resuming' }), { target: { value: 'spill cleaned' } })
      fireEvent.click(button)
      await waitFor(() => expect(posts(fetchMock)).toEqual([['/api/fleet/floors/7/resume/', { reason: 'spill cleaned' }]]))
    })
  })

  describe('floor picker', () => {
    it('groups floors by site when they span more than one', async () => {
      api({ extra: { 'GET /api/site/floors/': [...FLOORS, { id: 9, name: 'Ground', site: 2, site_name: 'South', level: 0 }] } })
      at('/map')
      render(<App />)
      const picker = await screen.findByRole('combobox', { name: 'Floor' })
      await waitFor(() => expect(picker.querySelectorAll('optgroup').length).toBe(2))
      expect([...picker.querySelectorAll('optgroup')].map(g => g.label)).toEqual(['North', 'South'])
    })

    it('lists floors plainly when they are all on one site', async () => {
      api()
      at('/map')
      render(<App />)
      const picker = await screen.findByRole('combobox', { name: 'Floor' })
      await waitFor(() => expect(picker.querySelectorAll('option').length).toBe(2))
      expect(picker.querySelectorAll('optgroup').length).toBe(0)
    })
  })

  it('asks for a mission from the map, with the stations of its floor', async () => {
    const fetchMock = api({ extra: { 'GET /api/mission/stations/': [
      { id: 1, name: 'Pharmacy', kind: 'pickup', floor: 7, floor_name: 'Ground' },
      { id: 2, name: 'Ward 3', kind: 'dropoff', floor: 7, floor_name: 'Ground' },
      { id: 9, name: 'Elsewhere', kind: 'dropoff', floor: 8, floor_name: 'First' }],
      'POST /api/mission/missions/': [{ id: 42 }, 201] } })
    at('/map')
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'New mission' }))
    await screen.findAllByRole('option', { name: 'Pharmacy (Ground)' })
    expect(screen.queryByRole('option', { name: 'Elsewhere (First)' })).toBeNull()
    fireEvent.change(screen.getByRole('combobox', { name: 'From' }), { target: { value: '1' } })
    fireEvent.change(screen.getByRole('combobox', { name: 'To' }), { target: { value: '2' } })
    fireEvent.click(screen.getByRole('button', { name: 'Ask for mission' }))
    expect((await screen.findByRole('status')).textContent).toBe('Mission 42 is queued.')
    expect(posts(fetchMock)).toEqual([['/api/mission/missions/', { kind: 'transport', source: 1, destination: 2, priority: 'normal' }]])
    fireEvent.click(screen.getByRole('button', { name: 'Close' }))
    expect(screen.queryByRole('button', { name: 'Ask for mission' })).toBeNull()
  })

  it('offers no new mission on the map to someone who may not ask for one', async () => {
    api({ me: REQUESTER })
    at('/map')
    render(<App />)
    await screen.findByRole('img', { name: 'Live map' })
    expect(screen.queryByRole('button', { name: 'New mission' })).toBeNull()
  })

  describe('missions', () => {
    const MISSIONS = { results: [{ id: 41, kind: 'transport', priority: 'normal', status: 'in_transit', source_name: 'Pharmacy',
      destination_name: 'Ward 3', robot_name: 'Tug 1', cancel_requested: false }] }
    const STATIONS = [{ id: 1, name: 'Pharmacy', kind: 'pickup', floor: 7, floor_name: 'Ground' },
      { id: 2, name: 'Ward 3', kind: 'dropoff', floor: 7, floor_name: 'Ground' }]

    it('lists the active missions on the floor', async () => {
      const fetchMock = api({ extra: { 'GET /api/mission/missions/': MISSIONS } })
      at('/missions')
      render(<App />)
      expect(await screen.findByText('Pharmacy → Ward 3')).toBeTruthy()
      expect(screen.getByText('in transit')).toBeTruthy()
      expect(fetchMock.mock.calls.some(([url]) => url.startsWith('/api/mission/missions/?status=active&floor=7'))).toBe(true)
    })

    it('asks for a transport mission', async () => {
      const fetchMock = api({ extra: { 'GET /api/mission/missions/': { results: [] }, 'GET /api/mission/stations/': STATIONS,
        'POST /api/mission/missions/': [{ id: 42 }, 201] } })
      at('/missions')
      render(<App />)
      await screen.findAllByRole('option', { name: 'Ward 3 (Ground)' })
      fireEvent.change(screen.getByRole('combobox', { name: 'From' }), { target: { value: '1' } })
      fireEvent.change(screen.getByRole('combobox', { name: 'To' }), { target: { value: '2' } })
      fireEvent.change(screen.getByRole('combobox', { name: 'Priority' }), { target: { value: 'high' } })
      fireEvent.click(screen.getByRole('button', { name: 'Ask for mission' }))
      expect((await screen.findByText('Mission 42 is queued.'))).toBeTruthy()
      expect(posts(fetchMock)).toEqual([['/api/mission/missions/', { kind: 'transport', source: 1, destination: 2, priority: 'high' }]])
    })

    it('says why intake rejected a mission', async () => {
      api({ extra: { 'GET /api/mission/missions/': { results: [] }, 'GET /api/mission/stations/': STATIONS,
        'POST /api/mission/missions/': [{ rejection: 'No robot can carry 400 kg.' }, 422] } })
      at('/missions')
      render(<App />)
      await screen.findAllByRole('option', { name: 'Ward 3 (Ground)' })
      fireEvent.change(screen.getByRole('combobox', { name: 'From' }), { target: { value: '1' } })
      fireEvent.change(screen.getByRole('combobox', { name: 'To' }), { target: { value: '2' } })
      fireEvent.click(screen.getByRole('button', { name: 'Ask for mission' }))
      expect(await screen.findByText('Rejected: No robot can carry 400 kg.')).toBeTruthy()
    })

    it('cancels a mission with a reason', async () => {
      const fetchMock = api({ extra: { 'GET /api/mission/missions/': MISSIONS, 'POST /api/mission/missions/41/cancel/': [{}, 202] } })
      at('/missions')
      render(<App />)
      fireEvent.click(await screen.findByRole('button', { name: 'Cancel' }))
      fireEvent.change(screen.getByRole('textbox', { name: 'Reason for cancelling mission 41' }), { target: { value: 'ward closed' } })
      fireEvent.click(screen.getByRole('button', { name: 'Cancel mission' }))
      await waitFor(() => expect(posts(fetchMock)).toEqual([['/api/mission/missions/41/cancel/', { reason: 'ward closed' }]]))
    })

    it('cancels every active mission on the floor with a reason', async () => {
      const fetchMock = api({ extra: { 'GET /api/mission/missions/': MISSIONS,
        'POST /api/mission/missions/cancel-all/': { cancelled: 2, stopping: 1 } } })
      at('/missions')
      render(<App />)
      fireEvent.click(await screen.findByRole('button', { name: 'Cancel all' }))
      fireEvent.change(screen.getByRole('textbox', { name: 'Reason for cancelling all missions' }), { target: { value: 'drill' } })
      fireEvent.click(screen.getByRole('button', { name: 'Cancel all missions' }))
      expect(await screen.findByText('2 cancelled, 1 robot stopping.')).toBeTruthy()
      expect(posts(fetchMock)).toEqual([['/api/mission/missions/cancel-all/', { floor: 7, reason: 'drill' }]])
    })

    it('offers cancelling all only with mission control', async () => {
      api({ me: { ...OPERATOR, capabilities: ['operator.missions'] }, extra: { 'GET /api/mission/missions/': MISSIONS } })
      at('/missions')
      render(<App />)
      await screen.findByText('Pharmacy → Ward 3')
      expect(screen.queryByRole('button', { name: 'Cancel all' })).toBeNull()
    })
  })

  describe('robots and alerts', () => {
    it('resumes a stopped robot with a reason', async () => {
      const status = { stopped: [{ id: 3, key: 'acme/R1', name: 'Tug 1', floor: 7 }], alerts_open: 0, alerts_critical: 0 }
      const fetchMock = api({ status, extra: {
        'GET /api/robot/robots/': [{ id: 3, name: 'Tug 1', status: 'active', live: { online: true, battery: 70, errors: [] } },
          { id: 4, name: 'Tug 2', status: 'active', live: { online: false, errors: [] } }],
        'POST /api/fleet/robots/3/resume/': [{ robots: ['acme/R1'] }, 202] } })
      at('/robots')
      render(<App />)
      expect(await screen.findByText('Stopped (fleet stop)')).toBeTruthy()
      expect(screen.getByText('Offline')).toBeTruthy()
      expect(screen.getAllByRole('button', { name: 'Resume' })).toHaveLength(1)   // only the stopped one
      fireEvent.click(screen.getByRole('button', { name: 'Resume' }))
      fireEvent.change(screen.getByRole('textbox', { name: 'Reason for resuming Tug 1' }), { target: { value: 'checked' } })
      fireEvent.click(screen.getByRole('button', { name: 'Resume Tug 1' }))
      await waitFor(() => expect(posts(fetchMock)).toEqual([['/api/fleet/robots/3/resume/', { reason: 'checked' }]]))
    })

    it('lists open alerts and acknowledges one', async () => {
      const fetchMock = api({ extra: {
        'GET /api/fleet/alerts/': { results: [{ id: 9, severity: 'critical', message: 'Tug 2 has a fault: drive motor',
          raised_at: '2026-12-04T10:00:00Z', cleared_at: null, acknowledged_at: null }] },
        'POST /api/fleet/alerts/9/acknowledge/': { id: 9 } } })
      at('/alerts')
      render(<App />)
      expect(await screen.findByText('Tug 2 has a fault: drive motor')).toBeTruthy()
      fireEvent.click(screen.getByRole('button', { name: 'Acknowledge' }))
      await waitFor(() => expect(posts(fetchMock)).toEqual([['/api/fleet/alerts/9/acknowledge/', {}]]))
    })

    it('acknowledges an alert from the live map', async () => {
      const fetchMock = api({ extra: { 'POST /api/fleet/alerts/9/acknowledge/': { id: 9 } } })
      at('/map')
      render(<App />)
      await waitFor(() => expect(FakeSocket.last()).toBeTruthy())
      const socket = FakeSocket.last()
      act(() => {
        socket.open()
        socket.receive({ type: 'alerts', alerts: [
          { id: 9, severity: 'warning', message: 'Tug 2 is waiting', acknowledged_at: null },
          { id: 10, severity: 'critical', message: 'Tug 1 has a fault', acknowledged_at: '2026-12-14T06:00:00Z' }] })
      })
      expect(screen.getAllByRole('button', { name: /^Acknowledge/ })).toHaveLength(1)   // not the one already done
      fireEvent.click(screen.getByRole('button', { name: 'Acknowledge: Tug 2 is waiting' }))
      await waitFor(() => expect(posts(fetchMock)).toEqual([['/api/fleet/alerts/9/acknowledge/', {}]]))
      await waitFor(() => expect(screen.getAllByText('Acknowledged')).toHaveLength(2))
    })

    it('counts open alerts in the menu, in red if any is critical', async () => {
      api({ status: { stopped: [], alerts_open: 3, alerts_critical: 1 } })
      at('/map')
      render(<App />)
      const link = await screen.findByText('Alerts (3)')
      expect(link.className).toContain('text-danger')
    })
  })
})
