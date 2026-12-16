// Where the pointer is on a map drawn as an SVG in metres with y as -y: { x, y } in metres, y up. For a handler
// on the SVG itself. Null where the browser cannot say (jsdom).
export function mapPoint(event) {
  const svg = event.currentTarget
  const matrix = svg.getScreenCTM?.()
  if (!matrix || typeof svg.createSVGPoint !== 'function') return null
  const p = svg.createSVGPoint()
  p.x = event.clientX
  p.y = event.clientY
  const at = p.matrixTransform(matrix.inverse())
  return { x: at.x, y: -at.y }
}
