import { Fragment, useCallback, useEffect, useState } from 'react'
import { ErrorText, buttonCls, inputCls, linkButtonCls } from '../../../shared/AppShell'
import { mapPoint } from '../../../shared/mapPoint'
import * as api from '../api'

// Scanning a floor with a robot (apps.map.scans, ICD Draft 4: Scanning a floor), under a draft's map on the Sites page
// (Scan, with Edit on).
// Before a scan: choose a robot standing on the floor and the mode, and optionally mark on the map where it stands and
// which way it faces (click where it is, then click the way it faces), so the scan comes out in the floor plan's frame.
// During one, the live view: the map so far, the robot, its trail coloured by Wi-Fi signal, and its progress, with
// Resume exploring, Finish and Throw away. The FMS never steers the robot: a person with it has the joystick.
//
// preview(props): draws the draft's map (components/Preview) with overlay, svgProps and extent. onGrid(): the scan's
// grid has gone into the draft.

const POLL_MS = 2000
const OPEN = ['starting', 'running', 'saving']
const PHASE = { exploring: 'exploring', driving: 'being driven', explored: 'explored: nothing left to explore',
  held: 'held: the joystick or a pause stopped it', saving: 'saving its map', uploading: 'uploading its map' }

// Width and height of a PNG from its base64 text (the IHDR chunk), so the map so far can be placed in metres.
export function pngSize(b64) {
  try {
    const bytes = atob(b64.slice(0, 32))
    const at = (i) => ((bytes.charCodeAt(i) << 24) | (bytes.charCodeAt(i + 1) << 16) | (bytes.charCodeAt(i + 2) << 8) | bytes.charCodeAt(i + 3)) >>> 0
    return { width: at(16), height: at(20) }
  } catch {
    return null
  }
}

export function signalColour(rssi) {
  if (rssi == null) return '#94a3b8'
  if (rssi >= -65) return '#16a34a'
  if (rssi >= -75) return '#f59e0b'
  return '#dc2626'
}

function ScanMap({ map }) {
  const size = map && pngSize(map.grid.png_base64)
  if (!size) return null
  const { resolution_m: res, origin } = map.grid
  return (
    <image data-testid="scan-map" href={`data:image/png;base64,${map.grid.png_base64}`} x={origin[0]}
      y={-(origin[1] + size.height * res)} width={size.width * res} height={size.height * res}
      preserveAspectRatio="none" opacity="0.85" style={{ imageRendering: 'pixelated' }} />
  )
}

function Robot({ x, y, theta, r, colour = '#7c3aed', label }) {
  if (x == null || y == null) return null
  return (
    <g>
      <circle cx={x} cy={-y} r={r * 3} fill={colour} fillOpacity="0.8"><title>{label}</title></circle>
      {theta != null && <line x1={x} y1={-y} x2={x + Math.cos(theta) * r * 7} y2={-(y + Math.sin(theta) * r * 7)}
        stroke={colour} strokeWidth={r} strokeLinecap="round" />}
    </g>
  )
}

function Trail({ trail, r }) {
  return trail.slice(1).map((p, i) => {
    const a = trail[i]
    return <line key={i} x1={a[1]} y1={-a[2]} x2={p[1]} y2={-p[2]} stroke={signalColour(p[3])} strokeWidth={r * 1.2}
      strokeLinecap="round"><title>{p[3] == null ? 'no Wi-Fi reading' : `Wi-Fi ${p[3]} dBm`}</title></line>
  })
}

function StartForm({ version, robots, preview, onStarted }) {
  const ready = robots.filter(r => !r.why_not)
  const [robot, setRobot] = useState('')
  const [mode, setMode] = useState('explore')
  const [marking, setMarking] = useState(false)
  const [pose, setPose] = useState(null)   // { x, y, theta }: theta null until the second click
  const [cursor, setCursor] = useState(null)
  const [reason, setReason] = useState('')
  const [error, setError] = useState('')
  useEffect(() => { if (!ready.some(r => String(r.id) === robot)) setRobot(ready[0] ? String(ready[0].id) : '') }, [robots]) // eslint-disable-line react-hooks/exhaustive-deps

  const svgProps = () => ({
    style: { cursor: 'crosshair' },
    onClick: (e) => {
      const p = mapPoint(e)
      if (!p) return
      if (!pose || pose.theta != null) setPose({ x: p.x, y: p.y, theta: null })
      else {
        setPose({ ...pose, theta: Math.atan2(p.y - pose.y, p.x - pose.x) })
        setMarking(false)
      }
    },
    onPointerMove: (e) => setCursor(mapPoint(e)),
  })
  const heading = pose && (pose.theta ?? (cursor ? Math.atan2(cursor.y - pose.y, cursor.x - pose.x) : null))
  const start = async (e) => {
    e.preventDefault()
    const marked = pose && pose.theta != null
    const res = await api.startScan(version.id, {
      robot: Number(robot), mode, reason,
      ...(marked ? { x_m: pose.x, y_m: pose.y, theta_rad: pose.theta } : {}),
    })
    if (!res.ok) return setError(res.error)
    setError('')
    onStarted(res.data)
  }
  return (
    <form onSubmit={start} className="space-y-2 text-sm text-muted">
      <p>A robot standing on this floor maps it. A person stays with it, with its joystick: the robot moves only while
        the joystick is connected, and the FMS never steers it. Its map goes into {`Draft ${version.id}`}, which keeps
        its route graph.</p>
      {robots.length ? (
        <label className="flex items-center gap-2"><span className="w-16 shrink-0">Robot</span>
          <select aria-label="Robot" className={`${inputCls} flex-1`} value={robot} onChange={e => setRobot(e.target.value)}>
            {robots.map(r => (
              <option key={r.id} value={r.id} disabled={!!r.why_not}>
                {r.name}{r.why_not ? ` (${r.why_not})` : r.battery != null ? ` (${Math.round(r.battery)} %)` : ''}
              </option>
            ))}
          </select>
        </label>
      ) : <p>No robot is on this floor or waiting for its first map.</p>}
      <fieldset className="flex gap-4">
        <label className="flex items-center gap-1">
          <input type="radio" name="scan-mode" checked={mode === 'explore'} onChange={() => setMode('explore')} />
          Explores by itself</label>
        <label className="flex items-center gap-1">
          <input type="radio" name="scan-mode" checked={mode === 'drive'} onChange={() => setMode('drive')} />
          Driven with the joystick</label>
      </fieldset>
      <div className="flex items-center gap-3">
        <button type="button" className={linkButtonCls} aria-pressed={marking}
          onClick={() => { setMarking(!marking); if (!marking) setPose(null) }}>
          {marking ? 'Stop marking' : 'Mark where it stands'}</button>
        {pose && pose.theta != null && (
          <span>at ({pose.x.toFixed(1)}, {pose.y.toFixed(1)}) facing {Math.round(pose.theta * 180 / Math.PI)}°{' '}
            <button type="button" className={linkButtonCls} onClick={() => setPose(null)}>clear</button></span>
        )}
      </div>
      {marking && (
        <>
          <p className="text-xs">{pose ? 'Now click the way it faces.' : 'Click where the robot stands.'}</p>
          {preview({
            svgProps, extent: pose ? [pose] : [],
            overlay: (r) => pose && <Robot x={pose.x} y={pose.y} theta={heading} r={r} colour="#0891b2" label="Where it stands" />,
          })}
        </>
      )}
      {!pose && !marking && <p className="text-xs">Not marked: the scan&apos;s frame starts wherever the robot stands.</p>}
      <input aria-label="Reason" placeholder="Why (for example: first scan of the ward)" className={`${inputCls} w-full`}
        value={reason} onChange={e => setReason(e.target.value)} />
      <ErrorText error={error} />
      <button type="submit" className={buttonCls} disabled={!robot || (pose && pose.theta == null)}>Start scan</button>
    </form>
  )
}

function LiveScan({ scan, preview, onChanged }) {
  const [error, setError] = useState('')
  const live = scan.live || {}
  const robot = live.robot || {}
  const progress = live.progress || {}
  const act = async (action) => {
    const reason = action === 'discard' ? window.prompt('Why throw this scan away?') : ''
    if (reason === null) return
    const res = await api.scanAction(scan.id, action, reason)
    if (!res.ok) return setError(res.error)
    setError('')
    onChanged()
  }
  const facts = [
    ['Robot', `${scan.robot_name}${robot.online ? '' : ' (no word for ' + (robot.silent_for_s ?? '?') + ' s)'}`],
    ['Status', `${scan.status_label}${progress.phase ? ': ' + (PHASE[progress.phase] || progress.phase) : ''}`],
    ['Mapped', progress.area_m2 != null ? `${Math.round(progress.area_m2)} m²` : '–'],
    ['Driven', progress.distance_m != null ? `${Math.round(progress.distance_m)} m` : '–'],
    ...(scan.mode === 'explore' ? [['Left to explore', progress.frontiers ?? '–']] : []),
    ['Battery', robot.battery != null ? `${Math.round(robot.battery)} %` : '–'],
    ['Wi-Fi', robot.wifi_rssi_dbm != null ? `${robot.wifi_rssi_dbm} dBm` : 'not reported'],
  ]
  const trailEnds = (scan.trail || []).map(p => ({ x: p[1], y: p[2] }))
  const map = live.map
  const size = map && pngSize(map.grid.png_base64)
  const mapEnds = size ? [{ x: map.grid.origin[0], y: map.grid.origin[1] },
    { x: map.grid.origin[0] + size.width * map.grid.resolution_m, y: map.grid.origin[1] + size.height * map.grid.resolution_m }] : []
  return (
    <div className="space-y-2 text-sm">
      <dl className="grid grid-cols-[8rem_1fr] gap-x-3 gap-y-1 text-primary">
        {facts.map(([k, v]) => <Fragment key={k}><dt className="text-muted">{k}</dt><dd>{v}</dd></Fragment>)}
      </dl>
      {preview({
        extent: [...mapEnds, ...trailEnds, ...(robot.x != null ? [{ x: robot.x, y: robot.y }] : [])],
        overlay: (r) => (
          <g data-testid="scan-overlay">
            <ScanMap map={map} />
            <Trail trail={scan.trail || []} r={r} />
            <Robot x={robot.x} y={robot.y} theta={robot.theta} r={r} label={scan.robot_name} />
          </g>
        ),
      })}
      <p className="text-xs text-muted">
        {map ? `Map so far from ${map.age_s} s ago. ` : 'No map from the robot yet. '}
        Trail: <span style={{ color: signalColour(-60) }}>good Wi-Fi</span>,{' '}
        <span style={{ color: signalColour(-70) }}>weak</span>, <span style={{ color: signalColour(-80) }}>poor</span>,{' '}
        <span style={{ color: signalColour(null) }}>no reading</span>.
      </p>
      <ErrorText error={error} />
      <div className="flex items-center gap-3">
        {scan.mode === 'explore' && scan.status === 'running' && progress.phase === 'held' && (
          <button className={buttonCls} onClick={() => act('resume')}>Resume exploring</button>
        )}
        {scan.status === 'running' && <button className={buttonCls} onClick={() => act('finish')}>Finish</button>}
        {scan.status === 'saving' && <span className="text-muted">Waiting for the robot to upload its map…</span>}
        <button className={`${linkButtonCls} text-danger`} onClick={() => act('discard')}>Throw away</button>
      </div>
    </div>
  )
}

export default function ScanPanel({ version, preview, onGrid }) {
  const [data, setData] = useState(null)
  const [scan, setScan] = useState(null)
  const [error, setError] = useState('')
  const load = useCallback(async () => {
    const res = await api.getScans(version.id)
    if (!res.ok) return setError(res.error)
    setData({ scans: res.data?.scans || [], robots: res.data?.robots || [] })
  }, [version.id])
  const open = data?.scans.find(s => OPEN.includes(s.status))
  useEffect(() => { setData(null); setScan(null); load() }, [load])
  useEffect(() => {   // the open scan, polled while it lasts; robots' availability otherwise
    let live = true
    const tick = async () => {
      if (open) {
        const res = await api.getScan(open.id)
        if (!live || !res.ok) return
        setScan(res.data)
        if (!OPEN.includes(res.data.status)) {
          load()
          if (res.data.status === 'done') onGrid()
        }
      } else load()
    }
    if (open) tick()
    const id = setInterval(tick, open ? POLL_MS : 5000)
    return () => { live = false; clearInterval(id) }
  }, [open?.id]) // eslint-disable-line react-hooks/exhaustive-deps
  if (!data) return <ErrorText error={error} />
  const last = data.scans.find(s => !OPEN.includes(s.status))
  return (
    <div className="space-y-3">
      <ErrorText error={error} />
      {open
        ? (scan?.id === open.id ? <LiveScan scan={scan} preview={preview} onChanged={load} /> : <p className="text-sm text-muted">Loading the scan…</p>)
        : <StartForm version={version} robots={data.robots} preview={preview} onStarted={load} />}
      {!open && last && (
        <p className="text-xs text-muted">
          Last scan: {last.robot_name}, {new Date(last.started_at).toLocaleString()}: {last.status_label.toLowerCase()}
          {last.why ? ` (${last.why})` : ''}.
        </p>
      )}
    </div>
  )
}
