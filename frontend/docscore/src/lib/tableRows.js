// Moving a table row up or down in the editor: the row the cursor is in swaps with the one above
// (dir -1) or below (+1), and the cursor goes with it. The header row stays first: it doesn't move,
// and no row moves above it. In a review this is an ordinary edit (the rows' text, taken out and put
// back in their new places), as typing is.
import { TextSelection } from '@tiptap/pm/state'

const isHeader = row => row?.firstChild?.type.name === 'tableHeader'

// Where the move would go: {table position, the row's index, the other's} or null if it can't.
function rowMove(state, dir) {
  const $from = state.selection.$from
  let depth = $from.depth
  while (depth > 0 && $from.node(depth).type.name !== 'tableRow') depth--
  if (!depth) return null
  const table = $from.node(depth - 1)
  const index = $from.index(depth - 1), other = index + dir
  if (other < 0 || other >= table.childCount) return null
  if (isHeader(table.child(index)) || isHeader(table.child(other))) return null
  return { $from, depth, table, tableStart: $from.start(depth - 1), index, other }
}

export function canMoveRow(editor, dir) {
  return !!(editor && rowMove(editor.state, dir))
}

export function moveRow(editor, dir) {
  const move = editor && rowMove(editor.state, dir)
  if (!move) return false
  const { $from, depth, table, tableStart, index, other } = move
  const lo = Math.min(index, other)
  let from = tableStart
  for (let i = 0; i < lo; i++) from += table.child(i).nodeSize
  const upper = table.child(lo), lower = table.child(lo + 1)
  const tr = editor.state.tr.replaceWith(from, from + upper.nodeSize + lower.nodeSize, [lower, upper])
  // The cursor stays where it was in the row that moved.
  const inRow = $from.pos - $from.before(depth)
  const rowAt = dir < 0 ? from : from + lower.nodeSize
  tr.setSelection(TextSelection.near(tr.doc.resolve(rowAt + inRow)))
  editor.view.dispatch(tr.scrollIntoView())
  editor.view.focus()
  return true
}
