import { useEffect, useState } from 'react'
import { APPS, clearAuth, request, withHandoff } from '../../shared/auth'

// The home page after sign-in, as blue's system map: the whole FMS in one picture. Apps the person may open
// are dark links; apps built but not in their functions are grey; planned ones are dashed with their date.
// Below them, the fleet engine (server processes, each with whether it is up) and what lies outside the FMS,
// with the main flow drawn between them. Figures come from /api/fleet/overview/, kept to the person's scope,
// and refresh every OVERVIEW_REFRESH_MS. Coordinates are the design's, in one SVG that scales to the window.

export const OVERVIEW_REFRESH_MS = 10000
const WIDTH = 1152
const HEIGHT = 920
const ACCENT = '#0f766e'

const BANDS = [
  { label: 'Run the fleet', y: 0, h: 184, fill: '#f1f5f9' },
  { label: 'Set up and review', y: 208, h: 184, fill: '#f1f5f9' },
  { label: 'Fleet engine · on the fleet server', y: 488, h: 168, stroke: '#cbd5e1' },
  { label: 'Outside the FMS', y: 752, h: 168, stroke: '#cbd5e1', dashed: true },
]

const APP_CARDS = [
  { app: 'operator', title: 'Operator', desc: 'Live map, missions, robots, alerts', x: 48, y: 48 },
  { title: 'Infection control', desc: 'UV cleaning plans and dose records', planned: 'Later release', x: 416, y: 48 },
  { title: 'Maintenance', desc: 'Robot health, faults and service history', planned: 'Later release', x: 784, y: 48 },
  { app: 'site', title: 'Site setup', desc: 'Sites, floors, stations, maps, robots, simulator', x: 48, y: 256 },
  { app: 'people', title: 'People', desc: 'Users, functions, where they work, audit log', x: 416, y: 256 },
  { title: 'Reports', desc: 'Daily KPIs by floor, Snowflake export', planned: 'Jun 27 (S10)', x: 784, y: 256 },
]

const SERVICE_CARDS = [
  { process: 'workers', title: 'Workers', desc: 'Map changes, KPIs (Celery)', x: 48, y: 536 },
  { process: 'web', title: 'Web and API', desc: 'REST, live feed, these pages', x: 324, y: 536 },
  { process: 'fleetcore', title: 'fleetcore', desc: 'Dispatch, traffic, watchdog', x: 600, y: 536 },
  { process: 'vdabridge', title: 'vdabridge', desc: 'VDA 5050 to and from robots', x: 876, y: 536 },
  { title: 'Snowflake', desc: 'Analytics export', planned: 'Jun 27 (S10)', x: 48, y: 800 },
  { title: 'Building systems', desc: 'Lifts, doors, fire alarm', planned: 'Later release', x: 324, y: 800 },
  { robots: true, title: 'Robots', desc: 'Real and simulated, one interface', x: 600, y: 800 },
  { process: 'broker', title: 'MQTT broker', desc: 'Mosquitto, a certificate per robot', x: 876, y: 800 },
]

// [x1, y1, x2, y2, what it carries]: the tip is at (x2, y2).
const FLOWS = [
  [400, 392, 400, 535, 'From the apps to Web and API: requests and commands'],
  [476, 536, 476, 393, 'From Web and API to the apps: live map and alerts'],
  [552, 568, 599, 568, 'From Web and API to fleetcore: missions and stops'],
  [600, 600, 553, 600, 'From fleetcore to Web and API: live state'],
  [828, 568, 875, 568, 'From fleetcore to vdabridge: order segments'],
  [876, 600, 829, 600, 'From vdabridge to fleetcore: robot state'],
  [952, 632, 952, 799, 'From vdabridge to the MQTT broker: VDA 5050 orders'],
  [1028, 800, 1028, 633, 'From the MQTT broker to vdabridge: robot state'],
  [876, 832, 829, 832, 'From the MQTT broker to Robots: orders'],
  [828, 864, 875, 864, 'From Robots to the MQTT broker: state'],
]
const FLOW_LABELS = [
  { x: 388, y: 460, anchor: 'end', text: 'requests, commands' },
  { x: 488, y: 460, text: 'live map, alerts' },
  { x: 940, y: 720, anchor: 'end', text: 'orders' },
  { x: 1040, y: 720, text: 'state' },
  { x: 174, y: 720, text: 'nightly KPIs', muted: true },
]

const PROCESS_TONE = {
  running: { colour: ACCENT, label: 'Running' },
  halted: { colour: '#b45309', label: 'Halted' },
  down: { colour: '#b91c1c', label: 'Down' },
  unknown: { colour: '#64748b', label: 'Unknown' },
}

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
  return ''
}

function Card({ x, y, w, h, href, kind, title, desc, status, statusColour, label }) {
  const styles = {
    open: 'bg-primary text-white hover:brightness-125',
    locked: 'bg-slate-300 text-slate-700',
    planned: 'bg-white text-slate-600 border-[1.5px] border-dashed border-slate-400',
    service: 'bg-white text-slate-600 border border-slate-400',
  }
  const body = (
    <>
      <span className={`block font-semibold ${w > 300 ? 'text-[17px] leading-6' : 'text-[15px] leading-5'} ${kind === 'open' ? '' : 'text-slate-800'}`}>{title}</span>
      <span className="block">{desc}</span>
      {status && <span className="block" style={statusColour ? { color: statusColour } : undefined}>{status}</span>}
    </>
  )
  const cls = `w-full h-full flex flex-col items-center justify-center text-center px-3 text-[13px] leading-[18px] rounded-xl box-border no-underline ${styles[kind]}`
  return (
    <foreignObject x={x} y={y} width={w} height={h}>
      {href
        ? <a href={href} aria-label={label} className={cls} data-testid={`card-${title}`}>{body}</a>
        : <div className={cls} data-testid={`card-${title}`}>{body}</div>}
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
      <li className="flex items-center gap-2"><span aria-hidden="true" className={`${swatch} bg-primary`} />You can open it</li>
      <li className="flex items-center gap-2"><span aria-hidden="true" className={`${swatch} bg-slate-300`} />Built, not in your functions</li>
      <li className="flex items-center gap-2"><span aria-hidden="true" className={`${swatch} border-[1.5px] border-dashed border-slate-400`} />Planned</li>
      <li className="flex items-center gap-2"><span aria-hidden="true" className={`${swatch} border border-slate-400`} />Runs on its own</li>
    </ul>
  )
}

export default function Overview({ user, onSignedOut }) {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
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

  return (
    <div className="min-h-screen bg-white px-6 py-10 sm:px-16 text-slate-800">
      <div className="max-w-[1152px] mx-auto">
        <header className="flex flex-wrap items-start justify-between gap-4 mb-6">
          <div>
            <h1 className="m-0 text-[32px] leading-10 font-bold text-primary">Fleet</h1>
          </div>
          <div className="text-sm leading-[22px] text-slate-700 sm:text-right">
            <div>Signed in as {user?.display_name || user?.email}{functions && ` · ${functions}`}</div>
            <div>
              Works on: <span data-testid="works-on">{data?.works_on || '…'}</span> ·{' '}
              <button onClick={signOut} className="text-accent hover:underline bg-transparent border-0 p-0 cursor-pointer text-sm">Sign out</button>
            </div>
          </div>
        </header>
        {error && <p role="alert" className="text-sm text-danger">{error}</p>}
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
          {BANDS.map(b => (
            <g key={b.label}>
              <rect x="0" y={b.y} width={WIDTH} height={b.h} rx="16" fill={b.fill || '#ffffff'}
                stroke={b.stroke || 'none'} strokeDasharray={b.dashed ? '4 4' : undefined} />
              <text x="24" y={b.y + 24} fontSize="12" fontWeight="600" letterSpacing="0.72" fill="#475569">
                {b.label.toUpperCase()}
              </text>
            </g>
          ))}
          {FLOWS.map(([x1, y1, x2, y2, label]) => <Arrow key={label} x1={x1} y1={y1} x2={x2} y2={y2} label={label} />)}
          <Arrow x1={162} y1={632} x2={162} y2={799} dashed label="From Workers to Snowflake: nightly KPIs (planned)" />
          {FLOW_LABELS.map(l => (
            <text key={l.text} x={l.x} y={l.y} fontSize="13" textAnchor={l.anchor || 'start'}
              fill={l.muted ? '#475569' : '#115e59'}>{l.text}</text>
          ))}
          {APP_CARDS.map(c => {
            const href = c.app && apps.includes(c.app) ? withHandoff(APPS.find(a => a.key === c.app).href) : null
            const kind = c.planned ? 'planned' : href ? 'open' : 'locked'
            const status = c.planned || (href ? appStatus(c.app, counts) : 'Not in your functions')
            return (
              <Card key={c.title} x={c.x} y={c.y} w={320} h={112} href={href} kind={kind} title={c.title} desc={c.desc}
                status={status} statusColour={kind === 'open' ? '#99f6e4' : undefined}
                label={href ? `Open ${c.title}` : undefined} />
            )
          })}
          {SERVICE_CARDS.map(c => {
            let status = c.planned
            let colour
            if (c.robots) {
              const r = counts.robots
              status = r ? `${r.real} real · ${r.simulated} simulated` : '…'
            } else if (c.process) {
              const p = processes[c.process]
              const tone = PROCESS_TONE[p?.state] || PROCESS_TONE.unknown
              status = p ? `● ${c.process === 'fleetcore' && p.state === 'running' ? 'Active' : tone.label}`
                + (p.detail && p.state === 'running' ? ` · ${p.detail}` : '') : '…'
              colour = p ? tone.colour : undefined
            }
            return (
              <Card key={c.title} x={c.x} y={c.y} w={228} h={96} kind={c.planned ? 'planned' : 'service'} title={c.title}
                desc={c.desc} status={status} statusColour={colour} />
            )
          })}
        </svg>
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
