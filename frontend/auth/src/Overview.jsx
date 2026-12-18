import { useEffect, useState } from 'react'
import { APPS, clearAuth, request, withHandoff } from '../../shared/auth'

// The home page after sign-in, as blue's system map: the whole FMS in one picture. Apps the person may open
// are dark links; built apps they may not open look the same but are not links; planned ones are dashed.
// Below them, the fleet engine (server processes, each with whether it is up), all three in one frame: the
// fleet server, which serves the apps to the browser and runs the engine. Then what lies outside the FMS,
// with the main flow drawn between them. The Interface Control Document (ICD) sits on the line between the
// FMS and the robots, and under it the robot software, layer by layer, with who owns each and when (from the
// Robot software plan). The ICD and the robot computer's specification open in Documents. Figures come from
// /api/fleet/overview/, kept to the person's scope, and refresh every OVERVIEW_REFRESH_MS. Coordinates are
// the design's, in one SVG that scales to the window.

export const OVERVIEW_REFRESH_MS = 10000
const WIDTH = 1152
// Everything below is drawn FRAME_TOP lower, under the fleet server frame's label; the frame holds the first
// three bands, which are inset (INSET) inside it.
const FRAME_TOP = 48
const FRAME_BOTTOM = 672
const INSET = 16
const HEIGHT = 1304 + FRAME_TOP
const ACCENT = '#0f766e'
// The width of the summary shown when the pointer is over a box, in screen pixels.
const HINT_WIDTH = 280

const BANDS = [
  { label: 'Run the fleet', y: 208, h: 184, fill: '#f1f5f9', inset: true },
  { label: 'Set up', y: 0, h: 184, fill: '#f1f5f9', inset: true },
  { label: 'Fleet engine · runs in the background', y: 488, h: 168, stroke: '#cbd5e1', inset: true },
  { label: 'Outside the FMS', y: 752, h: 168, stroke: '#cbd5e1', dashed: true },
  { label: 'Robot software', y: 1096, h: 208, stroke: '#cbd5e1', dashed: true },
]

// Documents the picture links to, by reference (a reference keeps working when a document is renamed).
const ICD_REF = 'DOC-0002'
const COMPUTE_SPEC_REF = 'DOC-0003'

const ICD_CARD = {
  ref: ICD_REF, title: 'Interface Control Document (ICD)', x: 48, y: 952, w: 1056, h: 96,
  hint: 'The agreement between the robots and the FMS: every VDA 5050 message, its timing and what each side does. Both sides are built and tested against it.',
  desc: 'VDA 5050 2.1 over MQTT: every message, timing and behaviour between the robots and the FMS',
  status: 'The contract both sides build and test against · version 1 frozen January 2027',
}

// The robot's software from the top (the FMS's side) down to the hardware, then what it runs on. Dates are
// the Robot software plan's. `built`: Nitro has built it in amr and it runs in Gazebo against this FMS (Gate B,
// 12 December 2026), not yet on the robot's own computer.
const ROBOT_CARDS = [
  { title: 'VDA 5050 adapter', built: true, hint: "The robot's side of the ICD. It turns FMS orders into Nav2 goals and actions, reports the robot's state twice a second, and stops the robot if the FMS heartbeat stops. Built in amr; runs on the Nitro, driving a Gazebo robot on this FMS's jobs.", desc: 'Orders to Nav2 goals, state at 2 Hz, heartbeat stop', status: 'Built · in simulation (Gate B, 12 Dec 2026)', x: 876, y: 1144 },
  { title: 'Autonomy · ROS 2 and Nav2', built: true, hint: 'How the robot gets around on its own: it knows where it is on the map, plans a path, avoids obstacles and docks to charge. Built on ROS 2 and Nav2; runs on the Nitro, in Gazebo, with docking still to come.', desc: 'Localisation, paths, obstacles, docking', status: 'Built · in simulation (Gate B, 12 Dec 2026)', x: 600, y: 1144 },
  { title: 'Firmware · STM32H7', hint: "The small program on the robot's microcontroller: drives the motors, measures wheel travel, reads the IMU and battery, and stops the robot if the main computer goes quiet for 200 ms.", desc: 'Drives, odometry, IMU, battery, 200 ms watchdog', status: 'From Feb 2027', x: 324, y: 1144 },
  { title: 'Safety · hardwired', hint: 'Safety done in wiring, not software: E-stops, bumpers, a speed cap and the UV-C lamp cut-off act directly, whatever the software does.', desc: 'E-stops, bumpers, speed cap, UV-C lamp cut-off', status: 'Apr 2027', x: 48, y: 1144 },
]
// Under the layers, a plain link to the AMR Onboard Compute Specification.
const COMPUTER_LINK = { ref: COMPUTE_SPEC_REF, lead: 'Robot computer:', text: 'AMR Onboard Compute Specification', x: 48, y: 1256 }

// Between the robot's layers: [x1, y1, x2, y2, what it carries, dashed]. Dashed where a side is still planned.
const ROBOT_FLOWS = [
  [875, 1176, 829, 1176, 'From the VDA 5050 adapter to Nav2: goals and actions', false],
  [829, 1208, 875, 1208, 'From Nav2 to the VDA 5050 adapter: progress and position', false],
  [599, 1176, 553, 1176, 'From Nav2 to the firmware: velocity commands', true],
  [553, 1208, 599, 1208, 'From the firmware to Nav2: odometry, IMU and battery', true],
  [277, 1192, 323, 1192, 'From the safety chain to the firmware: its state, mirrored', true],
]

const APP_CARDS = [
  // Five to a row, as the engine's: the run-the-fleet apps, then the two ordering screens, mock-ups for now.
  { app: 'operator', title: 'Operator', hint: "Where the fleet is run day to day: the live map of every robot, sending and cancelling missions, stopping robots, and the alerts that need someone's attention.", desc: 'Live map, missions, robots, alerts', x: 48, y: 256, w: 192 },
  { title: 'Infection control', hint: 'Planned: plan UV-C cleaning of rooms by the UV Sentinel robots, and keep a record of the dose each room received, for infection-control audits.', desc: 'UV cleaning plans and dose records', planned: 'Later release', x: 264, y: 256, w: 192 },
  { title: 'Maintenance', hint: "Planned: each robot's health, battery wear and faults over time, with its service history, so problems are fixed before they stop a robot.", desc: 'Robot health, faults and service history', planned: 'Later release', x: 480, y: 256, w: 192 },
  { mockup: '/orders/', title: 'Orders · kitchen', hint: "A mock-up of the kitchen screen (DOC-0009, Appendix B.2): each order's ticket from new to cooking to sent, and the robot coming for it. Static, with made-up orders.", desc: 'Tickets, ready times, robots coming', x: 696, y: 256, w: 192 },
  { mockup: '/customer/', title: 'Customer · menu', hint: "A mock-up of the guest's menu (DOC-0009, Appendix B.2): order from the room, and follow the meal to the door. Static, with made-up dishes.", desc: 'Menu, order, follow it to the door', x: 912, y: 256, w: 192 },
  // Four to a row here, so narrower. Site testing is a part of the Site setup app (`path` within it).
  { app: 'site', title: 'Site setup', hint: 'Describes each site for the FMS: its floors, maps, stations, charging docks and which robots work there. Map changes the robots notice come here for review.', desc: 'Sites, floors, stations, maps, robots', x: 48, y: 48, w: 240 },
  { app: 'site', path: 'simulator', hint: "Tries the fleet out without real robots: virtual robots on the site's real maps run scenarios, and the results are kept as reports.", title: 'Site testing', desc: 'Simulator, scenarios, reports', x: 320, y: 48, w: 240 },
  { app: 'people', title: 'People', hint: 'Who can sign in, the functions that decide what each person may open and do, the sites they work at, and the audit log of every change.', desc: 'Users, functions, where they work, audit log', x: 592, y: 48, w: 240 },
  { app: 'docs', title: 'Documents', hint: "The FMS's document library: write and edit documents, publish versions, compare them, and comment. Links by reference keep working after a rename.", desc: 'Procedures and instructions, versions, comments', x: 864, y: 48, w: 240 },
]

// The engine's five processes share one row, so narrower (w); the broker runs on the fleet server too.
const SERVICE_CARDS = [
  { process: 'workers', title: 'Workers', hint: "Background jobs (Celery) that should not hold anything else up: checking and applying map changes, and working out the fleet's KPIs.", desc: 'Map changes, KPIs (Celery)', x: 48, y: 536, w: 192 },
  { process: 'web', title: 'Web and API', hint: "The fleet server's front door. It serves these pages and the REST API they use, and streams live robot positions and alerts to the browser. Commands from people go through here to fleetcore.", desc: 'REST, live feed, these pages', x: 264, y: 536, w: 192 },
  { process: 'fleetcore', title: 'fleetcore', hint: "The brain of the fleet. It decides which robot does each mission, plans routes and keeps robots out of each other's way, and stops any robot that goes quiet. It sends its orders through vdabridge.", desc: 'Dispatch, traffic, watchdog', x: 480, y: 536, w: 192 },
  { process: 'vdabridge', title: 'vdabridge', hint: "Translates between the robots and the FMS. Incoming, it checks each VDA 5050 message, drops bad ones and unknown robots, and updates live state and history. Outgoing, it checks fleetcore's orders and publishes them, dropping any over 2 s old rather than send them late.", desc: 'VDA 5050 to and from robots', x: 696, y: 536, w: 192 },
  { process: 'broker', title: 'MQTT broker', hint: 'A message post office (Mosquitto). Programs never talk directly: robots publish their state to topics and vdabridge subscribes; vdabridge publishes orders and each robot subscribes to its own. It copes with patchy Wi-Fi, says when a robot drops out, and a certificate per robot proves which is which.', desc: 'Mosquitto, a certificate per robot', x: 912, y: 536, w: 192 },
  { title: 'Snowflake', hint: "Planned: each night the workers send the fleet's KPIs to Snowflake, the analytics database, for reports outside the FMS.", desc: 'Analytics export', planned: 'Jun 27 (S10)', x: 48, y: 800 },
  { title: 'Building systems', hint: 'Planned: the FMS talks to lifts, automatic doors and the fire alarm, so robots can change floors, pass doors and clear the way in an alarm.', desc: 'Lifts, doors, fire alarm', planned: 'Later release', x: 324, y: 800 },
  // Not on the robot: our robot's software driving a simulated one, on a desktop PC, against this FMS.
  { title: 'Robot simulation · Gazebo', hint: "Our robot's real software driving a simulated robot in Gazebo on a desktop PC (the Nitro), against this FMS, so it is tested before the first robot is built. It has done FMS deliveries since 12 December 2026.", desc: "Our robot's own software, on a desktop PC", status: 'Built · in simulation (Gate B, 12 Dec 2026)', x: 600, y: 800 },
]

// [x1, y1, x2, y2, what it carries]: the tip is at (x2, y2).
const FLOWS = [
  [320, 392, 320, 535, 'From the apps to Web and API: requests and commands'],
  [400, 536, 400, 393, 'From Web and API to the apps: live map and alerts'],
  [456, 568, 479, 568, 'From Web and API to fleetcore: missions and stops'],
  [480, 600, 457, 600, 'From fleetcore to Web and API: live state'],
  [672, 568, 695, 568, 'From fleetcore to vdabridge: order segments'],
  [696, 600, 673, 600, 'From vdabridge to fleetcore: robot state'],
  [888, 568, 911, 568, 'From vdabridge to the MQTT broker: VDA 5050 orders'],
  [912, 600, 889, 600, 'From the MQTT broker to vdabridge: robot state'],
]
// Between the broker and the robots, through the ICD card: drawn after it, so on top.
const ICD_FLOWS = [
  [960, 632, 960, 1143, 'From the MQTT broker to each robot, as the ICD sets out: orders and instant actions'],
  [1040, 1144, 1040, 633, 'From each robot to the MQTT broker, as the ICD sets out: state and map changes'],
]
const ICD_LABELS = [
  { x: 968, y: 1004, text: 'orders' },
  { x: 1052, y: 1004, text: 'state' },
]
const FLOW_LABELS = [
  { x: 308, y: 460, anchor: 'end', text: 'requests, commands' },
  { x: 412, y: 460, text: 'live map, alerts' },
  { x: 156, y: 720, text: 'nightly KPIs', muted: true },
]

// Light tones: the engine's cards are dark, as everything built is.
const PROCESS_TONE = {
  running: { colour: '#5eead4', label: 'Running' },
  halted: { colour: '#fcd34d', label: 'Halted' },
  down: { colour: '#fca5a5', label: 'Down' },
  unknown: { colour: '#cbd5e1', label: 'Unknown' },
}

// The mock-ups are plain Django pages (CONVENTIONS 162): on the Django server itself in development.
const onServer = path => (import.meta.env.DEV ? `http://localhost:8100${path}` : path)

const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`

// What an app's card says about it now: only for apps the person may open (the server sends nothing else).
function appStatus(app, counts) {
  if (app === 'operator' && counts.operator) {
    const { robots_online: online, alerts_open: alerts, robots_stopped: stopped } = counts.operator
    const parts = [online == null ? 'Robots online unknown' : `${online} online`, plural(alerts, 'open alert')]
    if (stopped) parts.push(`${stopped} stopped`)
    return parts.join(' · ')
  }
  if (app === 'site' && counts.site) {
    const n = counts.site.map_changes_to_review
    return n ? `${plural(n, 'map change')} to review` : 'No map changes to review'
  }
  if (app === 'people' && counts.people) return plural(counts.people.active, 'person', 'people')
  if (app === 'docs' && counts.docs) return `${plural(counts.docs.documents, 'document')} · ${counts.docs.published} published`
  return ''
}

// `hint` is what the box is: Overview shows it under the box while the pointer is over it or it has focus.
function Card({ x, y, w, h, href, kind, title, desc, status, statusColour, label, hint, newTab }) {
  const styles = {
    open: 'bg-primary text-white hover:brightness-125',
    planned: 'bg-white text-slate-600 border-[1.5px] border-dashed border-slate-400',
    service: 'bg-primary text-white',
    doc: 'bg-white text-slate-600 border-2 border-primary hover:bg-slate-50',
    mockup: 'bg-white text-slate-600 border-[1.5px] border-dashed border-primary hover:bg-slate-50',
  }
  const body = (
    <>
      <span className={`block font-semibold ${w > 300 ? 'text-[17px] leading-6' : 'text-[15px] leading-5'} ${kind === 'open' || kind === 'service' ? '' : 'text-slate-800'}`}>{title}</span>
      <span className="block">{desc}</span>
      {status && <span className="block" style={statusColour ? { color: statusColour } : undefined}>{status}</span>}
    </>
  )
  const cls = `w-full h-full flex flex-col items-center justify-center text-center px-3 text-[13px] leading-[18px] rounded-xl box-border no-underline ${styles[kind]}`
  return (
    <foreignObject x={x} y={y} width={w} height={h}>
      {href
        ? <a href={href} target={newTab ? '_blank' : undefined} rel={newTab ? 'noreferrer' : undefined} aria-label={label} data-hint={hint} aria-description={hint} className={cls} data-testid={`card-${title}`}>{body}</a>
        : <div data-hint={hint} aria-description={hint} className={cls} data-testid={`card-${title}`}>{body}</div>}
    </foreignObject>
  )
}

function Arrow({ x1, y1, x2, y2, label, dashed }) {
  // The line stops short of the tip by the head's length (4 marker units of the 2px stroke), as the marker
  // draws the head beyond the line's end.
  const dx = Math.sign(x2 - x1) * 8
  const dy = Math.sign(y2 - y1) * 8
  return (
    <line x1={x1} y1={y1} x2={x2 - dx} y2={y2 - dy} stroke={dashed ? '#64748b' : ACCENT} strokeWidth="2"
      strokeDasharray={dashed ? '6 6' : undefined} markerEnd={`url(#${dashed ? 'ov-head-muted' : 'ov-head'})`}>
      <title>{label}</title>
    </line>
  )
}

function Legend() {
  const swatch = 'inline-block w-6 h-4 rounded box-border'
  return (
    <ul className="flex flex-wrap gap-x-6 gap-y-2 text-[13px] text-muted list-none p-0 m-0">
      <li className="flex items-center gap-2"><span aria-hidden="true" className={`${swatch} bg-primary`} />Built</li>
      <li className="flex items-center gap-2"><span aria-hidden="true" className={`${swatch} border-[1.5px] border-dashed border-slate-400`} />Planned</li>
      <li className="flex items-center gap-2"><span aria-hidden="true" className={`${swatch} border-2 border-primary`} />A document</li>
      <li className="flex items-center gap-2"><span aria-hidden="true" className={`${swatch} border-[1.5px] border-dashed border-primary`} />A mock-up</li>
    </ul>
  )
}

export default function Overview({ user, onSignedOut }) {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [hint, setHint] = useState(null)       // { box, text, left, top }: the summary showing, if any
  useEffect(() => {
    let live = true
    const load = async () => {
      const res = await request('/api/fleet/overview/')
      if (!live) return
      if (res.ok) {
        setData(res.data)
        setError('')
      } else {
        setError(res.error)
      }
    }
    load()
    const timer = setInterval(load, OVERVIEW_REFRESH_MS)
    return () => {
      live = false
      clearInterval(timer)
    }
  }, [])
  const signOut = async () => {
    await request('/api/auth/logout/', { method: 'POST' })
    clearAuth()
    onSignedOut()
  }
  const apps = data?.apps || user?.apps || []
  const counts = data?.counts || {}
  const processes = data?.processes || {}
  const functions = (user?.functions || []).map(f => f.name).join(', ')
  // A document card opens it in Documents for those who may; for others it says so and is not a link.
  const docHref = ref => apps.includes('docs') ? withHandoff(`${APPS.find(a => a.key === 'docs').href}ref/${ref}`) : null
  const docCard = c => {
    const href = docHref(c.ref)
    return (
      <Card key={c.title} x={c.x} y={c.y} w={c.w} h={c.h} href={href} kind="doc" title={c.title}
        desc={c.desc} status={c.status}
        label={href ? `Open ${c.title}` : undefined} hint={c.hint} />
    )
  }

  // The box under the pointer (or focused) shows its summary just below it, kept inside the picture's width.
  function showHint(e) {
    const box = e.target.closest?.('[data-hint]')
    if (!box) { setHint(null); return }
    if (hint?.box === box) return
    const wrap = e.currentTarget.getBoundingClientRect()
    const r = box.getBoundingClientRect()
    const left = Math.max(0, Math.min(r.left - wrap.left + r.width / 2 - HINT_WIDTH / 2, wrap.width - HINT_WIDTH))
    setHint({ box, text: box.dataset.hint, left, top: r.bottom - wrap.top + 8 })
  }

  return (
    <div className="min-h-screen bg-white px-6 py-10 sm:px-16 text-slate-800">
      <div className="max-w-[1152px] mx-auto">
        <header className="flex flex-wrap items-start justify-between gap-4 mb-6">
          <div>
            <h1 className="m-0 text-[32px] leading-10 font-bold text-primary">Fleet</h1>
          </div>
          <div className="text-sm leading-[22px] text-slate-700 sm:text-right">
            <div>
              Signed in as {user?.display_name || user?.email}{functions && ` · ${functions}`} ·{' '}
              <button onClick={signOut} className="text-accent hover:underline bg-transparent border-0 p-0 cursor-pointer text-sm">Sign out</button>
            </div>
          </div>
        </header>
        {error && <p role="alert" className="text-sm text-danger">{error}</p>}
        <div className="relative" onMouseOver={showHint} onFocus={showHint} onMouseLeave={() => setHint(null)}
          onBlur={() => setHint(null)}>
        <svg role="group" aria-label="The fleet management system" viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
          className="w-full h-auto block font-[inherit]">
          <defs>
            <marker id="ov-head" orient="auto" markerWidth="5" markerHeight="5" refX="0" refY="2" overflow="visible">
              <path d="M0 0 L4 2 L0 4 Z" fill={ACCENT} />
            </marker>
            <marker id="ov-head-muted" orient="auto" markerWidth="5" markerHeight="5" refX="0" refY="2" overflow="visible">
              <path d="M0 0 L4 2 L0 4 Z" fill="#64748b" />
            </marker>
          </defs>
          <rect x="1" y="1" width={WIDTH - 2} height={FRAME_TOP + FRAME_BOTTOM} rx="20" fill="none"
            stroke={ACCENT} strokeWidth="1.5" data-testid="fleet-server" />
          <text x="24" y="30" fontSize="13" fontWeight="700" letterSpacing="0.78" fill={ACCENT}>
            FLEET SERVER · ON SITE
          </text>
          <g transform={`translate(0 ${FRAME_TOP})`}>
          {BANDS.map(b => (
            <g key={b.label}>
              <rect x={b.inset ? INSET : 0} y={b.y} width={b.inset ? WIDTH - 2 * INSET : WIDTH} height={b.h} rx="16"
                fill={b.fill || '#ffffff'} stroke={b.stroke || 'none'} strokeDasharray={b.dashed ? '4 4' : undefined} />
              <text x={(b.inset ? INSET : 0) + 24} y={b.y + 24} fontSize="12" fontWeight="600" letterSpacing="0.72" fill="#475569">
                {b.label.toUpperCase()}
              </text>
            </g>
          ))}
          {FLOWS.map(([x1, y1, x2, y2, label]) => <Arrow key={label} x1={x1} y1={y1} x2={x2} y2={y2} label={label} />)}
          <Arrow x1={144} y1={632} x2={144} y2={799} dashed label="From Workers to Snowflake: nightly KPIs (planned)" />
          {ROBOT_FLOWS.map(([x1, y1, x2, y2, label, dashed]) => <Arrow key={label} x1={x1} y1={y1} x2={x2} y2={y2} dashed={dashed} label={label} />)}
          {FLOW_LABELS.map(l => (
            <text key={`${l.text}-${l.y}`} x={l.x} y={l.y} fontSize="13" textAnchor={l.anchor || 'start'}
              fill={l.muted ? '#475569' : '#115e59'}>{l.text}</text>
          ))}
          {APP_CARDS.map(c => {
            if (c.mockup) {
              return (
                <Card key={c.title} x={c.x} y={c.y} w={c.w} h={112} href={onServer(c.mockup)} newTab kind="mockup"
                  title={c.title} desc={c.desc} status="Mock-up · opens in a new tab" label={`Open the ${c.title} mock-up`}
                  hint={c.hint} />
              )
            }
            const href = c.app && apps.includes(c.app)
              ? withHandoff(APPS.find(a => a.key === c.app).href + (c.path || '')) : null
            const kind = c.planned ? 'planned' : 'open'
            const status = c.planned || (href && !c.path ? appStatus(c.app, counts) : '')
            return (
              <Card key={c.title} x={c.x} y={c.y} w={c.w || 320} h={112} href={href} kind={kind} title={c.title} desc={c.desc}
                status={status} statusColour={kind === 'open' ? '#99f6e4' : undefined}
                label={href ? `Open ${c.title}` : undefined} hint={c.hint} />
            )
          })}
          {SERVICE_CARDS.map(c => {
            let status = c.planned || c.status
            let colour = c.status ? '#99f6e4' : undefined
            if (c.process) {
              const p = processes[c.process]
              const tone = PROCESS_TONE[p?.state] || PROCESS_TONE.unknown
              status = p ? `● ${tone.label}`
                + (p.detail && p.state === 'running' ? ` · ${p.detail}` : '') : '…'
              colour = p ? tone.colour : undefined
            }
            return (
              <Card key={c.title} x={c.x} y={c.y} w={c.w || 228} h={96} kind={c.planned ? 'planned' : 'service'} title={c.title}
                desc={c.desc} status={status} statusColour={colour} hint={c.hint} />
            )
          })}
          {docCard(ICD_CARD)}
          {ICD_FLOWS.map(([x1, y1, x2, y2, label]) => <Arrow key={label} x1={x1} y1={y1} x2={x2} y2={y2} label={label} />)}
          {ICD_LABELS.map(l => (
            <text key={l.text} x={l.x} y={l.y} fontSize="13" textAnchor={l.anchor || 'start'} fill="#115e59">{l.text}</text>
          ))}
          {ROBOT_CARDS.map(c => (
            <Card key={c.title} x={c.x} y={c.y} w={228} h={96} kind={c.built ? 'service' : 'planned'} title={c.title}
              desc={c.desc} status={c.status} statusColour={c.built ? '#99f6e4' : undefined} hint={c.hint} />
          ))}
          <foreignObject x={COMPUTER_LINK.x} y={COMPUTER_LINK.y} width={WIDTH - 2 * COMPUTER_LINK.x} height="28">
            <p className="m-0 text-sm leading-7 text-slate-700" data-testid="computer-link">
              {COMPUTER_LINK.lead}{' '}
              {docHref(COMPUTER_LINK.ref)
                ? <a href={docHref(COMPUTER_LINK.ref)} className="text-accent hover:underline">{COMPUTER_LINK.text}</a>
                : <>{COMPUTER_LINK.text}</>}
            </p>
          </foreignObject>
          </g>
        </svg>
        {hint && (
          <div role="tooltip" data-testid="hint" style={{ left: hint.left, top: hint.top, width: HINT_WIDTH }}
            className="absolute z-10 pointer-events-none rounded-lg bg-slate-800 text-white text-[13px] leading-[18px] px-3 py-2 shadow-lg">
            {hint.text}
          </div>
        )}
        </div>
        {Object.values(processes).some(p => p.state !== 'running') && (
          <ul className="mt-3 text-sm text-slate-700 list-none p-0" data-testid="process-problems">
            {Object.entries(processes).filter(([, p]) => p.state !== 'running').map(([name, p]) => (
              <li key={name}><b>{name}</b>: {PROCESS_TONE[p.state]?.label.toLowerCase() || p.state}{p.detail && `, ${p.detail}`}</li>
            ))}
          </ul>
        )}
        <div className="mt-6"><Legend /></div>
      </div>
    </div>
  )
}
