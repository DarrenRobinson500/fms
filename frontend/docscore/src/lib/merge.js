// Three-way merge of a document's text, word by word: `mine` and `theirs` both
// started from `base`. Changes in different places are both kept; where both
// changed the same words, mine are kept (the person saving now). Used when
// someone else saved the document while you were editing it.
import { opcodes } from './words'

const WORDS = /\s+|\S+/g
const tokens = text => (text || '').match(WORDS) || []

// The changes from `a` to `b`: [{i1, i2, repl}], replacing a[i1:i2] with repl.
function changes(a, b) {
  return opcodes(a, b).filter(([op]) => op !== 'equal').map(([, i1, i2, j1, j2]) => ({ i1, i2, repl: b.slice(j1, j2) }))
}

// Two changes touch the same words: overlapping ranges, or inserted at the same place.
const clash = (p, q) => Math.max(p.i1, q.i1) < Math.min(p.i2, q.i2) || p.i1 === q.i1
  || (p.i1 === p.i2 && p.i1 > q.i1 && p.i1 < q.i2) || (q.i1 === q.i2 && q.i1 > p.i1 && q.i1 < p.i2)

export function merge3(base, mine, theirs) {
  if (mine === theirs || theirs === base) return { text: mine, clashes: 0 }
  if (mine === base) return { text: theirs, clashes: 0 }
  const B = tokens(base)
  const all = [
    ...changes(B, tokens(mine)).map(c => ({ ...c, mine: true })),
    ...changes(B, tokens(theirs)).map(c => ({ ...c, mine: false })),
  ].sort((p, q) => p.i1 - q.i1 || p.i2 - q.i2)

  // Group changes that touch the same words; a group with both people's is a clash, where mine are kept.
  const groups = []
  for (const c of all) {
    const g = groups[groups.length - 1]
    if (g && g.items.some(x => clash(x, c))) { g.items.push(c); g.i2 = Math.max(g.i2, c.i2) }
    else groups.push({ i1: c.i1, i2: c.i2, items: [c] })
  }
  let out = [], pos = 0, clashes = 0
  for (const g of groups) {
    const mixed = g.items.some(x => x.mine) && g.items.some(x => !x.mine)
    const keep = mixed ? g.items.filter(x => x.mine) : g.items
    if (mixed) clashes++
    out = out.concat(B.slice(pos, g.i1))
    let at = g.i1
    for (const c of keep) {                       // in order, each replacing its words
      out = out.concat(B.slice(at, Math.max(at, c.i1)), c.repl)
      at = Math.max(at, c.i2)
    }
    out = out.concat(B.slice(at, g.i2))
    pos = g.i2
  }
  out = out.concat(B.slice(pos))
  return { text: out.join(''), clashes }
}
