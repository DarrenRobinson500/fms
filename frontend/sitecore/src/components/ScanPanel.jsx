import { Fragment, useCallback, useEffect, useState } from 'react'
import { ErrorText, buttonCls, inputCls, linkButtonCls } from '../../../shared/AppShell'
import { mapPoint } from '../../../shared/mapPoint'
import * as api from '../api'
import { versionLabel } from './Preview'

// Scanning a floor with a robot (apps.map.scans, ICD Draft 4: Scanning a floor), under a draft's map on the Sites page
// (Scan, with Edit on).
// Before a scan: choose a robot standing on the floor and the mode, and optionally mark on the map where it stands and
// which way it faces (click where it is, then click the way it faces), so the scan comes out in the floor plan's frame.
// The pose can be typed, or the clicks corrected by typing: clicks were 0.3 m and 2.3 degrees out on 18 December 2026.
// During one, the live view: the map so far, the robot, its trail coloured by Wi-Fi signal, and its progress, with
// Resume exploring, Finish and Throw away. The FMS never steers the robot: a person with it has the joystick. The
// person may send it a goal (ICD Draft 6): tap the map so far and choose Explore over there (exploreToward), or Back to
// start (returnToStart); the robot plans and drives there itself. The goal is drawn until the robot reports it done or
// failed, and a failed one shows the robot's reason.
// A floor with a published map is re-scanned (ICD Draft 6): the robot starts from where it is on that map, so there is
// no pose to mark, and afterwards its differences from the map are listed and drawn, each to accept or reject; the
// draft's grid is the map with the accepted ones. A first scan, from scratch, can still be chosen there.
//
// preview(props): draws the draft's map (components/Preview) with overlay, svgProps and extent. onGrid(): the scan's
// grid has gone into the draft.

const POLL_MS = 2000
const OPEN = ['starting', 'running', 'saving']
const PHASE = { exploring: 'exploring', driving: 'being driven', explored: 'explored: nothing left to explore',
  travelling: 'driving itself to a point', waiting: 'waiting', held: 'held: its joystick dropped out',
  lowBattery: 'stopped: low battery', timeUp: 'stopped: time limit reached', saving: 'saving its map', uploading: 'uploading its map' }
// What the person with the robot does next, once it has stopped (ICD Draft 6, the scan entry's phases).
const FINISH = 'Finish to keep the map so far, or throw it away.'
const NEXT = {
  explored: 'Drive it with the joystick into anything it missed, then Finish.',
  waiting: `Drive it with the joystick, or ${FINISH}`,
  held: 'Reconnect the joystick, then move the stick to carry on.',
  lowBattery: `It will not explore any further. Drive it back with the joystick before the battery runs out. ${FINISH} Then charge it.`,
  timeUp: `It will not explore any further, but the joystick still moves it. ${FINISH}`,
}
const CAN_RESUME = ['held', 'waiting']
const STOPPED = ['lowBattery', 'timeUp', 'saving', 'uploading']   // no goals: it will not drive itself any more
const GOAL = { exploreToward: 'over there', returnToStart: 'back to the start' }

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

function Flag({ x, y, r, colour, label }) {
  return (
    <g data-testid="scan-goal">
      <line x1={x} y1={-y} x2={x} y2={-(y + r * 10)} stroke={colour} strokeWidth={r * 0.8} />
      <path d={`M${x},${-(y + r * 10)} l${r * 6},${r * 2.5} l${-r * 6},${r * 2.5} z`} fill={colour} />
      <circle cx={x} cy={-y} r={r * 1.5} fill={colour}><title>{label}</title></circle>
    </g>
  )
}

// What the robot made of the last goal, for the person: under way, done, or why not.
function goalText(goal) {
  const where = GOAL[goal.type]
  if (goal.status === 'FINISHED') return `It got ${where}.`
  if (goal.status === 'FAILED') return `It did not go ${where}${goal.why ? `: ${goal.why}` : ''}.`
  return goal.status === 'RUNNING' ? `Driving itself ${where}…` : `Asked to go ${where}…`
}

function Trail({ trail, r }) {
  return trail.slice(1).map((p, i) => {
    const a = trail[i]
    return <line key={i} x1={a[1]} y1={-a[2]} x2={p[1]} y2={-p[2]} stroke={signalColour(p[3])} strokeWidth={r * 1.2}
      strokeLinecap="round"><title>{p[3] == null ? 'no Wi-Fi reading' : `Wi-Fi ${p[3]} dBm`}</title></line>
  })
}

const DEG = 180 / Math.PI

// The starting pose as typed: x and y in metres, facing in degrees (0 along x, anticlockwise). Each box keeps what was
// typed until it is a number, so a half-typed "-" or "6." does not jump.
function PoseFields({ pose, onChange, onTyping }) {
  const shown = (v, digits) => (v == null ? '' : String(Number(v.toFixed(digits))))
  const [text, setText] = useState({ x: '', y: '', deg: '' })
  useEffect(() => {
    setText({ x: shown(pose?.x, 2), y: shown(pose?.y, 2), deg: pose?.theta == null ? '' : shown(pose.theta * DEG, 1) })
  }, [pose?.x, pose?.y, pose?.theta])
  const edit = (field) => (e) => {
    const next = { ...text, [field]: e.target.value }
    setText(next)
    const [x, y, deg] = [next.x, next.y, next.deg].map(v => (v.trim() === '' ? NaN : Number(v)))
    const whole = [x, y, deg].every(Number.isFinite)
    onTyping(!whole && Object.values(next).some(v => v.trim() !== ''))   // part typed: not yet a pose to send
    if (whole) onChange({ x, y, theta: Math.atan2(Math.sin(deg / DEG), Math.cos(deg / DEG)) })
  }
  const box = (field, label, unit) => (
    <label className="flex items-center gap-1">{label}
      <input aria-label={`Starting ${label}`} inputMode="decimal" className={`${inputCls} w-20`} value={text[field]}
        onChange={edit(field)} />{unit}</label>
  )
  return (
    <div className="flex flex-wrap items-center gap-3">
      {box('x', 'x', 'm')}{box('y', 'y', 'm')}{box('deg', 'facing', '°')}
    </div>
  )
}

function StartForm({ version, robots, rescan, preview, onStarted }) {
  const canRescan = !!rescan?.from_map && !rescan.why_not
  const [kind, setKind] = useState(canRescan ? 'rescan' : 'first')
  const blocked = (r) => r.why_not || (kind === 'rescan' ? r.why_not_rescan : null)
  const ready = robots.filter(r => !blocked(r))
  const [robot, setRobot] = useState('')
  const [mode, setMode] = useState('explore')
  const [marking, setMarking] = useState(false)
  const [pose, setPose] = useState(null)   // { x, y, theta }: theta null until the second click
  const [typing, setTyping] = useState(false)   // a pose part typed, not yet whole
  const [cursor, setCursor] = useState(null)
  const [reason, setReason] = useState('')
  const [error, setError] = useState('')
  useEffect(() => { if (!ready.some(r => String(r.id) === robot)) setRobot(ready[0] ? String(ready[0].id) : '') }, [robots, kind]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (!canRescan) setKind('first') }, [canRescan])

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
    const marked = kind === 'first' && pose && pose.theta != null
    const res = await api.startScan(version.id, {
      robot: Number(robot), mode, reason,
      ...(rescan?.from_map ? { rescan: kind === 'rescan' } : {}),
      ...(marked ? { x_m: pose.x, y_m: pose.y, theta_rad: pose.theta } : {}),
    })
    if (!res.ok) return setError(res.error)
    setError('')
    onStarted(res.data)
  }
  return (
    <form onSubmit={start} className="space-y-2 text-sm text-muted">
      {rescan?.from_map && (
        <fieldset className="space-y-1">
          <label className="flex items-start gap-1">
            <input type="radio" name="scan-kind" className="mt-1" checked={kind === 'rescan'} disabled={!canRescan}
              onChange={() => setKind('rescan')} />
            <span><span className="text-primary">Re-scan from map version {rescan.from_map.number}</span>: the robot starts
              from where it is on that map. You then see what has changed, and accept or reject each change.
              {rescan.why_not && <span className="block text-xs">Not now: {rescan.why_not}.</span>}</span></label>
          <label className="flex items-start gap-1">
            <input type="radio" name="scan-kind" className="mt-1" checked={kind === 'first'} onChange={() => setKind('first')} />
            <span><span className="text-primary">Scan from scratch</span>: a whole new map, for a floor that has been
              rebuilt.</span></label>
        </fieldset>
      )}
      <p>A robot standing on this floor maps it. A person stays with it, with its joystick: the robot moves only while
        the joystick is connected, and the FMS never steers it. {kind === 'rescan'
        ? `What it finds changed is listed here afterwards; the changes you accept go into ${versionLabel(version)}.`
        : `Its map goes into ${versionLabel(version)}, which keeps its route graph.`}</p>
      {robots.length ? (
        <label className="flex items-center gap-2"><span className="w-16 shrink-0">Robot</span>
          <select aria-label="Robot" className={`${inputCls} flex-1`} value={robot} onChange={e => setRobot(e.target.value)}>
            {robots.map(r => (
              <option key={r.id} value={r.id} disabled={!!blocked(r)}>
                {r.name}{blocked(r) ? ` (${blocked(r)})` : r.battery != null ? ` (${Math.round(r.battery)} %)` : ''}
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
      {kind === 'first' && (<>
      <div className="flex items-center gap-3">
        <button type="button" className={linkButtonCls} aria-pressed={marking}
          onClick={() => { setMarking(!marking); if (!marking) setPose(null) }}>
          {marking ? 'Stop marking' : 'Mark where it stands'}</button>
        {pose && pose.theta != null && (
          <button type="button" className={linkButtonCls} onClick={() => { setPose(null); setTyping(false) }}>clear</button>
        )}
      </div>
      <PoseFields pose={pose} onChange={setPose} onTyping={setTyping} />
      {marking && (
        <>
          <p className="text-xs">{pose ? 'Now click the way it faces.' : 'Click where the robot stands.'}</p>
          {preview({
            svgProps, extent: pose ? [pose] : [],
            overlay: (r) => pose && <Robot x={pose.x} y={pose.y} theta={heading} r={r} colour="#0891b2" label="Where it stands" />,
          })}
        </>
      )}
      {!pose && !marking && <p className="text-xs">Not marked: the scan&apos;s frame starts wherever the robot stands. Mark it
        on the map, or type it if you know it exactly (a charger&apos;s spot, say).</p>}
      </>)}
      <input aria-label="Reason" placeholder="Why (for example: first scan of the ward)" className={`${inputCls} w-full`}
        value={reason} onChange={e => setReason(e.target.value)} />
      <ErrorText error={error} />
      <button type="submit" className={buttonCls} disabled={!robot || (kind === 'first' && (typing || (pose && pose.theta == null)))}>
        {kind === 'rescan' ? 'Start re-scan' : 'Start scan'}</button>
    </form>
  )
}

function LiveScan({ scan, preview, onChanged }) {
  const [error, setError] = useState('')
  const [point, setPoint] = useState(null)   // a point tapped on the map, not yet sent
  const live = scan.live || {}
  const robot = live.robot || {}
  const progress = live.progress || {}
  const goal = live.goal
  const canGoal = scan.status === 'running' && !STOPPED.includes(progress.phase)
  const goalOpen = goal && !['FINISHED', 'FAILED'].includes(goal.status)
  const send = async (body) => {
    const res = await api.scanGoal(scan.id, body)
    if (!res.ok) return setError(res.error)
    setError('')
    setPoint(null)
    onChanged()
  }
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
        ...(canGoal ? { svgProps: () => ({ style: { cursor: 'crosshair' }, onClick: (e) => setPoint(mapPoint(e)) }) } : {}),
        overlay: (r) => (
          <g data-testid="scan-overlay">
            <ScanMap map={map} />
            <Trail trail={scan.trail || []} r={r} />
            {goalOpen && goal.x != null && <Flag x={goal.x} y={goal.y} r={r} colour="#0891b2" label={`Goal: ${GOAL[goal.type]}`} />}
            {point && <Flag x={point.x} y={point.y} r={r} colour="#94a3b8" label="Tapped: not sent" />}
            <Robot x={robot.x} y={robot.y} theta={robot.theta} r={r} label={scan.robot_name} />
          </g>
        ),
      })}
      {canGoal && (point
        ? <div className="flex items-center gap-3 text-sm">
            <span className="text-muted">At ({point.x.toFixed(1)}, {point.y.toFixed(1)}):</span>
            <button className={buttonCls} onClick={() => send({ goal: 'toward', x: point.x, y: point.y })}>Explore over there</button>
            <button className={linkButtonCls} onClick={() => setPoint(null)}>Cancel</button>
          </div>
        : <p className="text-xs text-muted">Tap the map to send the robot somewhere. It drives there itself; the joystick
            still takes over at any time.</p>)}
      {goal && <p role="status" className={goal.status === 'FAILED' ? 'text-warning' : 'text-muted'}>{goalText(goal)}</p>}
      <p className="text-xs text-muted">
        {map ? `Map so far from ${map.age_s} s ago. ` : 'No map from the robot yet. '}
        Trail: <span style={{ color: signalColour(-60) }}>good Wi-Fi</span>,{' '}
        <span style={{ color: signalColour(-70) }}>weak</span>, <span style={{ color: signalColour(-80) }}>poor</span>,{' '}
        <span style={{ color: signalColour(null) }}>no reading</span>.
      </p>
      {scan.status === 'running' && NEXT[progress.phase] && (
        <p role="status" className={['lowBattery', 'timeUp'].includes(progress.phase) ? 'text-warning font-medium' : 'text-muted'}>
          {NEXT[progress.phase]}{scan.mode === 'explore' && CAN_RESUME.includes(progress.phase) && ' Or press Resume exploring.'}</p>
      )}
      <ErrorText error={error} />
      <div className="flex items-center gap-3">
        {scan.mode === 'explore' && scan.status === 'running' && CAN_RESUME.includes(progress.phase) && (
          <button className={buttonCls} onClick={() => act('resume')}>Resume exploring</button>
        )}
        {canGoal && <button className={buttonCls} onClick={() => send({ goal: 'start' })}>Back to start</button>}
        {scan.status === 'running' && <button className={buttonCls} onClick={() => act('finish')}>Finish</button>}
        {scan.status === 'saving' && <span className="text-muted">Waiting for the robot to upload its map…</span>}
        <button className={`${linkButtonCls} text-danger`} onClick={() => act('discard')}>Throw away</button>
      </div>
    </div>
  )
}

const DECISION = { pending: 'to decide', accepted: 'accepted', rejected: 'rejected' }

function DifferencesMap({ scan }) {
  const m = scan.from_map
  if (!m || !scan.differences_png) return null
  return (
    <image data-testid="differences" href={`data:image/png;base64,${scan.differences_png}`} x={m.origin[0]}
      y={-(m.origin[1] + m.height_cells * m.resolution_m)} width={m.width_cells * m.resolution_m}
      height={m.height_cells * m.resolution_m} preserveAspectRatio="none" style={{ imageRendering: 'pixelated' }} />
  )
}

function Differences({ scanId, preview, onGrid, canDecide = true }) {
  const [scan, setScan] = useState(null)
  const [chosen, setChosen] = useState(null)
  const [error, setError] = useState('')
  useEffect(() => {
    let live = true
    api.getScan(scanId).then(res => { if (live) res.ok ? setScan(res.data) : setError(res.error) })
    return () => { live = false }
  }, [scanId])
  if (!scan) return <ErrorText error={error} />
  const decide = async (ids, decision) => {
    const res = await api.decideScan(scan.id, ids, decision)
    if (!res.ok) return setError(res.error)
    setError('')
    setScan({ ...scan, ...res.data })
    onGrid()
  }
  const list = scan.differences || []
  const pending = list.filter(d => d.decision === 'pending').map(d => d.id)
  const c = scan.comparison || {}
  const where = (d) => [d.edges.length ? `near edge${d.edges.length > 1 ? 's' : ''} ${d.edges.map(e => e.join('–')).join(', ')}` : '',
    d.nodes.length ? `near ${d.nodes.join(', ')}` : ''].filter(Boolean).join('; ')
  return (
    <div className="space-y-2 text-sm" aria-label="Differences">
      <p className="text-muted">
        Re-scan by {scan.robot_name} from map version {scan.from_map?.number}: {list.length
          ? `${list.length} change${list.length > 1 ? 's' : ''} found`
          : 'no changes found'} in the {Math.round(c.compared_m2 ?? 0)} m² it compared.
        {c.new_area_m2 > 0 && ` It also saw ${Math.round(c.new_area_m2)} m² the map has nothing for, which a re-scan does not add.`}
        {c.dropped > 0 && ` ${c.dropped} smaller change(s) are not listed.`}
      </p>
      {list.length > 0 && preview({
        extent: list.flatMap(d => [{ x: d.box[0], y: d.box[1] }, { x: d.box[2], y: d.box[3] }]),
        overlay: (r) => (
          <g data-testid="differences-overlay">
            <DifferencesMap scan={scan} />
            {list.map(d => (
              <g key={d.id} onClick={() => setChosen(d.id)} style={{ cursor: 'pointer' }}>
                <rect x={d.box[0] - r * 2} y={-(d.box[3] + r * 2)} width={d.box[2] - d.box[0] + r * 4}
                  height={d.box[3] - d.box[1] + r * 4} fill="none" strokeWidth={chosen === d.id ? r * 1.5 : r * 0.6}
                  stroke={d.kind === 'added' ? '#dc2626' : '#2563eb'} strokeDasharray={d.decision === 'rejected' ? `${r * 2}` : undefined} />
                <text x={d.box[2] + r * 3} y={-(d.box[3] + r * 3)} fontSize={r * 12} fill="#0f172a">{d.id}</text>
              </g>
            ))}
          </g>
        ),
      })}
      {list.length > 0 && (
        <>
          <p className="text-xs text-muted"><span style={{ color: '#dc2626' }}>Red</span>: new wall or object.{' '}
            <span style={{ color: '#2563eb' }}>Blue</span>: wall or object gone. Accepted changes go into the draft&apos;s map.</p>
          <table className="w-full text-left">
            <tbody>
              {list.map(d => (
                <tr key={d.id} className={chosen === d.id ? 'bg-surface-hover' : ''} onClick={() => setChosen(d.id)}>
                  <td className="pr-2 align-top">{d.id}</td>
                  <td className="pr-2 align-top">
                    <span className="text-primary">{d.label}</span>, {d.area_m2 < 1 ? d.area_m2.toFixed(2) : Math.round(d.area_m2)} m²
                    at ({d.centre[0].toFixed(1)}, {d.centre[1].toFixed(1)}){where(d) ? `, ${where(d)}` : ''}
                  </td>
                  <td className={`pr-2 align-top ${d.decision === 'pending' ? 'text-warning font-medium' : 'text-muted'}`}>{DECISION[d.decision]}</td>
                  {canDecide && <td className="align-top whitespace-nowrap">
                    {d.decision !== 'accepted' && <button className={linkButtonCls} onClick={() => decide([d.id], 'accepted')}
                      aria-label={`Accept ${d.id}`}>Accept</button>}{' '}
                    {d.decision !== 'rejected' && <button className={linkButtonCls} onClick={() => decide([d.id], 'rejected')}
                      aria-label={`Reject ${d.id}`}>Reject</button>}
                  </td>}
                </tr>
              ))}
            </tbody>
          </table>
          {canDecide && pending.length > 1 && (
            <div className="flex gap-3">
              <button className={buttonCls} onClick={() => decide(pending, 'accepted')}>Accept the {pending.length} left</button>
              <button className={linkButtonCls} onClick={() => decide(pending, 'rejected')}>Reject the {pending.length} left</button>
            </div>
          )}
        </>
      )}
      <ErrorText error={error} />
    </div>
  )
}

// A draft's latest finished re-scan, shown on the floor's page without Edit: what it found, drawn on the map, each
// change to accept or reject (canDecide). Highlighted while any is still to decide; nothing if there is none.
export function ReScanResults({ version, preview, onGrid, canDecide }) {
  const [scan, setScan] = useState(null)
  const [pending, setPending] = useState(0)
  const load = useCallback(async () => {
    const res = await api.getScans(version.id)
    const last = res.ok && (res.data?.scans || []).find(s => !OPEN.includes(s.status))
    setScan(last && last.status === 'done' && last.from_map ? last : null)
  }, [version.id])
  useEffect(() => { setScan(null); load() }, [load])
  useEffect(() => {
    if (!scan) return
    let live = true
    api.getScan(scan.id).then(res => {
      if (live && res.ok) setPending((res.data.differences || []).filter(d => d.decision === 'pending').length)
    })
    return () => { live = false }
  }, [scan])
  if (!scan) return null
  const decided = () => { onGrid(); api.getScan(scan.id).then(res => {
    if (res.ok) setPending((res.data.differences || []).filter(d => d.decision === 'pending').length)
  }) }
  return (
    <section aria-label="Re-scan results"
      className={`rounded-lg border p-4 space-y-2 ${pending ? 'border-warning bg-warning/5' : 'border-border'}`}>
      <h3 className="text-sm font-semibold text-primary">
        Re-scan results{pending ? ` · ${pending} change${pending > 1 ? 's' : ''} to decide` : ' · all decided'}
      </h3>
      <Differences key={scan.id} scanId={scan.id} preview={preview} onGrid={decided} canDecide={canDecide} />
    </section>
  )
}

export default function ScanPanel({ version, preview, onGrid }) {
  const [data, setData] = useState(null)
  const [scan, setScan] = useState(null)
  const [error, setError] = useState('')
  const load = useCallback(async () => {
    const res = await api.getScans(version.id)
    if (!res.ok) return setError(res.error)
    setData({ scans: res.data?.scans || [], robots: res.data?.robots || [], rescan: res.data?.rescan || null })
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
  const changed = async () => {   // what was asked for shows at once, not at the next poll
    load()
    const res = await api.getScan(open.id)
    if (res.ok && OPEN.includes(res.data.status)) setScan(res.data)
  }
  const last = data.scans.find(s => !OPEN.includes(s.status))
  return (
    <div className="space-y-3">
      <ErrorText error={error} />
      {open
        ? (scan?.id === open.id ? <LiveScan scan={scan} preview={preview} onChanged={changed} /> : <p className="text-sm text-muted">Loading the scan…</p>)
        : <StartForm version={version} robots={data.robots} rescan={data.rescan} preview={preview} onStarted={load} />}
      {!open && last?.from_map && last.status === 'done' && <Differences scanId={last.id} preview={preview} onGrid={onGrid} />}
      {!open && last && (
        <p className="text-xs text-muted">
          Last scan: {last.robot_name}, {new Date(last.started_at).toLocaleString()}: {last.status_label.toLowerCase()}
          {last.why ? ` (${last.why})` : ''}.
        </p>
      )}
    </div>
  )
}
