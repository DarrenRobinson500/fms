import { describe, it, expect } from 'vitest'
import { getSchema } from '@tiptap/core'
import StarterKit from '@tiptap/starter-kit'
import { anchorFor, docText, findAnchor, findInText, goneAnchorAt, goneRange } from './commentAnchors'

const schema = getSchema([StarterKit])
const para = text => ({ type: 'paragraph', content: text ? [{ type: 'text', text }] : [] })
const doc = (...content) => schema.nodeFromJSON({ type: 'doc', content })
const bullets = (...items) => ({ type: 'bulletList', content: items.map(t => ({ type: 'listItem', content: [para(t)] })) })
// Where `words` first sits in the document.
const range = (d, words) => {
  const { text, start, end } = docText(d)
  const i = text.indexOf(words)
  return [start[i], end[i + words.length - 1]]
}
const at = (d, anchor) => { const r = findAnchor(docText(d), anchor); return r && d.textBetween(r.from, r.to, '\n') }

describe('comment anchors', () => {
  const policy = doc(para('The Board meets four times a year.'),
                     bullets('Minutes are kept.', 'The Board reviews risk.', 'The Board approves the budget.'))

  it('keeps just the words highlighted, inside one bullet', () => {
    const anchor = anchorFor(policy, ...range(policy, 'reviews risk'))
    expect(anchor.quote).toBe('reviews risk')
    expect(anchor.prefix.endsWith('The Board ')).toBe(true)
    expect(at(policy, anchor)).toBe('reviews risk')
  })

  it('leaves out the spaces either side of a selection', () => {
    const [from, to] = range(policy, ' four times ')
    expect(anchorFor(policy, from, to).quote).toBe('four times')
  })

  it('spans bullets', () => {
    const anchor = anchorFor(policy, ...range(policy, 'kept.\nThe Board'))
    expect(anchor.quote).toBe('kept.\nThe Board')
    expect(at(policy, anchor)).toBe('kept.\nThe Board')
  })

  it('finds the words again after text is added above them', () => {
    const anchor = anchorFor(policy, ...range(policy, 'reviews risk'))
    const edited = doc(para('Purpose.'), para('The Board meets six times a year.'),
                       bullets('Minutes are kept.', 'The Board reviews risk.', 'The Board approves the budget.'))
    expect(at(edited, anchor)).toBe('reviews risk')
  })

  it('tells repeated words apart by the words around them', () => {
    // 'The Board' in the last bullet, not the first two times it appears.
    const [from] = range(policy, 'The Board approves')
    const anchor = anchorFor(policy, from, from + 'The Board'.length)
    expect(anchor.quote).toBe('The Board')
    const { text } = docText(policy)
    expect(findInText(text, anchor)[0]).toBe(text.indexOf('The Board approves'))
  })

  it("is null when the words aren't there any more", () => {
    const anchor = anchorFor(policy, ...range(policy, 'reviews risk'))
    expect(at(doc(para('The Board meets four times a year.')), anchor)).toBe(null)
  })
})


// A comment on words since deleted: found where the Mark-up or Original view draws them in (.markup-gone).
describe('goneRange', () => {
  const page = html => { const el = document.createElement('div'); el.innerHTML = html; return el }

  it('finds the words among the deleted ones', () => {
    const root = page('<p>The Board meets <del class="markup-gone markup-del">every quarter</del> monthly.</p>')
    const r = goneRange(root, { quote: 'every quarter', prefix: 'The Board meets ', suffix: ' monthly.' })
    expect(r.toString()).toBe('every quarter')
  })

  it('picks the deleted place whose surrounding words match', () => {
    const root = page('<p>Risk is <del class="markup-gone">reviewed</del> yearly.</p>'
      + '<p>Capital is <del class="markup-gone">reviewed</del> monthly.</p>')
    const r = goneRange(root, { quote: 'reviewed', prefix: 'Capital is ', suffix: ' monthly.' })
    expect(r.startContainer.parentElement.parentElement.textContent).toBe('Capital is reviewed monthly.')
  })

  it("doesn't take words still in the document, or hidden ones", () => {
    const root = page('<p>reviewed</p><p><span style="display: none">x</span><span class="markup-gone"></span></p>')
    expect(goneRange(root, { quote: 'reviewed' })).toBeNull()
    expect(goneRange(page('<p><span class="markup-gone" style="display: none">gone</span></p>'), { quote: 'gone' })).toBeNull()
  })

  it('finds words across deleted paragraphs (Original view)', () => {
    const root = page('<p>Before.</p><div class="markup-gone"><p>First line.</p><p>Second line.</p></div>')
    expect(goneRange(root, { quote: 'First line.\nSecond' }).toString()).toBe('First line.Second')
  })
})

// Where a comment's deleted words were: the position of the review's deleted run they're in.
describe('goneAnchorAt', () => {
  it('is where the deleted words were, picked by the words either side', () => {
    const d = doc(para('Risk is yearly.'), para('Capital is monthly.'))
    const info = docText(d)
    const at = words => info.start[info.text.indexOf(words)]
    const gone = [{ at: at('yearly'), text: 'reviewed ' }, { at: at('monthly'), text: 'reviewed ' }]
    expect(goneAnchorAt(info, gone, { quote: 'reviewed', prefix: 'Capital is ', suffix: ' monthly' })).toBe(at('monthly'))
    expect(goneAnchorAt(info, gone, { quote: 'is reviewed', prefix: 'Risk ', suffix: '' })).toBe(at('yearly'))
  })

  it("is null if the words aren't among the deleted ones", () => {
    const info = docText(doc(para('Risk is yearly.')))
    expect(goneAnchorAt(info, [{ at: 1, text: 'other ' }], { quote: 'reviewed' })).toBeNull()
    expect(goneAnchorAt(info, [], { quote: 'reviewed' })).toBeNull()
  })
})
