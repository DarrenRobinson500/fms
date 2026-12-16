import { useEffect, useRef, useState } from 'react'
import { buttonCls, inputCls, linkButtonCls } from '../../../shared/AppShell'
import { mapPoint } from '../../../shared/mapPoint'
import NodeStation from './NodeStation'

// Drawing a draft's route graph on its map. Draw: each click puts a node and joins it to the one before (on a
// node it joins to that; on a path it goes into the path; on a station it is at that station). Select: click a
// node or path to change it, drag a node to move it. Every change is made to the YAML (graphText), so the text
// editor on the Maps page shows it and either can be used. On the Sites page only the drawing is shown.
//
// yaml: the text's editor (useGraphText): apply(change) makes a change and says whether it could.
// preview({ graph, overlay, hold, svgProps }): draws the map (MapsPage Preview).

const near = (p, q) => Math.hypot(p.x - q.x_m, p.y - q.y_m)

// How far p is from the line a-b, and the nearest place on it.
function onLine(p, a, b) {
  const [dx, dy] = [b.x_m - a.x_m, b.y_m - a.y_m]
  const t = Math.min(1, Math.max(0, ((p.x - a.x_m) * dx + (p.y - a.y_m) * dy) / (dx * dx + dy * dy || 1)))
  const at = { x: a.x_m + t * dx, y: a.y_m + t * dy }
  return { at, far: Math.hypot(p.x - at.x, p.y - at.y) }
}

function Field({ label, children }) {
  return <label className="flex items-center gap-1">{label}{children}</label>
}

// A box whose change is made when the person leaves it or presses Enter.
function Box({ label, value, onCommit, ...props }) {
  const [text, setText] = useState(String(value))
  useEffect(() => setText(String(value)), [value])
  const commit = () => { if (text !== String(value) && !onCommit(text)) setText(String(value)) }
  return (
    <Field label={label}>
      <input aria-label={label} value={text} onChange={e => setText(e.target.value)} onBlur={commit}
        onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); commit() } }} {...props} />
    </Field>
  )
}

function Modes({ mode, onMode }) {
  return (
    <div role="group" aria-label="What a click does" className="flex border border-border rounded overflow-hidden">
      {[['draw', 'Draw'], ['select', 'Select']].map(([value, text]) => (
        <button key={value} aria-pressed={mode === value} onClick={() => onMode(value)}
          className={`px-3 py-1.5 text-sm ${mode === value ? 'bg-primary text-white' : 'text-primary hover:bg-background'}`}>{text}</button>
      ))}
    </div>
  )
}

// onAddStation, onMoveStation: see NodeStation.
export default function GraphDrawing({ graph, stations, yaml, preview, onAddStation, onMoveStation }) {
  const [mode, setMode] = useState(() => (graph.nodes.length ? 'select' : 'draw'))
  const [last, setLast] = useState(null)       // Draw: the node the next click is joined to
  const [chosen, setChosen] = useState(null)   // Select: { node: key } or { edge: [from, to] }
  const [drag, setDrag] = useState(null)       // { key, x, y, moved }
  const [cursor, setCursor] = useState(null)
  const [width, setWidth] = useState('1.2')
  const [problem, setProblem] = useState('')

  const nodeAt = (key) => graph.nodes.find(n => n.key === key)
  const lastNode = last && nodeAt(last)
  const node = chosen?.node != null ? nodeAt(chosen.node) : null
  const edge = chosen?.edge ? graph.edges.find(e => e.from === chosen.edge[0] && e.to === chosen.edge[1]) : null
  const used = new Set(graph.nodes.map(n => n.station).filter(Boolean))
  const free = stations.filter(s => s.is_active && !used.has(s.name))

  const apply = (change) => {
    const done = yaml.apply(change, last)
    setProblem(done ? '' : 'The YAML has a mistake in it: put that right first, then draw.')
    return done
  }
  const change = (next) => { setMode(next); setLast(null); setChosen(null); setCursor(null) }

  const hitNode = (p, r) => {
    const [first] = graph.nodes.map(n => ({ n, d: near(p, n) })).filter(h => h.d < r * 2.5).sort((a, b) => a.d - b.d)
    return first?.n
  }
  const hitEdge = (p, r) => {
    const [first] = graph.edges.map(e => ({ e, a: nodeAt(e.from), b: nodeAt(e.to) })).filter(h => h.a && h.b)
      .map(h => ({ ...h, ...onLine(p, h.a, h.b) })).filter(h => h.far < r * 1.5).sort((a, b) => a.far - b.far)
    return first
  }
  // Nearly level with, or straight above or below, the node before: exactly so. Corridors are mostly square.
  const straight = (p, r) => (!lastNode ? p : {
    x: Math.abs(p.x - lastNode.x_m) < r * 1.5 ? lastNode.x_m : p.x,
    y: Math.abs(p.y - lastNode.y_m) < r * 1.5 ? lastNode.y_m : p.y,
  })

  const draw = (p, r) => {
    const n = hitNode(p, r)
    if (n && n.key === last) return setLast(null)   // the same node again (or a double click) ends the path
    let key = n?.key
    const station = !n && free.find(s => near(p, s) < r * 2.5)
    const path = !n && !station && hitEdge(p, r)
    const metres = Number(width) > 0 ? Number(width) : 1.2
    if (apply(g => {
      if (station) g.setStation(key = g.addNode(station.x_m, station.y_m), station.name)
      else if (path) key = g.splitEdge(path.e.from, path.e.to, path.at.x, path.at.y)
      else if (!n) { const at = straight(p, r); key = g.addNode(at.x, at.y) }
      if (lastNode) g.addEdge(last, key, metres)
    })) setLast(key)
  }

  const svgProps = (r) => ({
    style: { cursor: mode === 'draw' ? 'crosshair' : drag ? 'grabbing' : 'default', touchAction: 'none',
      userSelect: 'none', WebkitUserSelect: 'none' },   // or a press that moves selects the labels' text
    onPointerDown: (e) => {
      const p = e.button === 0 && mapPoint(e)
      if (!p) return
      if (mode === 'draw') return draw(p, r)
      const n = hitNode(p, r)
      const path = !n && hitEdge(p, r)
      setChosen(n ? { node: n.key } : path ? { edge: [path.e.from, path.e.to] } : null)
      if (n) {
        e.currentTarget.setPointerCapture?.(e.pointerId)
        setDrag({ key: n.key, x: n.x_m, y: n.y_m, moved: false })
      }
    },
    onPointerMove: (e) => {
      const p = mapPoint(e)
      if (!p) return
      setCursor(p)
      if (drag && (drag.moved || near(p, nodeAt(drag.key) || { x_m: drag.x, y_m: drag.y }) > r)) setDrag({ ...drag, ...p, moved: true })
    },
    onPointerUp: () => {
      if (drag?.moved) apply(g => g.moveNode(drag.key, drag.x, drag.y))
      setDrag(null)
    },
    onPointerCancel: () => setDrag(null),
    onPointerLeave: () => setCursor(null),
  })

  const remove = () => {
    if (node && apply(g => g.removeNode(node.key))) setChosen(null)
    if (edge && apply(g => g.removeEdge(edge.from, edge.to))) setChosen(null)
  }
  // In Draw the next click is then joined to the node it was joined to before, so drawing carries on from there.
  const undo = () => {
    if (!yaml.canUndo) return
    const from = yaml.undo()
    setLast(mode === 'draw' ? from : null)
    setChosen(null)
    setProblem('')
  }

  // Esc ends the path being drawn, or lets go of what is selected; Delete removes it; Ctrl+Z undoes. Not while
  // typing in a box or in the YAML, which have their own.
  const keys = useRef(null)
  keys.current = (e) => {
    if (e.target.closest?.('input:not([type=checkbox]), textarea, select, .monaco-editor')) return
    if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === 'z') { e.preventDefault(); undo(); return }
    if (e.key === 'Escape') { setLast(null); setChosen(null) }
    else if ((e.key === 'Delete' || e.key === 'Backspace') && (node || edge)) { e.preventDefault(); remove() }
  }
  useEffect(() => {
    const onKey = (e) => keys.current(e)
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  const rename = (to) => {
    const name = to.trim()
    if (!name || nodeAt(name)) { setProblem(name ? `There is already a node called ${name}.` : 'A node needs a name.'); return false }
    const done = apply(g => g.renameNode(node.key, name))
    if (done) setChosen({ node: name })
    return done
  }
  const move = (x, y) => Number.isFinite(x) && Number.isFinite(y) && apply(g => g.moveNode(node.key, x, y))
  const metres = (text) => (text.trim() === '' ? NaN : Number(text))

  const shown = drag?.moved ? { ...graph, nodes: graph.nodes.map(n => (n.key === drag.key ? { ...n, x_m: drag.x, y_m: drag.y } : n)) } : graph
  const overlay = (r, byKey) => {
    const ringed = byKey[mode === 'draw' ? last : chosen?.node]
    const [a, b] = edge ? [byKey[edge.from], byKey[edge.to]] : []
    return (
      <g pointerEvents="none">
        {a && b && <line data-testid="chosen-edge" x1={a.x_m} y1={-a.y_m} x2={b.x_m} y2={-b.y_m} stroke="#b45309" strokeWidth={r * 1.2} />}
        {mode === 'draw' && lastNode && cursor && (
          <line x1={lastNode.x_m} y1={-lastNode.y_m} x2={straight(cursor, r).x} y2={-straight(cursor, r).y} stroke="#b45309" strokeWidth={r * 0.5}
            strokeDasharray={`${r * 1.5} ${r}`} />
        )}
        {ringed && <circle data-testid="chosen-node" cx={ringed.x_m} cy={-ringed.y_m} r={r * 3} fill="none" stroke="#b45309" strokeWidth={r * 0.7} />}
      </g>
    )
  }

  return (
    <div className="space-y-2 text-sm text-muted">
      <div className="flex flex-wrap items-center gap-3">
        <Modes mode={mode} onMode={change} />
        {mode === 'draw' && (
          <Field label="Path width (m)">
            <input type="number" min="0.1" step="0.1" className={`${inputCls} w-20`} value={width} onChange={e => setWidth(e.target.value)} />
          </Field>
        )}
        {mode === 'draw' && last && <button className={linkButtonCls} onClick={() => setLast(null)}>Finish this path</button>}
        <button className={`${linkButtonCls} disabled:opacity-50`} disabled={!yaml.canUndo} onClick={undo} title="Ctrl+Z">Undo</button>
        <span className="ml-auto tabular-nums" data-testid="cursor">{cursor && `${cursor.x.toFixed(2)}, ${cursor.y.toFixed(2)} m`}</span>
        <span className="text-xs">{yaml.changed ? (yaml.errors.length ? 'Put the problems right to save' : 'Not saved') : 'Saved'}</span>
        <button className={buttonCls} disabled={!yaml.canSave} onClick={yaml.save}>Save</button>
      </div>
      {mode === 'draw' ? (
        <p className="text-xs">
          Click to place nodes; each is joined to the one before. Click a node to join to it, or a path to branch off it.
          Double-click, or press Esc, to finish a path. Ctrl+Z undoes.
        </p>
      ) : <p className="text-xs">Click a node or path to change it, below the map: a node can be made a station there. Drag a node to move it.</p>}
      {/* What comes and goes is below the map, so the map does not move under the pointer. */}
      {preview({ graph: shown, overlay, hold: !!drag, svgProps })}
      {problem && <p role="alert" className="text-danger">{problem}</p>}
      {node && (
        <div role="group" aria-label={`Node ${node.key}`} className="flex flex-wrap items-center gap-3">
          <Box label="Node" value={node.key} onCommit={rename} className={`${inputCls} w-32`} maxLength={50} />
          <Box label="x (m)" type="number" step="any" value={node.x_m} className={`${inputCls} w-20`} onCommit={t => move(metres(t), node.y_m)} />
          <Box label="y (m)" type="number" step="any" value={node.y_m} className={`${inputCls} w-20`} onCommit={t => move(node.x_m, metres(t))} />
          <NodeStation key={node.key} node={node} graph={graph} stations={stations} free={free} onAdd={onAddStation} onMove={onMoveStation}
            onLink={to => apply(g => g.setStation(node.key, to))} />
          <button className={`${linkButtonCls} text-danger`} onClick={remove}>Delete node</button>
        </div>
      )}
      {edge && (
        <div role="group" aria-label={`Path ${edge.from} to ${edge.to}`} className="flex flex-wrap items-center gap-3">
          <span>Path {edge.from} to {edge.to}</span>
          <Box label="Width (m)" type="number" min="0.1" step="0.1" value={edge.width_m ?? ''} className={`${inputCls} w-20`}
            onCommit={t => metres(t) > 0 && apply(g => g.setEdge(edge.from, edge.to, { width: metres(t) }))} />
          <label className="flex items-center gap-1">
            <input type="checkbox" checked={!!edge.one_way} onChange={e => { const oneWay = e.target.checked; apply(g => g.setEdge(edge.from, edge.to, { oneWay })) }} />
            One way, {edge.from} to {edge.to} only
          </label>
          <button className={`${linkButtonCls} text-danger`} onClick={remove}>Delete path</button>
        </div>
      )}
    </div>
  )
}
