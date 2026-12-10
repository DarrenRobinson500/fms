// ── Tables Markdown can hold ──────────────────────────────────────────────────
// The rich-text editor (copied from blue's frontend/markdown-tables) saves its text as Markdown, whose tables are one
// header row of one-line cells. A table the Markdown writer (tiptap-markdown, html off) can't hold
// (a cell of two paragraphs or a line break, a first row that isn't a header, merged cells) it
// writes as the word "[table]", and the table is lost on save. So in a cell Enter does nothing; a
// table is put back into that shape as it's edited (or pasted); and text with a lost table is never
// saved (unsavable).
//
// Imports nothing: each app passes its own Extension (@tiptap/core) and Plugin (@tiptap/pm/state),
// so an editor never mixes two copies of Tiptap.

const CELLS = ['tableCell', 'tableHeader']

const inCell = state => {
  const { $from } = state.selection
  for (let d = $from.depth; d > 0; d--) if (CELLS.includes($from.node(d).type.name)) return true
  return false
}

// One cell's content as a single line: its paragraphs (and line breaks) joined by spaces.
function oneLine(cell, schema) {
  const parts = []
  cell.descendants(node => {
    if (!node.isTextblock) return true
    if (parts.length) parts.push(schema.text(' '))
    node.content.forEach(child => parts.push(child.type.name === 'hardBreak' ? schema.text(' ') : child))
    return false
  })
  return schema.nodes.paragraph.create(null, parts)
}

// The table in Markdown's shape, or null if it is already.
function markdownTable(table, schema) {
  let changed = false
  const rows = []
  table.forEach((row, _, r) => {
    const cells = []
    row.forEach(cell => {
      const type = schema.nodes[r ? 'tableCell' : 'tableHeader']
      const single = cell.childCount === 1 && cell.firstChild.type.name === 'paragraph'
        && !cell.firstChild.content.content.some(n => n.type.name === 'hardBreak')
      if (cell.type === type && single) { cells.push(cell); return }
      changed = true
      cells.push(type.create(cell.attrs, single ? cell.content : oneLine(cell, schema)))
    })
    rows.push(row.type.create(row.attrs, cells))
  })
  return changed ? table.type.create(table.attrs, rows) : null
}

export function createMarkdownTables({ Extension, Plugin }) {
  return Extension.create({
    name: 'markdownTables',
    priority: 200,                                   // before the editor's own Enter
    addKeyboardShortcuts() {
      const stay = () => inCell(this.editor.state)    // a cell is one line
      return { Enter: stay, 'Shift-Enter': stay, 'Mod-Enter': stay }
    },
    addProseMirrorPlugins() {
      const editor = this.editor
      return [new Plugin({
        appendTransaction(trs, _old, state) {
          if (!editor.isEditable || !trs.some(tr => tr.docChanged)) return null
          const fixes = []
          state.doc.descendants((node, pos) => {
            if (node.type.name !== 'table') return true
            const fixed = markdownTable(node, state.schema)
            if (fixed) fixes.push([pos, node, fixed])
            return false
          })
          if (!fixes.length) return null
          const tr = state.tr
          for (const [pos, node, fixed] of fixes.reverse()) tr.replaceWith(pos, pos + node.nodeSize, fixed)
          return tr
        },
      })]
    },
  })
}

// The Markdown with each table's header (and its rule) widened to its widest row. Markdown drops
// a row's cells beyond the header's, so a row left wider than its header (a review change to a
// column rejected after the change removing its header was accepted: PPL-1 on AWS, 4 November)
// would show without them, and lose them on the next save. Widened, they show under an empty
// header. A table already as wide as its rows is unchanged.
const RULE = /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/
const cellCount = line => {
  const inner = line.trim().replace(/^\|/, '').replace(/(^|[^\\])\|$/, '$1')
  return inner.split(/(?<!\\)\|/).length
}

export function widenTables(markdown) {
  if (!markdown || !markdown.includes('|')) return markdown
  const lines = markdown.split('\n')
  for (let i = 0; i + 1 < lines.length; i++) {
    if (!lines[i].includes('|') || !RULE.test(lines[i + 1]) || !lines[i + 1].includes('-')) continue
    let end = i + 2
    while (end < lines.length && lines[end].trim().startsWith('|')) end++
    const width = Math.max(...lines.slice(i, end).filter((_, k) => k !== 1).map(cellCount))
    const extra = width - cellCount(lines[i])
    if (extra > 0) {
      const widen = (line, cell) => line.replace(/\s*$/, '') + (line.trim().endsWith('|') ? '' : ' |') + cell.repeat(extra)
      lines[i] = widen(lines[i], '  |')
      lines[i + 1] = widen(lines[i + 1], ' --- |')
    }
    i = end - 1
  }
  return lines.join('\n')
}

// What in the Markdown the writer couldn't hold (e.g. "table"), or null. It writes such a node as
// its name in brackets ("[table]"); typed brackets come out escaped ("\[table\]"). Only the nodes
// that can end up that way are looked for: productcore's variables are written "[name]" too.
const LOSABLE = ['table', 'tableRow', 'tableCell', 'tableHeader', 'hardBreak']

export function unsavable(markdown, schema) {
  for (const name of LOSABLE) {
    if (schema.nodes[name] && new RegExp(`(^|[^\\\\])\\[${name}\\]`).test(markdown)) return name
  }
  return null
}

// The editor's message for a change that would lose `lost` (a node name from unsavable).
export const lostMessage = lost =>
  `Not saved: the last change would lose a ${lost === 'table' ? 'table' : 'part of the document'}, because ` +
  (lost === 'table' ? 'a table can only have single-line cells and no merged cells'
                    : 'the document is saved as plain text') +
  '. Undo it (Ctrl+Z), then try again.'
