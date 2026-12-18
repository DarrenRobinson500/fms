import { useEffect, useMemo, useState } from 'react'
import { fetchGrid } from '../api'
import { labelBounds } from '../../../shared/mapLabels'
import { mapPoint } from '../../../shared/mapPoint'

// The live map of one floor: the occupancy grid, zones, the route graph and stations from the published map;
// over them each robot's reservations and route ahead (released part solid, horizon dashed), and the robots
// themselves, drawn to size on their heading. Metres in the site frame, y up; SVG's y runs down, so y is
// drawn as -y.

export const ZONE_FILL = { keep_out: '#dc2626', slow: '#f59e0b', no_stop: '#7c3aed', one_way: '#2563eb',
  uv_permitted: '#16a34a', uv_prohibited: '#be185d', no_camera: '#0f766e' }
// Twenty colours told apart at a glance (after Kelly's), with no reds or greys: red is a robot stopped or
// faulted and grey one offline. Robots are named in the list beside the map by their colour, not on the map.
const PALETTE = ['#2563eb', '#f59e0b', '#16a34a', '#9333ea', '#0891b2', '#ea580c', '#db2777', '#65a30d',
  '#1e3a8a', '#d97706', '#0d9488', '#7c3aed', '#a16207', '#06b6d4', '#c026d3', '#4d7c0f', '#f472b6', '#0369a1',
  '#854d0e', '#84cc16']

export const robotColour = (robot, index) => {
  if (!robot.online) return '#94a3b8'
  if (robot.stopped || (robot.e_stop && robot.e_stop !== 'NONE') || (robot.errors || []).some(e => e.level === 'FATAL')) {
    return '#dc2626'
  }
  return PALETTE[index % PALETTE.length]
}

function useGridImage(version) {
  const [src, setSrc] = useState(null)
  useEffect(() => {
    if (!version?.width_cells) return undefined
    let url = null
    let live = true
    fetchGrid(version.id).then(async (res) => {
      if (!live || !res?.ok || typeof URL.createObjectURL !== 'function') return
      url = URL.createObjectURL(await res.blob())
      setSrc(url)
    })
    return () => {
      live = false
      if (url) URL.revokeObjectURL(url)
    }
  }, [version?.id, version?.width_cells])
  return src
}

const CHANGE_LABEL = { hazard: 'Hazard', semi_static: 'Obstacle', static: 'Proposed map change', pending: 'Seen',
  localisation: 'Poor localisation' }

// The key to the map: one row per kind of mark, each drawn with the same stroke as on the map. Robot-coloured
// marks are shown in blue; on the map each takes its robot's colour from the list.
const KEY_ROBOT = '#2563eb'
// A point offset to the left of going from `from` to `at`, by `by` metres.
function keptLeft(from, at, by) {
  const dx = at.x_m - from.x_m
  const dy = at.y_m - from.y_m
  const length = Math.hypot(dx, dy) || 1
  return [at.x_m - (dy / length) * by, at.y_m + (dx / length) * by]
}

const Swatch = ({ children }) => (
  <svg aria-hidden="true" width="36" height="14" viewBox="0 0 36 14" className="shrink-0">{children}</svg>
)
const KEY_ROWS = [
  ['Path, two-way', <line key="Path, two-way" x1="2" y1="7" x2="34" y2="7" stroke="#cbd5e1" strokeWidth="2.5" />],
  ['Path, one-way', <line key="Path, one-way" x1="2" y1="7" x2="34" y2="7" stroke="#cbd5e1" strokeWidth="2.5" strokeDasharray="6 3" />],
  ['Width of a path (to scale)', <line key="Width of a path (to scale)" x1="2" y1="7" x2="34" y2="7" stroke="#94a3b8" strokeOpacity="0.18" strokeWidth="12" />],
  ['Route a robot is cleared to drive', <line key="Route a robot is cleared to drive" x1="2" y1="7" x2="34" y2="7" stroke={KEY_ROBOT} strokeWidth="3" />],
  ['Route planned, not yet cleared', <line key="Route planned, not yet cleared" x1="2" y1="7" x2="34" y2="7" stroke={KEY_ROBOT} strokeWidth="2"
    strokeDasharray="4 4" strokeOpacity="0.6" />],
  ['Path reserved by a robot (wide band)', <line key="Path reserved by a robot (wide band)" x1="2" y1="7" x2="34" y2="7" stroke={KEY_ROBOT} strokeOpacity="0.25"
    strokeWidth="10" />],
  ['Point reserved by a robot', <circle key="Point reserved by a robot" cx="18" cy="7" r="6" fill={KEY_ROBOT} fillOpacity="0.2" />],
  ['Path closed by a hazard', <line key="Path closed by a hazard" x1="2" y1="7" x2="34" y2="7" stroke="#dc2626" strokeWidth="4" strokeDasharray="4 4" />],
  ['Path closed by an obstacle or map change', <line key="Path closed by an obstacle or map change" x1="2" y1="7" x2="34" y2="7" stroke="#f59e0b" strokeWidth="4"
    strokeDasharray="4 4" />],
  ['Hazard seen', <circle key="Hazard seen" cx="18" cy="7" r="5" fill="#dc2626" fillOpacity="0.45" stroke="#dc2626" />],
  ['Obstacle or map change seen', <circle key="Obstacle or map change seen" cx="18" cy="7" r="5" fill="#f59e0b" fillOpacity="0.45" stroke="#f59e0b" />],
  ['Station', <circle key="Station" cx="18" cy="7" r="4" fill="#16a34a" />],
  ['Waypoint', <circle key="Waypoint" cx="18" cy="7" r="2" fill="#64748b" />],
  ['Robot, arrow shows heading', <g key="Robot, arrow shows heading"><rect x="9" y="2" width="18" height="10" rx="1.5" fill={KEY_ROBOT} stroke="#ffffff" />
    <polygon points="27,7 23,4 23,10" fill="#ffffff" /></g>],
  ['Robot stopped or faulted', <rect key="Robot stopped or faulted" x="9" y="2" width="18" height="10" rx="1.5" fill="#dc2626" />],
  ['Robot offline', <rect key="Robot offline" x="9" y="2" width="18" height="10" rx="1.5" fill="#94a3b8" fillOpacity="0.4" />],
  ['Robot selected', <rect key="Robot selected" x="9" y="2" width="18" height="10" rx="1.5" fill={KEY_ROBOT} stroke="#0f172a" strokeWidth="2" />],
]
const ZONE_LABEL = { keep_out: 'Keep-out zone', slow: 'Slow zone', no_stop: 'No-stop zone', one_way: 'One-way zone',
  uv_permitted: 'UV permitted zone', uv_prohibited: 'UV prohibited zone',
  no_camera: 'No-camera zone' }

export function MapKey() {
  return (
    <details open className="bg-surface border border-border rounded-lg p-2" data-testid="map-key">
      <summary className="px-2 py-1 text-xs font-semibold text-primary uppercase tracking-wide cursor-pointer">Map key</summary>
      <ul className="text-xs text-muted space-y-1 px-2 pt-1 pb-1">
        {KEY_ROWS.map(([label, mark]) => (
          <li key={label} className="flex items-center gap-2"><Swatch>{mark}</Swatch><span>{label}</span></li>
        ))}
        {Object.entries(ZONE_FILL).map(([kind, colour]) => (
          <li key={kind} className="flex items-center gap-2">
            <Swatch><rect x="6" y="1" width="24" height="12" fill={colour} fillOpacity="0.15" stroke={colour} /></Swatch>
            <span>{ZONE_LABEL[kind]}</span>
          </li>
        ))}
      </ul>
      <p className="px-2 text-xs text-muted">Blue stands for any robot: on the map each uses its colour from the list.</p>
    </details>
  )
}

// picking: clicks on the map go to onPick(x, y) instead of selecting robots; pose: where a robot is being put,
// drawn as an outline over the map until it is sent.
export default function LiveMap({ version, graph, robots, traffic, changes = [], selected, onSelect, picking = false,
  onPick, pose }) {
  const src = useGridImage(version)
  const nodes = useMemo(() => graph?.nodes || [], [graph])
  const byKey = useMemo(() => Object.fromEntries(nodes.map(n => [n.key, n])), [nodes])
  if (!version) return null
  const res = version.resolution_m || 0
  const gw = version.width_cells * res
  const gh = version.height_cells * res
  const xs = [version.origin_x_m, version.origin_x_m + gw, ...nodes.map(n => n.x_m)]
  const ys = [version.origin_y_m, version.origin_y_m + gh, ...nodes.map(n => n.y_m)]
  const minX = Math.min(...xs) - 1
  const maxX = Math.max(...xs) + 1
  const minY = Math.min(...ys) - 1
  const maxY = Math.max(...ys) + 1
  const r = Math.max((maxX - minX) / 200, 0.05)
  const stationLabel = (n) => ({ text: n.station, x: n.x_m + r * 2.5, y: n.y_m + r * 2.5, size: r * 6 })
  const nodeLabel = (n) => ({ text: n.key, x: n.x_m + r * 1.5, y: n.y_m - r * 4, size: r * 3 })
  const reach = labelBounds([...nodes.filter(n => n.station).map(stationLabel), ...nodes.map(nodeLabel)])
  const right = Math.max(maxX, reach.maxX)
  const top = Math.max(maxY, reach.maxY)
  const bottom = Math.min(minY, reach.minY)
  const colourOf = Object.fromEntries(robots.map((rb, i) => [rb.key, robotColour(rb, i)]))
  const point = (key) => byKey[key] && `${byKey[key].x_m},${-byKey[key].y_m}`
  const widthOf = (a, b) => (graph?.edges || []).find(e => (e.from === a && e.to === b) || (e.from === b && e.to === a))?.width_m || 0
  return (
    <svg role="img" aria-label="Live map" className="w-full h-full bg-background border border-border rounded"
      viewBox={`${minX} ${-top} ${right - minX} ${top - bottom}`} style={picking ? { cursor: 'crosshair' } : undefined}
      onClick={picking ? (e) => { const at = mapPoint(e); if (at) onPick?.(at.x, at.y) } : undefined}>
      {src && <image href={src} x={version.origin_x_m} y={-(version.origin_y_m + gh)} width={gw} height={gh}
        preserveAspectRatio="none" style={{ imageRendering: 'pixelated' }} opacity="0.6" />}
      {(graph?.zones || []).map(z => (
        <polygon key={z.name} points={(z.polygon.coordinates[0] || []).map(([x, y]) => `${x},${-y}`).join(' ')}
          fill={ZONE_FILL[z.kind] || '#64748b'} fillOpacity="0.15" stroke={ZONE_FILL[z.kind] || '#64748b'} strokeWidth={r / 2}>
          <title>{`${z.name} (${z.kind.replace('_', ' ')})`}</title>
        </polygon>
      ))}
      {(graph?.edges || []).map(e => {   // each path drawn as wide as it is, under its centre line
        const a = byKey[e.from]
        const b = byKey[e.to]
        if (!a || !b || !(e.width_m > 0)) return null
        return <line key={`w${e.from}-${e.to}`} x1={a.x_m} y1={-a.y_m} x2={b.x_m} y2={-b.y_m} stroke="#94a3b8"
          strokeOpacity="0.18" strokeWidth={e.width_m} strokeLinecap="round" />
      })}
      {(graph?.edges || []).map(e => {
        const a = byKey[e.from]
        const b = byKey[e.to]
        if (!a || !b) return null
        return <line key={`${e.from}-${e.to}`} x1={a.x_m} y1={-a.y_m} x2={b.x_m} y2={-b.y_m} stroke="#cbd5e1"
          strokeWidth={r * 1.2} strokeDasharray={e.one_way ? `${r * 3} ${r * 1.5}` : undefined} />
      })}
      {changes.filter(c => c.klass !== 'pending').map(c => {
        const colour = c.kind === 'hazard' ? '#dc2626' : '#f59e0b'
        return (
          <g key={`change-${c.id}`} data-testid={`change-${c.id}`}>
            {(['blocking', 'proposed', 'rejected'].includes(c.status) ? c.edges : []).map(([a, b, left]) => (
              byKey[a] && byKey[b] && left < 0.9 ? (
                <line key={`${a}-${b}`} x1={byKey[a].x_m} y1={-byKey[a].y_m} x2={byKey[b].x_m} y2={-byKey[b].y_m}
                  stroke={colour} strokeWidth={r * 2} strokeDasharray={`${r * 2} ${r * 2}`} />
              ) : null))}
            <circle cx={c.x_m} cy={-c.y_m} r={Math.max(c.radius_m, r * 3)} fill={colour} fillOpacity="0.45" stroke={colour}
              strokeWidth={r / 2}>
              <title>{`${CHANGE_LABEL[c.klass] || c.klass}: ${c.status}, seen on ${c.passes} pass(es)`}</title>
            </circle>
          </g>
        )
      })}
      {Object.entries(traffic || {}).map(([key, t]) => {
        const colour = colourOf[key] || '#64748b'
        const held = (t.held || []).map(res => {
          const [kind, name] = res.split(':')
          if (kind === 'n') {
            // n:<node>, or n:<node><<from>: one lane of an aisle point, drawn on its side (robots keep left).
            const [node, from] = name.split('<')
            const at = byKey[node]
            if (!at) return null
            const [x, y] = from && byKey[from] ? keptLeft(byKey[from], at, widthOf(from, node) / 4) : [at.x_m, at.y_m]
            return <circle key={res} cx={x} cy={-y} r={r * 4} fill={colour} fillOpacity="0.2" />
          }
          if (kind === 'e') {
            const [a, b] = name.split('>')
            if (!byKey[a] || !byKey[b]) return null
            return <line key={res} x1={byKey[a].x_m} y1={-byKey[a].y_m} x2={byKey[b].x_m} y2={-byKey[b].y_m}
              stroke={colour} strokeOpacity="0.25" strokeWidth={r * 6} />
          }
          return null
        })
        const route = t.route || []
        const released = route.slice(0, (t.released || 0) + 1).map(point).filter(Boolean)
        const horizon = route.slice(t.released || 0).map(point).filter(Boolean)
        return (
          <g key={key} data-testid={`traffic-${key}`}>
            {held}
            {horizon.length > 1 && <polyline points={horizon.join(' ')} fill="none" stroke={colour} strokeWidth={r}
              strokeDasharray={`${r * 2} ${r * 2}`} strokeOpacity="0.6" />}
            {released.length > 1 && <polyline points={released.join(' ')} fill="none" stroke={colour} strokeWidth={r * 1.5} />}
          </g>
        )
      })}
      {nodes.map(n => ({ n, name: nodeLabel(n), station: n.station && stationLabel(n) })).map(({ n, name, station }) => (
        <g key={n.key}>
          <circle cx={n.x_m} cy={-n.y_m} r={n.station ? r * 2 : r} fill={n.station ? '#16a34a' : '#64748b'}>
            <title>{n.station ? `${n.key}: ${n.station}` : n.key}</title>
          </circle>
          {station && <text x={station.x} y={-station.y} fontSize={station.size} fill="#334155">{station.text}</text>}
          {/* The node's own name, half the size of a station's and below it, so the two don't overlap. */}
          <text x={name.x} y={-name.y} fontSize={name.size} fill="#64748b" pointerEvents="none"
            data-testid={`node-label-${n.key}`}>{name.text}</text>
        </g>
      ))}
      {robots.filter(rb => rb.x != null && rb.y != null).map((rb, i) => {
        const colour = colourOf[rb.key] || robotColour(rb, i)
        const length = rb.length_m || 1
        const width = rb.width_m || 0.6
        const deg = -((rb.theta || 0) * 180) / Math.PI
        const isSelected = selected === rb.key
        return (
          <g key={rb.key} data-testid={`robot-${rb.name}`} transform={`translate(${rb.x},${-rb.y}) rotate(${deg})`}
            onClick={() => onSelect?.(rb.key)} style={{ cursor: 'pointer' }}>
            <rect x={-length / 2} y={-width / 2} width={length} height={width} rx={width * 0.15} fill={colour}
              fillOpacity={rb.online ? 0.9 : 0.4} stroke={isSelected ? '#0f172a' : '#ffffff'} strokeWidth={isSelected ? r * 1.5 : r * 0.6} />
            <polygon points={`${length / 2},0 ${length / 2 - width * 0.4},${-width * 0.3} ${length / 2 - width * 0.4},${width * 0.3}`}
              fill="#ffffff" />
            <title>{rb.name}</title>
          </g>
        )
      })}
      {pose && (() => {
        const rb = robots.find(x => x.key === selected) || {}
        const length = rb.length_m || 1
        const width = rb.width_m || 0.6
        return (
          <g data-testid="new-pose" pointerEvents="none"
            transform={`translate(${pose.x},${-pose.y}) rotate(${-((pose.theta || 0) * 180) / Math.PI})`}>
            <rect x={-length / 2} y={-width / 2} width={length} height={width} rx={width * 0.15} fill="none"
              stroke="#0f172a" strokeWidth={r} strokeDasharray={`${r * 2} ${r}`} />
            <line x1="0" y1="0" x2={length / 2} y2="0" stroke="#0f172a" strokeWidth={r} />
          </g>
        )
      })()}
    </svg>
  )
}
