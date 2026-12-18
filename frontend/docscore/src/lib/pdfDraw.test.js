import { describe, expect, it } from 'vitest'
import { colour, pathSteps } from './pdfDraw'

describe('colour', () => {
  it('as red, green, blue; a see-through one as it looks on white; nothing for one not seen', () => {
    expect(colour('rgb(1, 2, 3)')).toEqual([1, 2, 3])
    expect(colour('rgba(0, 0, 0, 0.5)')).toEqual([128, 128, 128])
    expect(colour('rgba(0, 0, 0, 0)')).toBeNull()
    expect(colour('none')).toBeNull()
  })
})

describe('pathSteps', () => {
  it('lines and curves, and where and which way it ends', () => {
    const { steps, end, angle } = pathSteps('M 0 0 L 10 0 Q 20 0 20 10 L 20 30')
    expect(steps.map(s => s.op)).toEqual(['m', 'l', 'c', 'l'])
    expect(steps[2].c.slice(-2)).toEqual([20, 10])
    expect(end).toEqual([20, 30])
    expect(angle).toBeCloseTo(Math.PI / 2)
  })
  it("a curve's end points the way its last handle does", () => {
    expect(pathSteps('M0,0 C50,0 50,40 100,40').angle).toBe(0)
  })
})
