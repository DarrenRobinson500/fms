import { describe, expect, it } from 'vitest'
import { changeGraph, readGraph } from './graphText'

// As the server writes an empty graph and a full one (apps.map.graph_yaml.to_yaml).
const EMPTY = `nodes:                 # metres, x right and y up
  {}
edges: []
stations: []
passing: []
doors: []
lifts: []
zones: []
`
const FULL = `nodes:                 # metres, x right and y up
  A: [1, 1]   # by the door
  B: [8, 1]
  1: [8, 5]
edges:                 # [from, to, width in metres]
  - [A, B, 1.2, {max_speed: 0.8}]
  - [B, 1, 1.5]
stations:
  - {name: Ward 3, node: A}
passing: [B]
doors: []
lifts: []
zones:
  - {name: Theatre, kind: keep_out, polygon: [[1, 1], [4, 1], [4, 3]]}
`
const read = (text) => {
  const g = readGraph(text)
  return { nodes: g.nodes.map(n => `${n.key} ${n.x_m},${n.y_m}${n.station ? ` ${n.station}` : ''}`),
    edges: g.edges.map(e => `${e.from}-${e.to} ${e.width_m}${e.one_way ? ' one way' : ''}`) }
}

describe('a route graph changed by drawing', () => {
  it('starts an empty one', () => {
    const text = changeGraph(EMPTY, g => {
      const a = g.addNode(1.234, 2)
      g.addEdge(a, g.addNode(5, 2), 1.2)
      g.setStation(a, 'Ward 3')
    })
    expect(read(text)).toEqual({ nodes: ['N1 1.23,2 Ward 3', 'N2 5,2'], edges: ['N1-N2 1.2'] })
    expect(text).toContain('  N1: [1.23, 2]\n')
    expect(text).toContain('  - [N1, N2, 1.2]\n')
    expect(text).toContain('# metres, x right and y up')
    expect(read(changeGraph('', g => g.addNode(1, 1)))).toEqual({ nodes: ['N1 1,1'], edges: [] })
  })

  it('keeps comments, speeds, zones and the rest', () => {
    const text = changeGraph(FULL, g => g.moveNode('B', 9, 1.5))
    expect(text).toContain('B: [9, 1.5]')
    for (const kept of ['# by the door', '[A, B, 1.2, {max_speed: 0.8}]', '{name: Ward 3, node: A}', 'passing: [B]',
      '{name: Theatre, kind: keep_out, polygon: [[1, 1], [4, 1], [4, 3]]}']) expect(text).toContain(kept)
  })

  it('joins two nodes once, whichever way round, and never one to itself', () => {
    expect(changeGraph(FULL, g => { g.addEdge('B', 'A', 2); g.addEdge('A', 'A', 2) })).toBe(changeGraph(FULL, () => {}))
    expect(read(changeGraph(FULL, g => g.addEdge('A', '1', 2))).edges).toContain('A-1 2')
  })

  it('puts a node part way along an edge, both halves like the whole', () => {
    const text = changeGraph(FULL, g => g.splitEdge('A', 'B', 4, 1))
    expect(read(text).edges).toEqual(['A-N1 1.2', 'N1-B 1.2', 'B-1 1.5'])
    expect(text.match(/max_speed: 0.8/g)).toHaveLength(2)
  })

  it('takes a node out of everything that names it', () => {
    const text = changeGraph(FULL, g => g.removeNode('B'))
    expect(read(text)).toEqual({ nodes: ['A 1,1 Ward 3', '1 8,5'].sort(), edges: [] })
    expect(text).toMatch(/edges:[^-]*\[\]/)
    expect(text).toContain('passing: []')
    expect(read(changeGraph(text, g => g.addEdge('A', '1', 1))).edges).toEqual(['A-1 1'])
  })

  it('renames a node everywhere, quoting a name YAML would read as something else', () => {
    expect(read(changeGraph(FULL, g => g.renameNode('A', 'Lobby')))).toEqual(
      { nodes: ['1 8,5', 'Lobby 1,1 Ward 3', 'B 8,1'], edges: ['Lobby-B 1.2', 'B-1 1.5'] })
    const text = changeGraph(FULL, g => g.renameNode('B', 'no'))
    expect(text).toContain('"no": [8, 1]')
    expect(text).toContain('passing: ["no"]')
  })

  it('sets an edge one way and back, and moves a station', () => {
    const oneWay = changeGraph(FULL, g => g.setEdge('B', '1', { width: 2, oneWay: true }))
    expect(oneWay).toContain('[B, 1, 2, {one_way: true}]')
    expect(changeGraph(oneWay, g => g.setEdge('1', 'B', { oneWay: false }))).toContain('[B, 1, 2]')
    const moved = changeGraph(FULL, g => { g.setStation('A', ''); g.setStation('B', 'Ward 3') })
    expect(read(moved).nodes).toEqual(['1 8,5', 'A 1,1', 'B 8,1 Ward 3'])
    expect(moved).toContain('passing: []')   // one kind of place
  })

  it('leaves text that is not a graph alone', () => {
    expect(changeGraph('nodes: [', g => g.addNode(1, 1))).toBeNull()
    expect(changeGraph('- a', g => g.addNode(1, 1))).toBeNull()
  })
})
