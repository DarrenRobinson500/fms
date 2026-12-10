// Table cell colours (lib/cellColours): a {bg:green} tag at the start of a cell in the saved Markdown is
// the cell's colour in the editor, and is written back as it was.
import { describe, it, expect, afterEach } from 'vitest'
import { Editor } from '@tiptap/core'
import StarterKit from '@tiptap/starter-kit'
import * as Tables from '@tiptap/extension-table'
import { Markdown } from 'tiptap-markdown'
import { withCellColours } from './cellColours'

const { Table, TableCell, TableHeader } = withCellColours(Tables)
const editors = []
function editor(content) {
  const e = new Editor({
    extensions: [StarterKit, Table, Tables.TableRow, TableCell, TableHeader,
                 Markdown.configure({ html: false, tightLists: true })],
    content,
  })
  editors.push(e)
  return e
}
const md = e => e.storage.markdown.getMarkdown().trimEnd()
const cells = e => {
  const out = []
  e.state.doc.descendants(n => { if (/^table(Cell|Header)$/.test(n.type.name)) out.push([n.textContent, n.attrs.background]) })
  return out
}

afterEach(() => { editors.splice(0).forEach(e => e.destroy()) })

describe('table cell colours', () => {
  const BODY = '| {bg:blue} Risk | Rating |\n| --- | --- |\n| Fraud | {bg:red} **High** |\n| Lapse | {bg:green} |'

  it('reads the tag as the colour, without showing it', () => {
    expect(cells(editor(BODY))).toEqual([['Risk', 'blue'], ['Rating', null], ['Fraud', null], ['High', 'red'], ['Lapse', null], ['', 'green']])
  })

  it('writes the tags back as they were', () => {
    expect(md(editor(BODY))).toBe(BODY)
  })

  it('colours a cell, and takes the colour off', () => {
    const e = editor('| A | B |\n| --- | --- |\n| x | y |')
    let pos
    e.state.doc.descendants((n, p) => { if (pos == null && n.isTextblock && n.textContent === 'y') pos = p + 1 })
    e.chain().setTextSelection(pos).setCellAttribute('background', 'amber').run()
    expect(md(e)).toBe('| A | B |\n| --- | --- |\n| x | {bg:amber} y |')
    e.chain().setTextSelection(pos).setCellAttribute('background', null).run()
    expect(md(e)).toBe('| A | B |\n| --- | --- |\n| x | y |')
  })

  it('leaves an unknown colour as text', () => {
    expect(cells(editor('| {bg:pink} A |\n| --- |\n| x |'))[0]).toEqual(['{bg:pink} A', null])
  })

  it('shades the cell on screen', () => {
    const e = editor('| A |\n| --- |\n| {bg:grey} x |')
    expect(e.view.dom.querySelector('td').getAttribute('style')).toContain('background-color')
  })
})
