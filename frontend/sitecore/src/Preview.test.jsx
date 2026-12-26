import { cleanup, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { Preview } from './components/Preview'

const square = (x1, y1, x2, y2) => ({ coordinates: [[[x1, y1], [x2, y1], [x2, y2], [x1, y2], [x1, y1]]] })
const VERSION = { id: 1, status: 'draft', number: null, next_number: 2, width_cells: 100, height_cells: 100, resolution_m: 0.2, origin_x_m: 0, origin_y_m: 0 }

describe('zones on a map', () => {
  afterEach(cleanup)

  it('are numbered at their corner, and named with their kind under the map', () => {
    const zones = [{ name: 'Slow band', kind: 'slow', polygon: square(2, 5, 12, 9) },
      { name: 'No pictures at the wall', kind: 'no_camera', polygon: square(17, 0, 19, 1) }]
    render(<Preview version={VERSION} grid={false} graph={{ nodes: [], edges: [], zones }} />)
    const badge = screen.getByTestId('zone-No pictures at the wall')
    expect(badge.textContent).toBe('2')
    expect(['cx', 'cy'].map(a => Number(badge.querySelector('circle').getAttribute(a)))).toEqual([17, -1])
    const listed = within(screen.getByRole('list', { name: 'Zones' })).getAllByRole('listitem').map(li => li.textContent)
    expect(listed).toEqual(['1Slow band (slow)', '2No pictures at the wall (no camera)'])
  })

  it('leave no list when there are none', () => {
    render(<Preview version={VERSION} grid={false} graph={{ nodes: [], edges: [], zones: [] }} />)
    expect(screen.queryByRole('list', { name: 'Zones' })).toBeNull()
  })
})
