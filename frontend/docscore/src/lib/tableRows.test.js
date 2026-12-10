// Moving a table row up or down (Move row up / Move row down on the table toolbar): the row swaps
// with the one next to it, the cursor goes with it, and the header row stays first.
import { describe, it, expect, afterEach } from 'vitest'
import { Editor } from '@tiptap/core'
import StarterKit from '@tiptap/starter-kit'
import { Table, TableRow, TableCell, TableHeader } from '@tiptap/extension-table'
import { TextSelection } from '@tiptap/pm/state'
import { canMoveRow, moveRow } from './tableRows'

const cell = (type, text) => ({ type, content: [{ type: 'paragraph', content: [{ type: 'text', text }] }] })
const row = (type, ...texts) => ({ type: 'tableRow', content: texts.map(t => cell(type, t)) })
let editor
afterEach(() => editor?.destroy())

function make() {
  editor = new Editor({
    extensions: [StarterKit, Table, TableRow, TableCell, TableHeader],
    content: { type: 'doc', content: [{ type: 'table', content: [
      row('tableHeader', 'Role', 'When'),
      row('tableCell', 'Board', 'Annually'),
      row('tableCell', 'CRO', 'Quarterly'),
      row('tableCell', 'MD', 'Monthly'),
    ] }] },
  })
  return editor
}
const rows = () => {
  const out = []
  editor.state.doc.descendants(n => { if (n.type.name === 'tableRow') { out.push(n.textContent); return false } })
  return out
}
function cursorIn(text) {
  let at = null
  editor.state.doc.descendants((n, pos) => { if (at === null && n.isText && n.text === text) at = pos + 1 })
  editor.view.dispatch(editor.state.tr.setSelection(TextSelection.create(editor.state.doc, at)))
}
const cursorRow = () => editor.state.selection.$from.node(editor.state.selection.$from.depth - 2).textContent

describe('moving a table row', () => {
  it('swaps it with the row above or below, and the cursor goes with it', () => {
    make()
    cursorIn('CRO')
    expect(moveRow(editor, -1)).toBe(true)
    expect(rows()).toEqual(['RoleWhen', 'CROQuarterly', 'BoardAnnually', 'MDMonthly'])
    expect(cursorRow()).toBe('CROQuarterly')
    expect(moveRow(editor, 1)).toBe(true)
    expect(moveRow(editor, 1)).toBe(true)
    expect(rows()).toEqual(['RoleWhen', 'BoardAnnually', 'MDMonthly', 'CROQuarterly'])
    expect(cursorRow()).toBe('CROQuarterly')
  })

  it("doesn't go past either end, or above the header row", () => {
    make()
    cursorIn('MD')
    expect(canMoveRow(editor, 1)).toBe(false)
    expect(moveRow(editor, 1)).toBe(false)
    cursorIn('Board')
    expect(canMoveRow(editor, -1)).toBe(false)                     // the header stays first
    cursorIn('Role')
    expect([canMoveRow(editor, -1), canMoveRow(editor, 1)]).toEqual([false, false])   // nor does it move
    expect(rows()).toEqual(['RoleWhen', 'BoardAnnually', 'CROQuarterly', 'MDMonthly'])
  })

  it("isn't offered outside a table", () => {
    editor = new Editor({ extensions: [StarterKit], content: '<p>Text</p>' })
    expect([canMoveRow(editor, -1), canMoveRow(editor, 1)]).toEqual([false, false])
  })
})
