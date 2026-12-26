import { useEffect, useRef, useState } from 'react'
import { ErrorText, buttonCls, linkButtonCls } from '../../../shared/AppShell'
import { askRobotImage, getRobotImage, getRobotImages } from '../api'

// What a robot's camera sees (ICD Camera; DOC-0014): still pictures, people blurred on the robot. "What it sees"
// asks for one; "Watch" asks for one a second for a minute and then stops by itself. One the robot sends by itself
// (blocked) while this is open is shown as it arrives. Every picture shown is in the audit log, so the last one
// from before is offered, not shown, until someone asks for it. After a refusal no old picture stays up: it could
// be taken for what the robot sees now.

export const TICK_MS = 1000
export const WATCH_MS = 60000
export const LOOK_MS = 3000   // how often to look for a picture the robot sent by itself

const time = (iso) => new Date(iso).toLocaleTimeString()

export function Picture({ image, name }) {
  return (
    <figure className="space-y-1">
      <img src={`data:image/jpeg;base64,${image.jpeg_base64}`} alt={`What ${name} saw`} className="w-full rounded border border-border" />
      <figcaption className="text-xs text-muted">
        {time(image.asked_at)}{image.x != null && image.y != null ? `, at (${image.x.toFixed(1)}, ${image.y.toFixed(1)})` : ''}
        {image.reason === 'blocked' ? ', sent because it was blocked' : ''}
      </figcaption>
    </figure>
  )
}

// An alert's picture, fetched when someone opens it. id: the alert's `picture`.
export function AlertPicture({ id, name }) {
  const [image, setImage] = useState(null)
  const [error, setError] = useState('')
  if (image) {
    return (
      <div className="mt-1 max-w-md">
        <Picture image={image} name={name} />
        <button className={linkButtonCls} onClick={() => setImage(null)}>Hide picture</button>
      </div>
    )
  }
  const show = async () => {
    const res = await getRobotImage(id)
    if (!res.ok) return setError(res.error)
    setError('')
    setImage(res.data)
  }
  return (
    <div>
      <button className={linkButtonCls} onClick={show}>See what {name} saw</button>
      <ErrorText error={error} />
    </div>
  )
}

function insideRing([x, y], ring) {
  let inside = false
  ring.forEach(([x1, y1], i) => {
    const [x2, y2] = ring[(i + 1) % ring.length]
    if ((y1 > y) !== (y2 > y) && x < ((x2 - x1) * (y - y1)) / (y2 - y1) + x1) inside = !inside
  })
  return inside
}

// Whether a point is in a polygon's outer ring and not in a hole in it.
const insidePolygon = (p, [outer = [], ...holes]) => insideRing(p, outer) && !holes.some(h => insideRing(p, h))

// The no_camera zone the robot is in, or undefined. The server and the robot each check too.
export const noCameraZone = (robot, zones = []) => (robot.x == null || robot.y == null ? undefined
  : zones.find(z => z.kind === 'no_camera' && insidePolygon([robot.x, robot.y], z.polygon.coordinates)))

// Give it key={robot.id}: each robot starts afresh.
export default function RobotCamera({ robot, zones }) {
  const [image, setImage] = useState(null)
  const [last, setLast] = useState(null)         // the newest picture already there, offered
  const [mode, setMode] = useState('idle')       // idle, one (waiting for a picture) or watch
  const [error, setError] = useState('')
  const follow = useRef({ first: null, shown: 0, until: 0 })   // first: the first picture asked for here

  const seen = useRef(null)   // the newest picture received that is known here; null until the first look

  const show = (full) => {
    seen.current = Math.max(seen.current ?? 0, full.id)
    setLast(full)
    setImage(full)
  }

  // While nothing is asked for here: what is already there, then any picture the robot sends by itself.
  useEffect(() => {
    if (mode !== 'idle') return undefined
    let live = true
    let busy = false
    const look = async () => {
      if (busy) return
      busy = true
      try {
        const res = await getRobotImages(robot.id)
        if (!live || !res.ok) return
        const received = (res.data || []).filter(i => i.status === 'received')   // newest first
        if (seen.current === null) {
          seen.current = received[0]?.id ?? 0
          setLast(received[0] || null)
          return
        }
        const sent = received.find(i => i.reason === 'blocked' && i.id > seen.current)
        if (!sent) return
        const full = await getRobotImage(sent.id)
        if (!live || !full.ok) return
        setError('')
        show(full.data)
      } finally {
        busy = false
      }
    }
    look()
    const timer = setInterval(look, LOOK_MS)
    return () => {
      live = false
      clearInterval(timer)
    }
  }, [mode, robot.id])

  useEffect(() => {
    if (mode === 'idle') return undefined
    let live = true
    let busy = false
    const f = follow.current
    const stop = (why = '') => { setError(why); setMode('idle') }
    const refused = (why) => { setImage(null); stop(why) }
    const ask = async () => {
      const res = await askRobotImage(robot.id)
      if (!live) return false
      if (!res.ok) { refused(res.error); return false }
      f.first ??= res.data.id
      return true
    }
    const look = async () => {
      const res = await getRobotImages(robot.id)
      if (!live) return
      if (!res.ok) return stop(res.error)
      const mine = res.data.filter(i => i.id >= f.first)   // newest first
      const arrived = mine.find(i => i.status === 'received')
      if (arrived && arrived.id > f.shown) {
        const full = await getRobotImage(arrived.id)
        if (!live) return
        if (!full.ok) return stop(full.error)
        f.shown = arrived.id
        show(full.data)
      }
      const failed = mine.find(i => i.status === 'failed' && i.reason !== 'blocked' && i.id > f.shown)
      if (failed) return refused(`No picture: ${failed.why}.`)
      const over = mode === 'one' || Date.now() >= f.until
      if (over && !mine.some(i => i.status === 'asked' && i.id > f.shown)) stop()
    }
    const tick = async (starting) => {
      if (busy) return
      busy = true
      try {
        const asking = starting || (mode === 'watch' && Date.now() < f.until)
        if (!asking || await ask()) await look()
      } finally {
        busy = false
      }
    }
    tick(true)
    const timer = setInterval(() => tick(false), TICK_MS)
    return () => {
      live = false
      clearInterval(timer)
    }
  }, [mode, robot.id])

  const start = (next) => {
    follow.current = { first: null, shown: 0, until: Date.now() + WATCH_MS }
    setError('')
    setMode(next)
  }
  const showLast = async () => {
    const res = await getRobotImage(last.id)
    if (!res.ok) return setError(res.error)
    setImage(res.data)
  }
  const zone = noCameraZone(robot, zones)
  const off = !robot.online || !!zone
  return (
    <section aria-label={`${robot.name}'s camera`} className="px-2 pb-2 space-y-2 text-sm">
      <div className="flex items-center gap-3">
        <button className={buttonCls} disabled={off || mode !== 'idle'} onClick={() => start('one')}>What it sees</button>
        {mode === 'watch'
          ? <button className={linkButtonCls} onClick={() => setMode('idle')}>Stop watching</button>
          : <button className={`${linkButtonCls} disabled:opacity-50`} disabled={off || mode !== 'idle'} onClick={() => start('watch')}
            title="A picture a second, for a minute">Watch</button>}
        {mode !== 'idle' && <span className="text-xs text-muted">{mode === 'watch' ? 'Watching…' : 'Waiting for the picture…'}</span>}
      </div>
      {zone && <p className="text-xs text-muted">It is in {zone.name}, where pictures are not allowed.</p>}
      <ErrorText error={error} />
      {image ? <Picture image={image} name={robot.name} />
        : last && mode === 'idle' && <button className={linkButtonCls} onClick={showLast}>Show the last picture ({time(last.asked_at)})</button>}
    </section>
  )
}
