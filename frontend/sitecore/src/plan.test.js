import { describe, expect, it } from 'vitest'
import { corners, placed, toMetres } from './plan'

const near = (got, want) => Object.entries(want).forEach(([k, v]) => expect(got[k]).toBeCloseTo(v, 6))

describe('where a floor plan is', () => {
  it('is straight, its bottom-left corner where it was put', () => {
    const plan = { width_px: 1000, height_px: 500 }
    const at = { ...plan, ...placed(plan, 0.02, 3, -1) }
    near(at, { m_per_px: 0.02, x_m: 3, y_m: 9, theta_rad: 0 })
    const [topLeft, , bottomRight, bottomLeft] = corners(at)
    near(topLeft, { x: 3, y: 9 })
    near(bottomRight, { x: 23, y: -1 })
    near(bottomLeft, { x: 3, y: -1 })
  })

  it('allows for a turn, anticlockwise', () => {
    near(toMetres({ m_per_px: 0.05, x_m: 0, y_m: 0, theta_rad: Math.PI / 2 }, 100, 0), { x: 0, y: 5 })
  })
})
