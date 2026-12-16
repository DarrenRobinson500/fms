import { describe, expect, it } from 'vitest'
import { robotState } from './useFleetFeed'

describe('robotState', () => {
  it('shows a robot scanning a floor as such, also when it is out of touch in a dead spot', () => {
    expect(robotState({ online: true, operating_mode: 'TEACHIN' })).toEqual({ label: 'Scanning a floor', tone: 'accent' })
    expect(robotState({ online: false, operating_mode: 'TEACHIN' }).label).toBe('Scanning a floor (out of touch)')
    expect(robotState({ online: false, operating_mode: 'AUTOMATIC' }).label).toBe('Offline')
    expect(robotState({ online: true, operating_mode: 'MANUAL' }).label).toBe('Manual mode')
  })
})
