import { describe, expect, it } from 'vitest'
import { addRobots, nextSerialNumber, setFloor, wantsSuggestions, withNodes } from './scenarioText'

const TEXT = `name: ward_day
site: Sim ward_day
floor: small_loop           # the floor
robots:
  - {serial: R01, model: tug, node: A}

missions:
  - {every_s: 60, stations: [Pharmacy, Ward 3]}
`

describe('scenario text from the pickers', () => {
  it('sets the floor, keeping its comment, or adds the line after site:', () => {
    expect(setFloor(TEXT, 'Hospital / Ward B')).toContain('floor: Hospital / Ward B           # the floor\n')
    expect(setFloor('name: x\nsite: Sim x\nrobots: []\n', 'Hospital / Ward B'))
      .toBe('name: x\nsite: Sim x\nfloor: Hospital / Ward B\nrobots: []\n')
    expect(setFloor(TEXT, 'Main: east / 2')).toContain('floor: "Main: east / 2"')
  })

  it('adds one robot or a group after the last robot, numbered after those there', () => {
    const one = addRobots(TEXT, { model: 'tug', count: 1, nodes: ['B'], serials: ['R01'] })
    expect(one).toContain('  - {serial: R01, model: tug, node: A}\n  - {serial: R02, model: tug, node: B}\n\nmissions:')
    const group = addRobots(TEXT, { model: 'uv', count: 3, nodes: ['B', 'C', 'D'], serials: ['R01', 'R02'] })
    expect(group).toContain("  - {count: 3, serial: 'R{:02d}', first: 3, model: uv, nodes: [B, C, D]}\n\nmissions:")
    expect(addRobots('name: x\nrobots: []\n', { model: 'tug', count: 1, nodes: ['A'] }))
      .toBe('name: x\nrobots:\n  - {serial: R01, model: tug, node: A}\n')
    expect(addRobots('name: x\n', { model: 'tug', count: 1, nodes: ['Ward 3'] }))
      .toBe('name: x\nrobots:\n  - {serial: R01, model: tug, node: Ward 3}\n')
    expect(nextSerialNumber(['R01', 'SIM07', 'R09'])).toBe(10)
  })

  it('offers the floor\'s nodes where a robot starts', () => {
    const schema = { properties: {}, $defs: {
      RobotSpec: { properties: { node: { type: 'string' }, model: { enum: ['tug'] } } },
      RobotGroup: { properties: { nodes: { type: 'array', items: { type: 'string' } } } } } }
    const offered = withNodes(schema, ['A', 'B'])
    expect(offered.$defs.RobotSpec.properties.node.enum).toEqual(['A', 'B'])
    expect(offered.$defs.RobotSpec.properties.model.enum).toEqual(['tug'])
    expect(offered.$defs.RobotGroup.properties.nodes.items).toEqual({ type: 'string', enum: ['A', 'B'] })
    expect(withNodes(schema, [])).toBe(schema)
  })

  it('opens the editor\'s list on the value of floor:, model:, node: and in nodes: [ ]', () => {
    const at = (line) => wantsSuggestions(line.replace('|', ''), line.indexOf('|') + 1)
    expect(at('floor: |')).toBe(true)
    expect(at('floor: Hosp|')).toBe(true)
    expect(at('  - {serial: R01, model: |')).toBe(true)
    expect(at('  - {serial: R01, model: tug, node: |}')).toBe(true)
    expect(at('  - {count: 2, nodes: [A, |]}')).toBe(true)
    expect(at('  - {serial: |R01}')).toBe(false)
    expect(at('site: |')).toBe(false)
    expect(at('floor: x  # a |')).toBe(false)
  })
})
