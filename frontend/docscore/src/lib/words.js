// Words, as the editor and the server compare them, from blue's librarycore lib/trackedMarkup (D-3 brings
// the rest of it, the tracked-changes markup):
//
// - docTokens: the words and spaces of a ProseMirror document, with where each sits, and a newline token
//   between blocks: in a table, marked as going to the next cell (kind 'cell') or the next row ('row').
// - opcodes: Python's difflib opcodes for two lists of words, so the browser and the server split a change alike.

const WORDS = /\s+|\S+/g
const OBJECT = '\uFFFC'          // a non-text inline node (a line break, an image)


// The table cell a text block is in, and its row and table: {cell, row, table} (start positions), or null.
function cellOf(doc, pos) {
  const $p = doc.resolve(pos)
  for (let d = $p.depth; d > 2; d--) {
    if (/^table(Cell|Header)$/.test($p.node(d).type.name)) return { cell: $p.before(d), row: $p.before(d - 1), table: $p.before(d - 2) }
  }
  return null
}

// What a token is compared by: its text, but a break in a table by where it goes.
export const keyOf = t => (t.kind ? `\n${t.kind}` : t.text)

export function docTokens(doc) {
  const out = []
  let first = true, prevCell = null
  doc.descendants((node, pos) => {
    if (!node.isTextblock) return true
    const cell = cellOf(doc, pos)
    if (!first) {
      const brk = { text: '\n', from: pos + 1, to: pos + 1 }
      if (cell && prevCell && cell.table === prevCell.table && cell.cell !== prevCell.cell) brk.kind = cell.row === prevCell.row ? 'cell' : 'row'
      out.push(brk)
    }
    first = false
    prevCell = cell
    node.forEach((child, offset) => {
      const base = pos + 1 + offset
      if (!child.isText) {
        out.push({ text: OBJECT, from: base, to: base + child.nodeSize })
        return
      }
      for (const m of child.text.matchAll(WORDS)) {
        out.push({ text: m[0], from: base + m.index, to: base + m.index + m[0].length })
      }
    })
    return false
  })
  return out
}

// [op, i1, i2, j1, j2]: Python's difflib.SequenceMatcher(None, a, b, autojunk=False)
// .get_opcodes(), for arrays of strings, as the server (apps.library.reviews) works
// out each change: so the two split a reviewer's changes alike. It finds the
// longest run of words both share, then does the same either side of it; so a
// sentence rewritten reads as the old words out and the new ones in, not woven
// word by word through the spaces and "the"s the two happen to share (as a
// longest-common-subsequence diff does). Edits are usually a few places in a long
// document, so the shared start and end are set aside first (as fast as typing
// needs; what difflib finds there too).
export function opcodes(a, b) {
  // Where the two overlap (a run taken out of repeated words), the longer of start and end is kept whole, as difflib does.
  const most = Math.min(a.length, b.length)
  let start = 0, end = 0
  while (start < most && a[start] === b[start]) start++
  while (end < most && a[a.length - 1 - end] === b[b.length - 1 - end]) end++
  if (start >= end) end = Math.min(end, most - start)
  else start = Math.min(start, most - end)
  const i0 = start, j0 = start, i1 = a.length - end, j1 = b.length - end
  const blocks = []
  if (i0) blocks.push([0, 0, i0])
  if (i1 > i0 && j1 > j0) blocks.push(...matchingBlocks(a, b, i0, i1, j0, j1))
  if (a.length - i1) blocks.push([i1, j1, a.length - i1])
  // Runs side by side made one (difflib's get_matching_blocks does the same), then the opcodes between them.
  const merged = []
  for (const [i, j, k] of blocks) {
    const last = merged[merged.length - 1]
    if (last && last[0] + last[2] === i && last[1] + last[2] === j) last[2] += k
    else merged.push([i, j, k])
  }
  merged.push([a.length, b.length, 0])
  const ops = []
  let i = 0, j = 0
  for (const [ai, bj, size] of merged) {
    if (i < ai && j < bj) ops.push(['replace', i, ai, j, bj])
    else if (i < ai) ops.push(['delete', i, ai, j, bj])
    else if (j < bj) ops.push(['insert', i, ai, j, bj])
    i = ai + size; j = bj + size
    if (size) ops.push(['equal', ai, i, bj, j])
  }
  return ops
}

// difflib's get_matching_blocks over a[alo:ahi] and b[blo:bhi]: [[i, j, size]] in order.
function matchingBlocks(a, b, alo, ahi, blo, bhi) {
  // Each word as a number; where each is in b, in order.
  const ids = new Map(), id = w => { let n = ids.get(w); if (n === undefined) ids.set(w, n = ids.size); return n }
  const A = new Int32Array(ahi - alo), B = new Int32Array(bhi - blo)
  for (let k = blo; k < bhi; k++) B[k - blo] = id(b[k])
  for (let k = alo; k < ahi; k++) A[k - alo] = ids.has(a[k]) ? ids.get(a[k]) : -1
  const where = Array.from({ length: ids.size }, () => [])
  B.forEach((n, k) => where[n].push(k))
  const n = A.length, m = B.length
  let prev = new Int32Array(m + 1), cur = new Int32Array(m + 1)
  const firstAtOrAfter = (list, j) => { let lo = 0, hi = list.length; while (lo < hi) { const mid = (lo + hi) >> 1; if (list[mid] < j) lo = mid + 1; else hi = mid } return lo }
  // The longest run both share in A[al:ah] and B[bl:bh]: the first such in A, and then in B (difflib's find_longest_match).
  const longest = (al, ah, bl, bh) => {
    let bi = al, bj = bl, size = 0
    const touched = [], touchedPrev = []
    for (let i = al; i < ah; i++) {
      const list = A[i] < 0 ? null : where[A[i]]
      if (list) {
        for (let p = firstAtOrAfter(list, bl); p < list.length && list[p] < bh; p++) {
          const j = list[p], k = prev[j] + 1      // prev[j]: the run ending at A[i-1], B[j-1]
          cur[j + 1] = k
          touched.push(j + 1)
          if (k > size) { bi = i - k + 1; bj = j - k + 1; size = k }
        }
      }
      for (const t of touchedPrev) prev[t] = 0
      touchedPrev.length = 0;
      [prev, cur] = [cur, prev]
      touchedPrev.push(...touched)
      touched.length = 0
    }
    for (const t of touchedPrev) prev[t] = 0
    return [bi, bj, size]
  }
  const out = [], queue = [[0, n, 0, m]]
  while (queue.length) {
    const [al, ah, bl, bh] = queue.pop()
    const [i, j, k] = longest(al, ah, bl, bh)
    if (!k) continue
    out.push([alo + i, blo + j, k])
    if (al < i && bl < j) queue.push([al, i, bl, j])
    if (i + k < ah && j + k < bh) queue.push([i + k, ah, j + k, bh])
  }
  return out.sort((x, y) => x[0] - y[0] || x[1] - y[1])
}
