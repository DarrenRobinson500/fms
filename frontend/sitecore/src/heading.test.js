import { describe, expect, it } from 'vitest'
import { arrivalHeading } from './heading'

const nodes = [{ key: 'A', x_m: 0, y_m: 0 }, { key: 'B', x_m: 0, y_m: 5 }, { key: 'C', x_m: 5, y_m: 0 }]
const heading = (key, edges) => arrivalHeading({ nodes, edges }, nodes.find(n => n.key === key))

describe('the heading suggested for a station', () => {
  it('is the way a robot faces as it arrives, whichever way round the path was drawn', () => {
    expect(heading('B', [{ from: 'A', to: 'B' }])).toBeCloseTo(Math.PI / 2, 3)
    expect(heading('A', [{ from: 'A', to: 'B' }])).toBeCloseTo(-Math.PI / 2, 3)
  })
  it('is never over pi, and is 0 where no path arrives', () => {
    expect(heading('A', [{ from: 'C', to: 'A' }])).toBeLessThanOrEqual(Math.PI)
    expect(heading('A', [{ from: 'A', to: 'B', one_way: true }])).toBe(0)
  })
})
