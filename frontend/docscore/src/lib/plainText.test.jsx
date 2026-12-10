// The server moves a comment onto reworded words by comparing the text as the editor reads it
// (apps.docs.anchors plain_text). Each sample here is read by the server (its test checks the text
// in the fixture is what plain_text gives) and by the editor (here): the two must agree, or the server
// can't find a comment's words to move them.
import { describe, it, expect, afterEach } from 'vitest'
import { render, cleanup, waitFor } from '@testing-library/react'
import RichTextEditor from '../components/RichTextEditor'
import { docText } from './commentAnchors'
import samples from './fixtures/plain-text.json'

document.elementFromPoint ??= () => null
Range.prototype.getBoundingClientRect ??= () => ({ left: 0, right: 0, top: 0, bottom: 0, width: 0, height: 0 })
Range.prototype.getClientRects ??= () => []

afterEach(cleanup)

describe('the server reads a document as the editor does', () => {
  it.each(samples.map((s, i) => [i, s]))('sample %i', async (_, { markdown, text }) => {
    const { container } = render(<RichTextEditor body={markdown} readOnly />)
    const dom = container.querySelector('.ProseMirror')
    await waitFor(() => expect(dom?.editor?.state.doc.textContent).toBeTruthy())
    // The editor keeps an empty paragraph after a list or table at the end, to type in: no words.
    expect(docText(dom.editor.state.doc).text.replace(/\n+$/, '')).toBe(text)
  })
})
