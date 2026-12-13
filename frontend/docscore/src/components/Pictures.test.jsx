// Pictures in a document's text (apps.docs.pictures, components/pictureNode), from blue's: kept through the
// editor as their Markdown, only the document's own, inserted on their own line, and a failure said.
import { describe, it, expect, vi, afterEach } from 'vitest'
import { Editor } from '@tiptap/core'
import StarterKit from '@tiptap/starter-kit'
import { Markdown } from 'tiptap-markdown'
import { createPictureExtension } from './pictureNode'
import { docText } from '../lib/commentAnchors'

const KEY = '0f8fad5b-d9cb-469f-a165-70867728950e'
const SRC = `/api/docs/pictures/${KEY}/`
const PICTURE = `![The grid hall](${SRC})`

const editors = []
function editor(content, upload = null) {
  const pictureRef = { current: { upload, onStatus: vi.fn() } }
  const e = new Editor({
    extensions: [StarterKit, Markdown.configure({ html: false, tightLists: true }), createPictureExtension(pictureRef)],
    content,
  })
  editors.push(e)
  return { e, pictureRef }
}
const md = e => e.storage.markdown.getMarkdown()
const settle = () => new Promise(r => setTimeout(r, 0))

describe('pictures in the editor', () => {
  const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(
    () => Promise.resolve({ ok: true, blob: () => Promise.resolve(new Blob(['x'])) }))
  URL.createObjectURL ??= () => 'blob:picture'
  afterEach(() => { editors.splice(0).forEach(e => e.destroy()) })

  it('keeps a picture as its Markdown, where it was', () => {
    const { e } = editor(`## Site and robot\n\n${PICTURE}\n\nThe hall is 28 x 24 m.`)
    expect(md(e)).toBe(`## Site and robot\n\n${PICTURE}\n\nThe hall is 28 x 24 m.`)
  })

  it('fetches the picture with the sign-in, to show it', async () => {
    editor(PICTURE)
    await settle()
    expect(fetchSpy.mock.calls.some(([url]) => url === SRC)).toBe(true)
  })

  it("keeps only the document's own pictures", () => {
    const { e } = editor('Before ![a logo](https://example.com/logo.png) after')
    expect(md(e)).toBe('Before after')
  })

  it('puts an added picture on its own line after the paragraph the cursor is in', async () => {
    const upload = vi.fn(() => Promise.resolve({ url: SRC }))
    const { e, pictureRef } = editor('First paragraph.\n\nSecond.', upload)
    e.commands.setTextSelection(3)
    e.commands.insertPictureFiles([new File(['x'], 'chart.png', { type: 'image/png' })])
    await settle(); await settle()
    expect(upload).toHaveBeenCalledOnce()
    expect(md(e)).toBe(`First paragraph.\n\n![](${SRC})\n\nSecond.`)
    expect(pictureRef.current.onStatus).toHaveBeenLastCalledWith({ busy: null, error: null })
  })

  it("says why a picture wasn't added", async () => {
    const upload = vi.fn(() => Promise.reject(new Error('The picture is too large.')))
    const { e, pictureRef } = editor('Text.', upload)
    e.commands.insertPictureFiles([new File(['x'], 'big.png', { type: 'image/png' })])
    await settle(); await settle()
    expect(md(e)).toBe('Text.')
    expect(pictureRef.current.onStatus).toHaveBeenLastCalledWith({ busy: null, error: 'The picture is too large.' })
  })

  it('leaves comments on the words either side of a picture where they were', () => {
    const { e } = editor(`Before the hall.\n\n${PICTURE}\n\nAfter the hall.`)
    const { text } = docText(e.state.doc)
    expect(text).toContain('Before the hall.')
    expect(text).toContain('After the hall.')
  })
})
