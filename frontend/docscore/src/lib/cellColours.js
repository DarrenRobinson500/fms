// ── Table cell colours ───────────────────────────────────────────────────────
// Documents are saved as Markdown, whose tables have no colours. So a coloured cell starts with a tag,
// `| {bg:green} Low |`: the editor hides the tag and shades the cell. Pale tints, so the text stays readable.
// Copied from blue. The server reads past the tag (apps/docs/anchors.py CELL_COLOURS): keep the keys in step.

export const CELL_COLOURS = [
  { key: 'green', label: 'Green', fill: '#E3F1E6' },
  { key: 'amber', label: 'Amber', fill: '#FCEFD3' },
  { key: 'red',   label: 'Red',   fill: '#F8DEDC' },
  { key: 'blue',  label: 'Blue',  fill: '#E2EBF6' },
  { key: 'grey',  label: 'Grey',  fill: '#ECEDEF' },
]
const FILL = Object.fromEntries(CELL_COLOURS.map(c => [c.key, c.fill]))

// The tag at the start of a cell's text: {bg:green}, then a space if text follows.
const TAG = /^\{bg:([a-z]+)\} ?/

const background = {
  default: null,
  parseHTML: el => (FILL[el.getAttribute('data-bg')] ? el.getAttribute('data-bg') : null),
  renderHTML: attrs => (FILL[attrs.background]
    ? { 'data-bg': attrs.background, style: `background-color: ${FILL[attrs.background]}` }
    : {}),
}

// The first text in an element (the tag is at the start of a cell's text, perhaps inside **bold**).
function firstText(el) {
  const walker = el.ownerDocument.createTreeWalker(el, 4 /* NodeFilter.SHOW_TEXT */)
  for (let node = walker.nextNode(); node; node = walker.nextNode()) if (node.nodeValue) return node
  return null
}

// After Markdown is read into HTML: each cell's tag becomes its colour.
export function readCellTags(root) {
  root.querySelectorAll('td, th').forEach(cell => {
    const text = firstText(cell)
    const m = text && TAG.exec(text.nodeValue)
    if (!m || !FILL[m[1]]) return
    text.nodeValue = text.nodeValue.slice(m[0].length)
    cell.setAttribute('data-bg', m[1])
  })
}

const isHeaderRowOnly = (rows) => {
  const span = cell => cell.attrs.colspan > 1 || cell.attrs.rowspan > 1
  return rows.every((row, i) => {
    const cells = []
    row.forEach(c => cells.push(c))
    return cells.every(c => c.type.name === (i ? 'tableCell' : 'tableHeader') && !span(c) && c.childCount <= 1)
  })
}

// Table, TableCell and TableHeader (@tiptap/extension-table), with a colour on each cell. The table is
// written as tiptap-markdown writes it, with each coloured cell's tag before its text.
export function withCellColours({ Table, TableCell, TableHeader }) {
  const coloured = ext => ext.extend({
    addAttributes() { return { ...this.parent?.(), background } },
  })
  const table = Table.extend({
    addStorage() {
      return {
        ...this.parent?.(),
        markdown: {
          serialize(state, node) {
            const rows = []
            node.forEach(row => rows.push(row))
            if (!isHeaderRowOnly(rows)) {               // as tiptap-markdown: Markdown can't hold it
              state.write('[table]')
              state.closeBlock(node)
              return
            }
            state.inTable = true
            rows.forEach((row, i) => {
              state.write('| ')
              row.forEach((cell, _, j) => {
                if (j) state.write(' | ')
                const tag = FILL[cell.attrs.background] ? `{bg:${cell.attrs.background}}` : ''
                const content = cell.firstChild
                const hasText = content && content.textContent.trim()
                if (tag) state.write(hasText ? `${tag} ` : tag)
                if (hasText) state.renderInline(content)
              })
              state.write(' |')
              state.ensureNewLine()
              if (!i) {
                state.write(`| ${Array.from({ length: row.childCount }, () => '---').join(' | ')} |`)
                state.ensureNewLine()
              }
            })
            state.closeBlock(node)
            state.inTable = false
          },
          parse: { updateDOM: readCellTags },
        },
      }
    },
  })
  return { Table: table, TableCell: coloured(TableCell), TableHeader: coloured(TableHeader) }
}
