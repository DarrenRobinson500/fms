// Comments on highlighted text. A comment keeps the words highlighted (quote)
// and the words either side of them (prefix, suffix), not a position, so the
// editor finds them again however the text around them changes:
//
// - docText: a ProseMirror document's text (a '\n' between blocks), with where
//   in the document each character sits.
// - anchorFor: a selection as {quote, prefix, suffix}.
// - findAnchor: where a quote is now: of each place it appears, the one whose
//   surrounding words best match; null if the words are no longer there.

import { docTokens } from './words'

const CONTEXT = 40     // characters kept either side of the quote

export function docText(doc) {
  let text = ''
  const start = [], end = []      // each character's span in the document
  for (const t of docTokens(doc)) {
    const isText = t.to - t.from === t.text.length
    for (let k = 0; k < t.text.length; k++) {
      start.push(isText ? t.from + k : t.from)
      end.push(isText ? t.from + k + 1 : t.to)
    }
    text += t.text
  }
  return { text, start, end }
}

export function anchorFor(doc, from, to) {
  const { text, start, end } = docText(doc)
  let s = start.findIndex(p => p >= from)
  if (s < 0) return null
  let e = s
  while (e < text.length && end[e] <= to) e++
  while (s < e && /\s/.test(text[s])) s++          // not the spaces either side
  while (e > s && /\s/.test(text[e - 1])) e--
  if (e <= s) return null
  return { quote: text.slice(s, e), prefix: text.slice(Math.max(0, s - CONTEXT), s), suffix: text.slice(e, e + CONTEXT) }
}

const commonEnd = (a, b) => { let n = 0; while (n < a.length && n < b.length && a[a.length - 1 - n] === b[b.length - 1 - n]) n++; return n }
const commonStart = (a, b) => { let n = 0; while (n < a.length && n < b.length && a[n] === b[n]) n++; return n }

// The quote's place in `text` as [start, end) character indexes, or null.
export function findInText(text, { quote, prefix = '', suffix = '' }) {
  if (!quote) return null
  let best = null, bestScore = -1
  for (let i = text.indexOf(quote); i >= 0; i = text.indexOf(quote, i + 1)) {
    const score = commonEnd(prefix, text.slice(Math.max(0, i - prefix.length), i))
      + commonStart(suffix, text.slice(i + quote.length, i + quote.length + suffix.length))
    if (score > bestScore) { best = i; bestScore = score }
  }
  return best === null ? null : [best, best + quote.length]
}

// The quote's place in the document as {from, to}, or null.
export function findAnchor(textInfo, anchor) {
  const at = findInText(textInfo.text, anchor)
  if (!at) return null
  return { from: textInfo.start[at[0]], to: textInfo.end[at[1] - 1] }
}

// ── A comment on words since deleted ─────────────────────────────────────────
// Deleted words aren't in the document: the Mark-up and Original views draw them in (struck through, or
// put back), as elements marked .markup-gone. goneRange finds a comment's words there, in the page as
// drawn, as a DOM Range (null if they're not shown): of each place they appear, the one whose
// surrounding words best match, and only a place that takes in deleted words.

const BLOCK = 'p, li, td, th, h1, h2, h3, h4, h5, h6, pre, blockquote, tr'

export function goneRange(root, anchor) {
  if (!root || !anchor?.quote) return null
  const at = []                       // each character: [text node, offset] (null: between blocks)
  let text = '', lastBlock = null
  const walker = root.ownerDocument.createTreeWalker(root, 4 /* NodeFilter.SHOW_TEXT */)
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const el = node.parentElement
    if (!node.nodeValue || el.closest('[style*="display: none"]')) continue      // hidden: not shown
    const block = el.closest(BLOCK)
    if (lastBlock && block !== lastBlock) { text += '\n'; at.push(null) }
    lastBlock = block
    for (let k = 0; k < node.nodeValue.length; k++) at.push([node, k])
    text += node.nodeValue
  }
  const isGone = i => at[i] && at[i][0].parentElement.closest('.markup-gone')
  let best = null, bestScore = -1
  for (let i = text.indexOf(anchor.quote); i >= 0; i = text.indexOf(anchor.quote, i + 1)) {
    const end = i + anchor.quote.length
    let gone = false
    for (let k = i; k < end && !gone; k++) gone = !!isGone(k)
    if (!gone) continue
    const score = commonEnd(anchor.prefix || '', text.slice(Math.max(0, i - (anchor.prefix || '').length), i))
      + commonStart(anchor.suffix || '', text.slice(end, end + (anchor.suffix || '').length))
    if (score > bestScore) { best = i; bestScore = score }
  }
  if (best === null) return null
  let s = best, e = best + anchor.quote.length - 1
  while (!at[s]) s++
  while (!at[e]) e--
  const range = root.ownerDocument.createRange()
  range.setStart(at[s][0], at[s][1])
  range.setEnd(at[e][0], at[e][1] + 1)
  return range
}

// Where a comment's words were, if deleted: the document position of the deleted words (`gone`, the
// review's deleted runs from trackedMarkup.markupRanges, each {at, text}) the words best match, taking
// in the words still there either side; null if they're not among them. For the comments' order.
export function goneAnchorAt(textInfo, gone, anchor) {
  if (!anchor?.quote || !gone?.length) return null
  const runs = [...gone].sort((a, b) => a.at - b.at)
  let text = '', pos = [], isGone = [], r = 0
  const addRun = run => {
    for (const ch of run.text || '') { text += ch; pos.push(run.at); isGone.push(true) }
  }
  for (let k = 0; k < textInfo.text.length; k++) {
    while (r < runs.length && runs[r].at <= textInfo.start[k]) addRun(runs[r++])
    text += textInfo.text[k]; pos.push(textInfo.start[k]); isGone.push(false)
  }
  while (r < runs.length) addRun(runs[r++])
  let best = null, bestScore = -1
  const prefix = anchor.prefix || '', suffix = anchor.suffix || ''
  for (let i = text.indexOf(anchor.quote); i >= 0; i = text.indexOf(anchor.quote, i + 1)) {
    const end = i + anchor.quote.length
    if (!isGone.slice(i, end).some(Boolean)) continue            // still there: not this comment's case
    const score = commonEnd(prefix, text.slice(Math.max(0, i - prefix.length), i))
      + commonStart(suffix, text.slice(end, end + suffix.length))
    if (score > bestScore) { best = i; bestScore = score }
  }
  if (best === null) return null
  const first = isGone.indexOf(true, best)
  return pos[first]
}
