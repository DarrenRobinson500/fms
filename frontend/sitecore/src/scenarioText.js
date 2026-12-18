// Changes to a scenario's YAML made by the pickers above the editor (ScenarioPickers), and what the editor offers
// as you type. The text stays the one source: each change is to the text, checked like any edit.

const TOP_KEY = /^[A-Za-z_][\w]*\s*:/

// YAML for a plain value: quoted only if it has to be.
export function scalar(value) {
  const s = String(value)
  return /^[\w. /()-]+$/.test(s) && !/^[\s-]|\s$|: | #/.test(s) && !/^(true|false|null|yes|no|on|off|~)$/i.test(s)
    && !/^[-+]?[\d.]+$/.test(s) ? s : JSON.stringify(s)
}

// The text with its floor: line naming ref (a comment after it kept), or one added after site: (or at the top).
export function setFloor(text, ref) {
  const lines = (text || '').split('\n')
  const i = lines.findIndex(l => /^floor\s*:/.test(l))
  if (i >= 0) {
    const comment = lines[i].match(/\s+#.*$/)
    lines[i] = `floor: ${scalar(ref)}${comment ? comment[0] : ''}`
    return lines.join('\n')
  }
  const site = lines.findIndex(l => /^site\s*:/.test(l))
  lines.splice(site >= 0 ? site + 1 : 0, 0, `floor: ${scalar(ref)}`)
  return lines.join('\n')
}

// The next free number for serials R01, R02 …: one past the highest of serials like R<n> already used.
export function nextSerialNumber(serials) {
  const used = (serials || []).map(s => String(s).match(/^R(\d+)$/)).filter(Boolean).map(m => Number(m[1]))
  return Math.max(0, ...used) + 1
}

// The text with robots added at the end of robots: (a robots: list made if there is none): one robot, or a group
// of count with a start node each. serials: those already used, so the new ones do not clash.
export function addRobots(text, { model, count, nodes, serials = [] }) {
  const first = nextSerialNumber(serials)
  const entry = count === 1
    ? `  - {serial: R${String(first).padStart(2, '0')}, model: ${scalar(model)}, node: ${scalar(nodes[0])}}`
    : `  - {count: ${count}, serial: 'R{:02d}', first: ${first}, model: ${scalar(model)}, nodes: [${nodes.map(scalar).join(', ')}]}`
  const lines = (text || '').replace(/\n+$/, '').split('\n')
  const start = lines.findIndex(l => /^robots\s*:/.test(l))
  if (start < 0) return [...lines, 'robots:', entry, ''].join('\n')
  if (/^robots\s*:\s*\[\s*\]\s*(#.*)?$/.test(lines[start])) lines[start] = 'robots:'
  let end = start + 1
  while (end < lines.length && !TOP_KEY.test(lines[end])) end += 1
  while (end > start + 1 && !lines[end - 1].trim()) end -= 1   // after the last robot, before any blank lines
  lines.splice(end, 0, entry)
  return [...lines, ''].join('\n')
}

// A scenario's schema with its floor's nodes offered for where a robot starts (node:, nodes:), so the editor's list
// has them. The schema is the server's (apps.sim.scenario_services.schemas); nodes come from the floor drawn.
export function withNodes(schema, nodes) {
  if (!schema || !nodes?.length) return schema
  const defs = schema.$defs || {}
  const robot = defs.RobotSpec?.properties
  const group = defs.RobotGroup?.properties
  return {
    ...schema,
    $defs: {
      ...defs,
      ...(robot && { RobotSpec: { ...defs.RobotSpec, properties: { ...robot, node: { ...robot.node, enum: nodes } } } }),
      ...(group && { RobotGroup: { ...defs.RobotGroup, properties: { ...group,
        nodes: { ...group.nodes, items: { ...(group.nodes?.items || {}), enum: nodes } } } } }),
    },
  }
}

// Whether the editor should open its list by itself: the cursor is on the value of floor:, model:, node: or in the
// list after nodes: (column counts from 1, as Monaco's does).
export function wantsSuggestions(line, column) {
  const before = (line || '').slice(0, column - 1)
  if (/#/.test(before)) return false
  return /^floor:\s*[^,{}[\]]*$/.test(before)
    || /\b(model|node):\s*[^,{}[\]]*$/.test(before)
    || /\bnodes:\s*\[[^\]]*$/.test(before)
}
