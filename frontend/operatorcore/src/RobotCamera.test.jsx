import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import RobotCamera, { AlertPicture, TICK_MS, WATCH_MS, noCameraZone } from './components/RobotCamera'
import { posts, serve } from './testing'

const ROBOT = { id: 3, name: 'Tug 1', online: true, x: 1, y: 1 }
const WARD = { name: 'Ward 3', kind: 'no_camera', polygon: { coordinates: [[[0, 0], [2, 0], [2, 2], [0, 2], [0, 0]]] } }
const ASKED = '2026-12-19T10:00:00Z'

// A robot that answers each picture asked for at the next look, with `status`.
function robot(status = 'received', why = '') {
  const images = []
  const fetchMock = serve({
    'POST /api/fleet/robots/3/images/': () => {
      images.unshift({ id: images.length + 1, status: 'asked', reason: 'operator', asked_at: ASKED, x: 1, y: 1, why: '' })
      return [images[0], 202]
    },
    'GET /api/fleet/robots/3/images/': () => {
      const now = images.map(i => ({ ...i }))
      images.forEach(i => Object.assign(i, i.status === 'asked' ? { status, why } : {}))
      return now
    },
    ...Object.fromEntries(Array.from({ length: 99 }, (_, n) => [`GET /api/fleet/robot-images/${n + 1}/`,
      () => ({ ...images.find(i => i.id === n + 1), jpeg_base64: `pic${n + 1}` })])),
  })
  return fetchMock
}
const advance = (ms) => act(async () => { await vi.advanceTimersByTimeAsync(ms) })
const shown = () => screen.queryByRole('img', { name: 'What Tug 1 saw' })?.getAttribute('src')

describe("a robot's camera", () => {
  beforeEach(() => { vi.useFakeTimers(); localStorage.setItem('fleet_token', 'tok') })
  afterEach(() => { cleanup(); vi.useRealTimers(); vi.restoreAllMocks() })

  it('asks for one picture and shows it when it arrives', async () => {
    const fetchMock = robot()
    render(<RobotCamera robot={ROBOT} />)
    fireEvent.click(screen.getByRole('button', { name: 'What it sees' }))
    await advance(0)
    expect(screen.getByText('Waiting for the picture…')).toBeTruthy()
    await advance(TICK_MS)
    expect(shown()).toBe('data:image/jpeg;base64,pic1')
    expect(screen.queryByText('Waiting for the picture…')).toBeNull()
    await advance(TICK_MS * 5)
    expect(posts(fetchMock)).toHaveLength(1)
  })

  it('says why the robot refused', async () => {
    robot('failed', 'person detection not ready')
    render(<RobotCamera robot={ROBOT} />)
    fireEvent.click(screen.getByRole('button', { name: 'What it sees' }))
    await advance(TICK_MS)
    expect(screen.getByText('No picture: person detection not ready.')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'What it sees' }).disabled).toBe(false)
  })

  it('watches for a minute, a picture a second, then stops by itself', async () => {
    const fetchMock = robot()
    render(<RobotCamera robot={ROBOT} />)
    fireEvent.click(screen.getByRole('button', { name: 'Watch' }))
    await advance(TICK_MS * 10)
    expect(posts(fetchMock).length).toBeGreaterThanOrEqual(10)
    expect(screen.getByText('Watching…')).toBeTruthy()
    await advance(WATCH_MS)
    const asked = posts(fetchMock).length
    expect(asked).toBeLessThanOrEqual(61)
    expect(screen.queryByText('Watching…')).toBeNull()
    await advance(TICK_MS * 5)
    expect(posts(fetchMock)).toHaveLength(asked)
  })

  it('stops asking when the person stops watching', async () => {
    const fetchMock = robot()
    render(<RobotCamera robot={ROBOT} />)
    fireEvent.click(screen.getByRole('button', { name: 'Watch' }))
    await advance(TICK_MS * 3)
    fireEvent.click(screen.getByRole('button', { name: 'Stop watching' }))
    const asked = posts(fetchMock).length
    await advance(TICK_MS * 5)
    expect(posts(fetchMock)).toHaveLength(asked)
  })

  it('is off in a no-camera zone, and for a robot offline', async () => {
    robot()
    const { rerender } = render(<RobotCamera robot={ROBOT} zones={[WARD]} />)
    expect(screen.getByRole('button', { name: 'What it sees' }).disabled).toBe(true)
    expect(screen.getByText('It is in Ward 3, where pictures are not allowed.')).toBeTruthy()
    rerender(<RobotCamera robot={{ ...ROBOT, x: 5 }} zones={[WARD]} />)
    expect(screen.getByRole('button', { name: 'What it sees' }).disabled).toBe(false)
    rerender(<RobotCamera robot={{ ...ROBOT, x: 5, online: false }} zones={[WARD]} />)
    expect(screen.getByRole('button', { name: 'Watch' }).disabled).toBe(true)
    expect(noCameraZone(ROBOT, [{ ...WARD, kind: 'keep_out' }])).toBeUndefined()
    const hole = [[0.5, 0.5], [1.5, 0.5], [1.5, 1.5], [0.5, 1.5], [0.5, 0.5]]
    const holed = { ...WARD, polygon: { coordinates: [...WARD.polygon.coordinates, hole] } }
    expect(noCameraZone(ROBOT, [holed])).toBeUndefined()
    expect(noCameraZone({ ...ROBOT, x: 0.2 }, [holed])).toBe(holed)
    await advance(0)
  })

  it("opens an alert's picture only when asked to", async () => {
    const fetchMock = serve({ 'GET /api/fleet/robot-images/8/': { id: 8, jpeg_base64: 'pic8', asked_at: ASKED, reason: 'blocked', x: 1, y: 2 } })
    render(<AlertPicture id={8} name="Tug 1" />)
    expect(fetchMock).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'See what Tug 1 saw' }))
    await advance(0)
    expect(shown()).toBe('data:image/jpeg;base64,pic8')
    expect(screen.getByText(/sent because it was blocked/)).toBeTruthy()
  })
})
