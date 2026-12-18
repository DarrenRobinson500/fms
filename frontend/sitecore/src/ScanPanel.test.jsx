import { cleanup, act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ScanPanel, { pngSize, signalColour } from './components/ScanPanel'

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
    expect(screen.getByText(/held: the joystick or a pause stopped it/)).toBeTruthy()
    expect(screen.getByText('-71 dBm')).toBeTruthy()
    const map = screen.getByTestId('scan-map')
    expect([map.getAttribute('width'), map.getAttribute('height'), map.getAttribute('y')]).toEqual(['3', '2', '-2'])
    expect(screen.getByTestId('scan-overlay').querySelectorAll('line').length).toBeGreaterThanOrEqual(2)
    fireEvent.click(screen.getByRole('button', { name: 'Resume exploring' }))
    await waitFor(() => expect(fetch).toHaveBeenCalledWith('/api/map/scans/7/resume/', expect.objectContaining({ method: 'POST' })))
    fireEvent.click(screen.getByRole('button', { name: 'Finish' }))
    await waitFor(() => expect(fetch).toHaveBeenCalledWith('/api/map/scans/7/finish/', expect.objectContaining({ method: 'POST' })))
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
})
