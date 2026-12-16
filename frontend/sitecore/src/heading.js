// The way a robot faces as it arrives at the node along a path, radians: what its heading at a station most likely is.
export function arrivalHeading(graph, node) {
  const paths = graph.edges.filter(e => e.to === node.key || (e.from === node.key && !e.one_way))
  const path = paths.find(e => e.one_way) || paths[0]
  const from = path && graph.nodes.find(n => n.key === (path.to === node.key ? path.from : path.to))
  if (!from) return 0
  // Cut, not rounded: the server refuses a heading over pi.
  return Math.trunc(Math.atan2(node.y_m - from.y_m, node.x_m - from.x_m) * 1e4) / 1e4
}
