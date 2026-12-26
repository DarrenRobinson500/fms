import { useMemo, useRef } from 'react'
import { labelBounds } from '../../../shared/mapLabels'
import * as api from '../api'
import { corners, isAligned, svgTransform } from '../plan'
import { useImage } from './FloorPlan'

// A map drawn in SVG: its grid (the robot's scan), the floor plan behind it, zones, the route graph and stations.
// The Sites page draws every floor with it; the Scenarios page draws a scenario's floor with it.

export const ZONE_FILL = { keep_out: '#dc2626', slow: '#f59e0b', no_stop: '#7c3aed', one_way: '#2563eb',
  uv_permitted: '#16a34a', uv_prohibited: '#be185d', no_camera: '#0f766e' }

const KIND_WORDS = { keep_out: 'keep out', slow: 'slow', no_stop: 'no stopping', one_way: 'one way', uv_permitted: 'UV permitted',
  uv_prohibited: 'UV prohibited', no_camera: 'no camera' }

// How a version is named: v3 once published, Draft 7 before.
// A draft is called by the number it would get if published now, as its tablet shows it (its id only if that is unknown).
export const versionLabel = (v) => (v.status === 'published' ? `v${v.number}` : v.next_number ? `Draft v${v.next_number}` : `Draft ${v.id}`)

// Metres in the site frame, y up; SVG's y runs down, so y is drawn as -y.
// grid: false for a floor with no grid image yet (a scenario being written); title names it for screen readers.
// plan: the floor's plan, drawn behind everything once it has a size; the robots' scan is then shown only if asked for
// (showScan). stations: the floor's, so those on no node of the graph are drawn too. version may be null when
// there is a plan or stations to draw. svgProps(r): handlers for the drawing, where r is a twenty-fifth or so of
// what is easy to click on; hold: keep the view as it is while something is dragged. extent: more points ({ x, y })
// the view must take in, such as a robot's scan as it grows.
export function Preview({ version, graph, findings, overlay, grid = true, title, plan, showScan = false, stations, svgProps, hold = false, extent }) {
  const view = useRef(null)
  const planShown = isAligned(plan)
  const scan = grid && version?.width_cells > 0 && (!planShown || showScan)
  const src = useImage(scan ? api.gridUrl(version.id) : null)
  const planSrc = useImage(planShown ? api.planImageUrl(plan.floor, plan.sha256) : null)
  const flagged = useMemo(() => {
    const nodes = new Set()
    const edges = new Set()
    for (const f of findings || []) {
      if (f.level === 'info') continue
      ;(f.refs?.nodes || []).forEach(n => nodes.add(n))
      ;(f.refs?.edges || []).forEach(e => edges.add(e))
    }
    return { nodes, edges }
  }, [findings])
  const nodes = graph?.nodes || []
  const onGraph = new Set(nodes.map(n => n.station).filter(Boolean))
  const loose = (stations || []).filter(s => s.is_active && !onGraph.has(s.name))
  if (!version && !planShown && !loose.length && !extent?.length) return null
  const res = version?.resolution_m || 0
  const gw = (version?.width_cells || 0) * res
  const gh = (version?.height_cells || 0) * res
  const ends = [
    ...(gw ? [{ x: version.origin_x_m, y: version.origin_y_m }, { x: version.origin_x_m + gw, y: version.origin_y_m + gh }] : []),
    ...(planShown ? corners(plan) : []), ...nodes.concat(loose).map(n => ({ x: n.x_m, y: n.y_m })), ...(extent || []),
  ]
  if (!ends.length && svgProps) ends.push({ x: 0, y: 0 }, { x: 20, y: 10 })   // somewhere to start drawing
  if (!ends.length) return <p className="text-sm text-muted">Nothing to draw yet: add nodes to the route graph below, or a floor plan.</p>
  const xs = ends.map(p => p.x)
  const ys = ends.map(p => p.y)
  const minX = Math.min(...xs) - 0.5
  const maxX = Math.max(...xs) + 0.5
  const minY = Math.min(...ys) - 0.5
  const maxY = Math.max(...ys) + 0.5
  const byKey = Object.fromEntries(nodes.map(n => [n.key, n]))
  const r = hold && view.current ? view.current.r : Math.max((maxX - minX) / 150, 0.05)
  const labels = nodes.map(n => ({ key: n.key, text: n.station || n.key, x: n.x_m + r * 2, y: n.y_m + r * 2, size: r * 5 }))
    .concat(loose.map(s => ({ key: `station-${s.id}`, text: s.name, x: s.x_m + r * 2, y: s.y_m + r * 2, size: r * 5 })))
  // Each zone has its number at its top left corner, and its name and kind under the map: written on the map, the names
  // covered the stations' and each other.
  const zones = (graph?.zones || []).map((z, i) => {
    const at = z.polygon.coordinates[0] || []
    return { ...z, number: i + 1, colour: ZONE_FILL[z.kind] || '#64748b', words: KIND_WORDS[z.kind] || z.kind,
      x: Math.min(...at.map(p => p[0])), y: Math.max(...at.map(p => p[1])) }
  })
  const reach = labelBounds(labels)
  const right = Math.max(maxX, reach.maxX)
  const top = Math.max(maxY, reach.maxY)
  const bottom = Math.min(minY, reach.minY)
  if (!hold || !view.current) view.current = { r, box: `${minX} ${-top} ${right - minX} ${top - bottom}` }
  return (
    <>
    <svg role="img" aria-label={title || (version ? `Map ${versionLabel(version)}` : 'Floor plan')} className="w-full max-h-[32rem] bg-background border border-border rounded"
      viewBox={view.current.box} {...(svgProps ? svgProps(r) : {})}>
      {src && <image href={src} x={version.origin_x_m} y={-(version.origin_y_m + gh)} width={gw} height={gh}
        preserveAspectRatio="none" style={{ imageRendering: 'pixelated' }} />}
      {planShown && planSrc && <image data-testid="floor-plan" href={planSrc} width={plan.width_px} height={plan.height_px} transform={svgTransform(plan)}
        style={{ mixBlendMode: 'multiply' }} />}
      {(graph?.zones || []).map(z => (
        <polygon key={z.name} points={(z.polygon.coordinates[0] || []).map(([x, y]) => `${x},${-y}`).join(' ')}
          fill={ZONE_FILL[z.kind] || '#64748b'} fillOpacity="0.25" stroke={ZONE_FILL[z.kind] || '#64748b'} strokeWidth={r / 2}>
          <title>{`${z.name} (${z.kind})`}</title>
        </polygon>
      ))}
      {(graph?.edges || []).map(e => {   // each path drawn as wide as it is, under its centre line
        const a = byKey[e.from]
        const b = byKey[e.to]
        if (!a || !b || !(e.width_m > 0)) return null
        return <line key={`w${e.from}-${e.to}`} x1={a.x_m} y1={-a.y_m} x2={b.x_m} y2={-b.y_m} stroke="#dbeafe"
          strokeOpacity="0.7" strokeWidth={e.width_m} strokeLinecap="round" />
      })}
      {(graph?.edges || []).map(e => {
        const a = byKey[e.from]
        const b = byKey[e.to]
        if (!a || !b) return null
        const bad = flagged.edges.has(`${e.from}-${e.to}`)
        return (
          <line key={`${e.from}-${e.to}`} x1={a.x_m} y1={-a.y_m} x2={b.x_m} y2={-b.y_m}
            stroke={bad ? '#dc2626' : '#2563eb'} strokeWidth={r * 0.8} strokeDasharray={e.one_way ? `${r * 2} ${r}` : undefined}>
            <title>{`${e.from} ${e.one_way ? '→' : '↔'} ${e.to}: ${e.width_m} m wide`}</title>
          </line>
        )
      })}
      {nodes.map(n => (
        <g key={n.key}>
          <circle cx={n.x_m} cy={-n.y_m} r={n.station ? r * 2 : r * 1.3}
            fill={flagged.nodes.has(n.key) ? '#dc2626' : n.station ? '#16a34a' : '#1e293b'}>
            <title>{n.station ? `${n.key}: ${n.station}` : n.key}</title>
          </circle>
        </g>
      ))}
      {loose.map(s => (
        <circle key={s.id} data-testid={`loose-${s.name}`} cx={s.x_m} cy={-s.y_m} r={r * 1.7} fill="#ffffff" stroke="#16a34a" strokeWidth={r * 0.7}>
          <title>{`${s.name}: not on the route graph`}</title>
        </circle>
      ))}
      {labels.map(l => (
        <text key={l.key} x={l.x} y={-l.y} fontSize={l.size} fill="#1e293b" stroke={planShown ? '#ffffff' : undefined}
          strokeWidth={planShown ? r * 0.8 : undefined} paintOrder="stroke">{l.text}</text>
      ))}
      {zones.filter(z => Number.isFinite(z.x)).map(z => (
        <g key={`zone-${z.name}`} data-testid={`zone-${z.name}`} pointerEvents="none">
          <circle cx={z.x} cy={-z.y} r={r * 2.4} fill={z.colour} stroke="#ffffff" strokeWidth={r * 0.4} />
          <text x={z.x} y={-z.y + r * 1.1} fontSize={r * 3.2} fontWeight="600" fill="#ffffff" textAnchor="middle">{z.number}</text>
        </g>
      ))}
      {overlay && overlay(r, byKey)}
    </svg>
    {zones.length > 0 && (
      <ul aria-label="Zones" className="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted">
        {zones.map(z => (
          <li key={z.name} className="flex items-center gap-1.5">
            <span className="inline-flex items-center justify-center min-w-4 h-4 px-1 rounded-full text-white font-semibold"
              style={{ backgroundColor: z.colour }}>{z.number}</span>
            <span><span className="text-primary">{z.name}</span> ({z.words})</span>
          </li>
        ))}
      </ul>
    )}
    </>
  )
}
