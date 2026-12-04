import { useEffect, useMemo, useState } from 'react'
import { fetchGrid } from '../api'

// The live map of one floor: the occupancy grid, zones, the route graph and stations from the published map;
// over them each robot's reservations and route ahead (released part solid, horizon dashed), and the robots
// themselves, drawn to size on their heading. Metres in the site frame, y up; SVG's y runs down, so y is
// drawn as -y.

export const ZONE_FILL = { keep_out: '#dc2626', slow: '#f59e0b', no_stop: '#7c3aed', one_way: '#2563eb',
  uv_permitted: '#16a34a', uv_prohibited: '#be185d' }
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

export default function LiveMap({ version, graph, robots, traffic, selected, onSelect }) {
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
  const colourOf = Object.fromEntries(robots.map((rb, i) => [rb.key, robotColour(rb, i)]))
  const point = (key) => byKey[key] && `${byKey[key].x_m},${-byKey[key].y_m}`
  return (
    <svg role="img" aria-label="Live map" className="w-full h-full bg-background border border-border rounded"
      viewBox={`${minX} ${-maxY} ${maxX - minX} ${maxY - minY}`}>
      {src && <image href={src} x={version.origin_x_m} y={-(version.origin_y_m + gh)} width={gw} height={gh}
        preserveAspectRatio="none" style={{ imageRendering: 'pixelated' }} opacity="0.6" />}
      {(graph?.zones || []).map(z => (
        <polygon key={z.name} points={(z.polygon.coordinates[0] || []).map(([x, y]) => `${x},${-y}`).join(' ')}
          fill={ZONE_FILL[z.kind] || '#64748b'} fillOpacity="0.15" stroke={ZONE_FILL[z.kind] || '#64748b'} strokeWidth={r / 2}>
          <title>{`${z.name} (${z.kind.replace('_', ' ')})`}</title>
        </polygon>
      ))}
      {(graph?.edges || []).map(e => {
        const a = byKey[e.from]
        const b = byKey[e.to]
        if (!a || !b) return null
        return <line key={`${e.from}-${e.to}`} x1={a.x_m} y1={-a.y_m} x2={b.x_m} y2={-b.y_m} stroke="#cbd5e1"
          strokeWidth={r * 1.2} strokeDasharray={e.one_way ? `${r * 3} ${r * 1.5}` : undefined} />
      })}
      {Object.entries(traffic || {}).map(([key, t]) => {
        const colour = colourOf[key] || '#64748b'
        const held = (t.held || []).map(res => {
          const [kind, name] = res.split(':')
          if (kind === 'n' && byKey[name]) {
            return <circle key={res} cx={byKey[name].x_m} cy={-byKey[name].y_m} r={r * 4} fill={colour} fillOpacity="0.2" />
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
      {nodes.map(n => (
        <g key={n.key}>
          <circle cx={n.x_m} cy={-n.y_m} r={n.station ? r * 2 : r} fill={n.station ? '#16a34a' : '#64748b'}>
            <title>{n.station ? `${n.key}: ${n.station}` : n.key}</title>
          </circle>
          {n.station && <text x={n.x_m + r * 2.5} y={-n.y_m - r * 2.5} fontSize={r * 6} fill="#334155">{n.station}</text>}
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
    </svg>
  )
}
