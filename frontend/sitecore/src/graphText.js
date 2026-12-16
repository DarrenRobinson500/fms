// Changes to a route graph made by drawing, as changes to its YAML (apps.map.graph_yaml): the text stays the one
// thing that is edited, checked and saved, and what was typed in it (comments, zones, speeds) is kept.
import { YAMLMap, YAMLSeq, Pair, Scalar, isMap, isScalar, isSeq, parseDocument } from 'yaml'

const name = (node) => String((isScalar(node) ? node.source ?? node.value : node) ?? '')
const round = (v) => Math.round(v * 100) / 100
const MARKED = ['passing', 'doors', 'lifts']

// A name written so YAML reads it back as that text: quoted unless it is plainly a word.
function word(text) {
  const s = new Scalar(text)
  if (!/^[A-Za-z_][\w-]*( [\w-]+)*$/.test(text) || /^(y|n|yes|no|on|off|true|false|null)$/i.test(text)) s.type = Scalar.QUOTE_DOUBLE
  return s
}
function flow(Kind, items) {
  const made = new Kind()
  made.flow = true
  made.items.push(...items)
  return made
}

class Graph {
  constructor(doc) {
    this.doc = doc
  }

  // The map or list under a key of the document, made if it is missing or empty.
  part(key, Kind) {
    const pair = this.doc.contents.items.find(p => name(p.key) === key)
    const is = Kind === YAMLMap ? isMap : isSeq
    if (pair && is(pair.value) && (pair.value.items.length || !pair.value.flow)) return pair.value
    const made = new Kind()
    if (pair?.value) made.commentBefore = pair.value.commentBefore ?? pair.value.comment
    if (pair) pair.value = made
    else this.doc.contents.items.push(new Pair(new Scalar(key), made))
    return made
  }
  list(key) {
    const found = this.doc.contents.items.find(p => name(p.key) === key)?.value
    return isMap(found) || isSeq(found) ? found.items : []
  }
  node(key) { return this.list('nodes').find(p => name(p.key) === key) }
  keys() { return this.list('nodes').map(p => name(p.key)) }
  newKey() {
    const taken = new Set(this.keys())
    let n = 1
    while (taken.has(`N${n}`)) n += 1
    return `N${n}`
  }
  edge(a, b) {
    return this.list('edges').find(e => isSeq(e) && [[a, b], [b, a]].some(([f, t]) => name(e.items[0]) === f && name(e.items[1]) === t))
  }
  station(key) { return this.list('stations').find(s => isMap(s) && name(s.get('node', true)) === key) }
  // Takes the matching entries out of a list; a block list left empty is written [].
  drop(key, test) {
    const part = this.doc.contents.items.find(p => name(p.key) === key)?.value
    if (!isMap(part) && !isSeq(part)) return
    part.items = part.items.filter(item => !test(item))
    if (!part.items.length) part.flow = true
  }

  addNode(x, y, key = this.newKey()) {
    this.part('nodes', YAMLMap).items.push(new Pair(word(key), flow(YAMLSeq, [new Scalar(round(x)), new Scalar(round(y))])))
    return key
  }
  moveNode(key, x, y) {
    const pair = this.node(key)
    if (pair) pair.value = flow(YAMLSeq, [new Scalar(round(x)), new Scalar(round(y))])
  }
  addEdge(a, b, width) {
    if (a === b || this.edge(a, b)) return
    this.part('edges', YAMLSeq).items.push(flow(YAMLSeq, [word(a), word(b), new Scalar(width)]))
  }
  setEdge(a, b, { width, oneWay }) {
    const edge = this.edge(a, b)
    if (!edge) return
    if (width != null) edge.items[2] = new Scalar(width)
    if (oneWay == null) return
    if (oneWay) {
      if (!isMap(edge.items[3])) edge.items[3] = flow(YAMLMap, [])
      edge.items[3].set('one_way', true)
    } else if (isMap(edge.items[3])) {
      edge.items[3].delete('one_way')
      if (!edge.items[3].items.length) edge.items.splice(3)
    }
  }
  removeEdge(a, b) {
    const edge = this.edge(a, b)
    this.drop('edges', e => e === edge)
  }
  // A new node part way along an edge: the edge becomes two like it.
  splitEdge(a, b, x, y) {
    const edge = this.edge(a, b)
    const key = this.addNode(x, y)
    if (!edge) return key
    const second = edge.clone()
    second.items[0] = word(key)
    edge.items[1] = word(key)
    const { items } = this.part('edges', YAMLSeq)
    items.splice(items.indexOf(edge) + 1, 0, second)
    return key
  }
  removeNode(key) {
    this.drop('nodes', p => name(p.key) === key)
    this.drop('edges', e => isSeq(e) && [name(e.items[0]), name(e.items[1])].includes(key))
    this.drop('stations', s => isMap(s) && name(s.get('node', true)) === key)
    MARKED.forEach(k => this.drop(k, item => name(item) === key))
  }
  renameNode(key, to) {
    const pair = this.node(key)
    if (!pair) return
    pair.key = word(to)
    for (const e of this.list('edges')) {
      if (isSeq(e)) [0, 1].forEach(i => { if (name(e.items[i]) === key) e.items[i] = word(to) })
    }
    this.station(key)?.set('node', word(to))
    for (const k of MARKED) {
      const items = this.list(k)
      items.forEach((item, i) => { if (name(item) === key) items[i] = word(to) })
    }
  }
  // The station at a node; none for ''. A node is one kind of place, so it stops being a door, lift or passing place.
  setStation(key, station) {
    this.drop('stations', s => isMap(s) && name(s.get('node', true)) === key)
    if (!station) return
    MARKED.forEach(k => this.drop(k, item => name(item) === key))
    this.part('stations', YAMLSeq).items.push(flow(YAMLMap, [new Pair(new Scalar('name'), word(station)), new Pair(new Scalar('node'), word(key))]))
  }
}

// The text with change(graph) made to it; null if it is not YAML that can be changed (its mistakes come first).
export function changeGraph(text, change) {
  const doc = parseDocument(text)
  if (doc.errors.length) return null
  if (!doc.contents || (isScalar(doc.contents) && doc.contents.value == null)) doc.contents = new YAMLMap()
  if (!isMap(doc.contents)) return null
  change(new Graph(doc))
  return doc.toString({ lineWidth: 0, flowCollectionPadding: false })
}

// The graph as drawn, read from the text at once; the server's answer, which also checks it, follows. Zones are
// not drawn here, so they stay as they were.
export function readGraph(text, zones = []) {
  const data = parseDocument(text).toJS() || {}
  const stationAt = Object.fromEntries((data.stations || []).map(s => [String(s?.node), String(s?.name)]))
  const nodes = Object.entries(data.nodes || {}).filter(([, at]) => Array.isArray(at) && at.every(Number.isFinite))
    .map(([key, [x_m, y_m]]) => ({ key, x_m, y_m, kind: stationAt[key] ? 'station' : 'waypoint', station: stationAt[key] || null }))
  const edges = (data.edges || []).filter(Array.isArray)
    .map(([from, to, width_m, options]) => ({ from: String(from), to: String(to), width_m, one_way: !!options?.one_way }))
  return { nodes, edges, zones }
}
