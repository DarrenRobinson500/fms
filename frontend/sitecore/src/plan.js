// Where a floor plan picture is in the site frame (apps.map.models.FloorPlan): m_per_px, the place of its
// top-left corner (x_m, y_m), and how far it is turned (theta_rad, anticlockwise; the pages only ever set 0).
// Pixels run right and down from the top-left corner; metres run right and up.

export const isAligned = (plan) => plan?.m_per_px > 0

export function toMetres(a, px, py) {
  const c = Math.cos(a.theta_rad) * a.m_per_px
  const s = Math.sin(a.theta_rad) * a.m_per_px
  return { x: a.x_m + c * px + s * py, y: a.y_m + s * px - c * py }
}

export const corners = (plan) => [[0, 0], [plan.width_px, 0], [plan.width_px, plan.height_px], [0, plan.height_px]]
  .map(([px, py]) => toMetres(plan, px, py))

// The picture straight, at this size, with its bottom-left corner at (left, bottom).
export const placed = (plan, m_per_px, left, bottom) =>
  ({ m_per_px, x_m: left, y_m: bottom + plan.height_px * m_per_px, theta_rad: 0 })

// For an SVG drawn in metres with y as -y: the transform that puts a picture drawn in pixels where it belongs.
export const svgTransform = (a) =>
  `translate(${a.x_m} ${-a.y_m}) rotate(${(-a.theta_rad * 180) / Math.PI}) scale(${a.m_per_px})`

// Where a plan's bottom-left corner goes to begin with: the corner of the robots' scan, or 0, 0 without one.
export const originOf = (version) => (version?.width_cells ? { x: version.origin_x_m, y: version.origin_y_m } : { x: 0, y: 0 })
