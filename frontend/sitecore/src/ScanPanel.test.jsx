import { cleanup, act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ScanPanel, { pngSize, signalColour } from './components/ScanPanel'

// Where a tap on the map lands, in metres (jsdom has no SVG geometry).
vi.mock('../../shared/mapPoint', () => ({ mapPoint: () => ({ x: 6.5, y: 2.25 }) }))

// A 1 x 1 PNG, and one 30 x 20 (only its header is read).
const PNG_30_20 = btoa(String.fromCharCode(0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0, 0, 0, 13, 0x49, 0x48, 0x44, 0x52,
  0, 0, 0, 30, 0, 0, 0, 20, 8, 0, 0, 0))
const DRAFT = { id: 3, status: 'draft' }
const ROBOTS = [{ id: 1, name: 'Tug 1', why_not: null, battery: 81 }, { id: 2, name: 'Tug 2', why_not: 'offline', battery: null }]
const RUNNING = { id: 7, scan_id: 'abc', robot_name: 'Tug 1', mode: 'explore', status: 'running', status_label: 'Scanning',
  trail: [[0, 1, 1, -60], [5, 3, 1, -80]], started_at: '2026-12-16T10:00:00Z' }

function serve(routes) {
  return vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options = {}) => {
    const body = typeof routes === 'function' ? routes(url, options) : routes[url]
    return { ok: true, status: 200, json: async () => body ?? {} }
  })
}

const preview = ({ overlay, svgProps }) => (
  <svg data-testid="preview" {...(svgProps ? svgProps(0.1) : {})}>{overlay && overlay(0.1, {})}</svg>
)

afterEach(() => { cleanup(); vi.restoreAllMocks() })

describe('ScanPanel', () => {
  it('reads a PNG size and colours Wi-Fi', () => {
    expect(pngSize(PNG_30_20)).toEqual({ width: 30, height: 20 })
    expect([signalColour(-60), signalColour(-70), signalColour(-80), signalColour(null)])
      .toEqual(['#16a34a', '#f59e0b', '#dc2626', '#94a3b8'])
  })

  it('starts a scan with a robot that can, in the mode chosen', async () => {
    const fetch = serve((url, options) => (url === '/api/map/versions/3/scans/' && !options.method
      ? { scans: [], robots: ROBOTS } : { id: 9 }))
    render(<ScanPanel version={DRAFT} preview={preview} onGrid={() => {}} />)
    const select = await screen.findByLabelText('Robot')
    expect(screen.getByRole('option', { name: 'Tug 2 (offline)' }).disabled).toBe(true)
    expect(select.value).toBe('1')
    fireEvent.click(screen.getByLabelText('Driven with the joystick'))
    fireEvent.change(screen.getByLabelText('Reason'), { target: { value: 'first scan' } })
    fireEvent.click(screen.getByRole('button', { name: 'Start scan' }))
    await waitFor(() => expect(fetch).toHaveBeenCalledWith('/api/map/versions/3/scans/', expect.objectContaining({ method: 'POST' })))
    const sent = JSON.parse(fetch.mock.calls.find(c => c[1]?.method === 'POST')[1].body)
    expect(sent).toEqual({ robot: 1, mode: 'drive', reason: 'first scan' })
  })

  it('takes a typed starting pose, and starts only once it is whole', async () => {
    const fetch = serve((url, options) => (url === '/api/map/versions/3/scans/' && !options.method
      ? { scans: [], robots: ROBOTS } : { id: 9 }))
    render(<ScanPanel version={DRAFT} preview={preview} onGrid={() => {}} />)
    await screen.findByLabelText('Robot')
    const start = screen.getByRole('button', { name: 'Start scan' })
    fireEvent.change(screen.getByLabelText('Starting x'), { target: { value: '6' } })
    fireEvent.change(screen.getByLabelText('Starting y'), { target: { value: '4.05' } })
    expect(start.disabled).toBe(true)   // no facing yet
    fireEvent.change(screen.getByLabelText('Starting facing'), { target: { value: '-90' } })
    expect(start.disabled).toBe(false)
    fireEvent.click(start)
    await waitFor(() => expect(fetch.mock.calls.some(c => c[1]?.method === 'POST')).toBe(true))
    const sent = JSON.parse(fetch.mock.calls.find(c => c[1]?.method === 'POST')[1].body)
    expect([sent.x_m, sent.y_m, sent.theta_rad.toFixed(4)]).toEqual([6, 4.05, (-Math.PI / 2).toFixed(4)])
  })

  it('fills the typed pose from the clicks, to correct them', async () => {
    serve((url) => (url === '/api/map/versions/3/scans/' ? { scans: [], robots: ROBOTS } : {}))
    render(<ScanPanel version={DRAFT} preview={preview} onGrid={() => {}} />)
    await screen.findByLabelText('Robot')
    fireEvent.click(screen.getByRole('button', { name: 'Mark where it stands' }))
    fireEvent.click(screen.getByTestId('preview'))   // where it stands: (6.5, 2.25), the mocked tap
    expect([screen.getByLabelText('Starting x').value, screen.getByLabelText('Starting y').value]).toEqual(['6.5', '2.25'])
    expect(screen.getByLabelText('Starting facing').value).toBe('')
    fireEvent.change(screen.getByLabelText('Starting facing'), { target: { value: '0' } })
    expect(screen.getByRole('button', { name: 'Start scan' }).disabled).toBe(false)
  })

  it('shows the live scan: progress, the map so far, the trail and the robot, and finishes it', async () => {
    const fetch = serve((url, options) => {
      if (url === '/api/map/versions/3/scans/') return { scans: [RUNNING], robots: ROBOTS }
      if (url === '/api/map/scans/7/' && !options.method) {
        return { ...RUNNING, live: {
          robot: { online: true, x: 3, y: 1, theta: 0, battery: 64, wifi_rssi_dbm: -71 },
          progress: { phase: 'held', area_m2: 120.4, distance_m: 33, frontiers: 2 },
          map: { grid: { png_base64: PNG_30_20, resolution_m: 0.1, origin: [0, 0, 0] }, age_s: 1.5 } } }
      }
      return { ...RUNNING, status: 'saving' }
    })
    render(<ScanPanel version={DRAFT} preview={preview} onGrid={() => {}} />)
    expect(await screen.findByText('120 m²')).toBeTruthy()
    expect(screen.getByText(/held: its joystick dropped out/)).toBeTruthy()
    expect(screen.getByText('-71 dBm')).toBeTruthy()
    const map = screen.getByTestId('scan-map')
    expect([map.getAttribute('width'), map.getAttribute('height'), map.getAttribute('y')]).toEqual(['3', '2', '-2'])
    expect(screen.getByTestId('scan-overlay').querySelectorAll('line').length).toBeGreaterThanOrEqual(2)
    fireEvent.click(screen.getByRole('button', { name: 'Resume exploring' }))
    await waitFor(() => expect(fetch).toHaveBeenCalledWith('/api/map/scans/7/resume/', expect.objectContaining({ method: 'POST' })))
    fireEvent.click(screen.getByRole('button', { name: 'Finish' }))
    await waitFor(() => expect(fetch).toHaveBeenCalledWith('/api/map/scans/7/finish/', expect.objectContaining({ method: 'POST' })))
  })

  it.each([
    ['lowBattery', /stopped: low battery/, /Drive it back with the joystick before the battery runs out/, false],
    ['timeUp', /stopped: time limit reached/, /the joystick still moves it/, false],
    ['waiting', /Scanning: waiting/, /Or press Resume exploring/, true],
    ['travelling', /driving itself to a point/, null, false],
  ])('says why the robot stopped and what to do next: %s', async (phase, label, next, canResume) => {
    serve((url) => (url === '/api/map/versions/3/scans/' ? { scans: [RUNNING], robots: ROBOTS }
      : { ...RUNNING, live: { robot: { online: true }, progress: { phase }, map: null } }))
    render(<ScanPanel version={DRAFT} preview={preview} onGrid={() => {}} />)
    expect(await screen.findByText(label)).toBeTruthy()
    if (next) expect(screen.getByRole('status').textContent).toMatch(next)
    else expect(screen.queryByRole('status')).toBeNull()
    expect(!!screen.queryByRole('button', { name: 'Resume exploring' })).toBe(canResume)
    expect(screen.getByRole('button', { name: 'Finish' })).toBeTruthy()
  })

  it('sends the robot over there or back to the start, draws the goal and says how it went', async () => {
    let goal = null
    const fetch = serve((url, options) => {
      if (url === '/api/map/versions/3/scans/') return { scans: [RUNNING], robots: ROBOTS }
      if (url === '/api/map/scans/7/goal/') {
        goal = { action_id: 'g', type: 'exploreToward', x: 6.5, y: 2.25, status: 'SENT' }
        return RUNNING
      }
      return { ...RUNNING, live: { robot: { online: true }, progress: { phase: 'exploring' }, map: null, goal } }
    })
    render(<ScanPanel version={DRAFT} preview={preview} onGrid={() => {}} />)
    expect(await screen.findByText(/Tap the map to send the robot somewhere/)).toBeTruthy()
    fireEvent.click(screen.getByTestId('preview'))
    expect(screen.getByText('At (6.5, 2.3):')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Explore over there' }))
    await waitFor(() => expect(fetch).toHaveBeenCalledWith('/api/map/scans/7/goal/', expect.objectContaining({ method: 'POST' })))
    const sent = JSON.parse(fetch.mock.calls.find(c => c[0] === '/api/map/scans/7/goal/')[1].body)
    expect(sent).toEqual({ goal: 'toward', x: 6.5, y: 2.25 })
    expect(await screen.findByText('Asked to go over there…')).toBeTruthy()
    expect(screen.getAllByTestId('scan-goal').length).toBe(1)   // the goal, and no tapped point left over
    goal = { ...goal, status: 'FAILED', why: 'no way there' }
    fireEvent.click(screen.getByRole('button', { name: 'Back to start' }))
    await waitFor(() => expect(fetch.mock.calls.filter(c => c[0] === '/api/map/scans/7/goal/').length).toBe(2))
    expect(JSON.parse(fetch.mock.calls.filter(c => c[0] === '/api/map/scans/7/goal/')[1][1].body)).toEqual({ goal: 'start' })
  })

  it.each([
    [{ type: 'exploreToward', status: 'FAILED', why: 'no way there' }, 'It did not go over there: no way there.', 0],
    [{ type: 'returnToStart', x: 1, y: 1, status: 'RUNNING' }, 'Driving itself back to the start…', 1],
    [{ type: 'returnToStart', x: 1, y: 1, status: 'FINISHED' }, 'It got back to the start.', 0],
  ])('shows the last goal: %j', async (goal, text, flags) => {
    serve((url) => (url === '/api/map/versions/3/scans/' ? { scans: [RUNNING], robots: ROBOTS }
      : { ...RUNNING, live: { robot: { online: true }, progress: { phase: 'waiting' }, map: null, goal } }))
    render(<ScanPanel version={DRAFT} preview={preview} onGrid={() => {}} />)
    expect(await screen.findByText(text)).toBeTruthy()
    expect(screen.queryAllByTestId('scan-goal').length).toBe(flags)
  })

  it('offers no goals once the robot has stopped for good', async () => {
    serve((url) => (url === '/api/map/versions/3/scans/' ? { scans: [RUNNING], robots: ROBOTS }
      : { ...RUNNING, live: { robot: { online: true }, progress: { phase: 'lowBattery' }, map: null } }))
    render(<ScanPanel version={DRAFT} preview={preview} onGrid={() => {}} />)
    expect(await screen.findByText(/stopped: low battery/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Back to start' })).toBeNull()
    expect(screen.queryByText(/Tap the map/)).toBeNull()
  })

  it('tells the page once the grid is in the draft', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    let status = 'saving'
    serve((url) => {
      if (url === '/api/map/versions/3/scans/') return { scans: [{ ...RUNNING, status }], robots: ROBOTS }
      return { ...RUNNING, status, status_label: status, live: {} }
    })
    const onGrid = vi.fn()
    render(<ScanPanel version={DRAFT} preview={preview} onGrid={onGrid} />)
    expect(await screen.findByText(/Waiting for the robot to upload/)).toBeTruthy()
    status = 'done'
    await act(async () => { vi.advanceTimersByTime(2100) })
    await waitFor(() => expect(onGrid).toHaveBeenCalled())
    vi.useRealTimers()
  })

  it('re-scans a floor that has a map by default, with no pose to mark, and can scan from scratch instead', async () => {
    const rescan = { from_map: { id: 5, number: 4, map_id: 'floor2-v4' }, why_not: null }
    const robots = [{ ...ROBOTS[0], why_not_rescan: null }, { id: 3, name: 'Tug 3', why_not: null, why_not_rescan: 'not localised', battery: 70 }]
    const fetch = serve((url, options) => (url === '/api/map/versions/3/scans/' && !options.method
      ? { scans: [], robots, rescan } : { id: 9 }))
    render(<ScanPanel version={DRAFT} preview={preview} onGrid={() => {}} />)
    expect(await screen.findByText('Re-scan from map version 4')).toBeTruthy()
    expect(screen.getByRole('option', { name: 'Tug 3 (not localised)' }).disabled).toBe(true)
    expect(screen.queryByRole('button', { name: 'Mark where it stands' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Start re-scan' }))
    await waitFor(() => expect(fetch.mock.calls.some(c => c[1]?.method === 'POST')).toBe(true))
    expect(JSON.parse(fetch.mock.calls.find(c => c[1]?.method === 'POST')[1].body)).toEqual({ robot: 1, mode: 'explore', reason: '', rescan: true })

    fireEvent.click(screen.getByLabelText(/Scan from scratch/))
    expect(screen.getByRole('option', { name: 'Tug 3 (70 %)' }).disabled).toBe(false)   // a first scan needs no map
    expect(screen.getByRole('button', { name: 'Mark where it stands' })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Start scan' }))
    await waitFor(() => expect(fetch.mock.calls.filter(c => c[1]?.method === 'POST')).toHaveLength(2))
    expect(JSON.parse(fetch.mock.calls.filter(c => c[1]?.method === 'POST')[1][1].body).rescan).toBe(false)
  })

  it('lists a finished re-scan\'s differences on the map, and accepts one into the draft', async () => {
    const done = { id: 8, scan_id: 'def', robot_name: 'Tug 1', mode: 'explore', status: 'done', status_label: 'Done',
      started_at: '2026-12-18T10:00:00Z', from_map: { id: 5, number: 4 } }
    const diffs = [
      { id: 1, kind: 'added', label: 'New wall or object', area_m2: 0.25, centre: [3.2, 5.0], box: [3, 4.8, 3.5, 5.3], edges: [['C', 'D']], nodes: [], decision: 'pending' },
      { id: 2, kind: 'removed', label: 'Wall or object gone', area_m2: 0.06, centre: [5.0, 1.5], box: [5, 1.2, 5.1, 1.8], edges: [], nodes: [], decision: 'pending' },
    ]
    const detail = { ...done, from_map: { id: 5, number: 4, resolution_m: 0.1, origin: [0, 0, 0], width_cells: 100, height_cells: 60 },
      differences: diffs, comparison: { compared_m2: 58.2, new_area_m2: 0, dropped: 0 }, differences_png: PNG_30_20 }
    const onGrid = vi.fn()
    const fetch = serve((url, options) => {
      if (url === '/api/map/versions/3/scans/') return { scans: [done], robots: ROBOTS, rescan: { from_map: { id: 5, number: 4 }, why_not: null } }
      if (url === '/api/map/scans/8/') return detail
      if (url === '/api/map/scans/8/decide/') return { ...detail, differences: [{ ...diffs[0], decision: 'accepted' }, diffs[1]] }
      return {}
    })
    render(<ScanPanel version={DRAFT} preview={preview} onGrid={onGrid} />)
    expect(await screen.findByText(/2 changes found in the 58 m² it compared/)).toBeTruthy()
    expect(screen.getByText(/near edge C–D/)).toBeTruthy()
    expect(screen.getByTestId('differences')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Accept 1' }))
    await waitFor(() => expect(onGrid).toHaveBeenCalled())
    const [, options] = fetch.mock.calls.find(c => c[0] === '/api/map/scans/8/decide/')
    expect(JSON.parse(options.body)).toEqual({ ids: [1], decision: 'accepted', reason: '' })
    expect(await screen.findByText('accepted')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Accept 1' })).toBeNull()
  })
})
