import { useEffect, useState } from 'react'
import { getVersion } from '../api'
import { opcodes } from '../lib/words'

// Two versions' text, line by line: lines taken out struck through in red, lines put in green. Blue compares
// line n with line n, so one line added shows every line after it as changed; this pairs the lines as
// Python's difflib does (lib/words opcodes), so only the lines that changed show.
export function diffLines(oldText, newText) {
  const a = (oldText || '').split('\n'), b = (newText || '').split('\n')
  const out = []
  for (const [op, i1, i2, j1, j2] of opcodes(a, b)) {
    if (op === 'equal') { for (const text of a.slice(i1, i2)) out.push({ type: 'same', text }); continue }
    for (const text of a.slice(i1, i2)) out.push({ type: 'removed', text })
    for (const text of b.slice(j1, j2)) out.push({ type: 'added', text })
  }
  return out
}

export default function VersionDiffModal({ versions, older, newer, onClose }) {
  const [from, setFrom] = useState(older)
  const [to, setTo] = useState(newer)
  const [texts, setTexts] = useState({})

  useEffect(() => {
    const key = e => { if (e.key === 'Escape') onClose() }
    document.addEventListener('keydown', key)
    return () => document.removeEventListener('keydown', key)
  }, [onClose])

  useEffect(() => {
    for (const id of [from, to]) {
      if (id && texts[id] === undefined) {
        getVersion(id).then(res => res.ok && setTexts(t => ({ ...t, [id]: res.data.content })))
      }
    }
  }, [from, to, texts])

  const ready = texts[from] !== undefined && texts[to] !== undefined
  const lines = ready ? diffLines(texts[from], texts[to]) : []
  const changed = lines.some(l => l.type !== 'same')
  const label = v => `v${v.number} (${v.status})`
  const picker = (value, onChange, name) => (
    <select aria-label={name} value={value} onChange={e => onChange(Number(e.target.value))}
      className="border border-border rounded px-2 py-1 text-sm text-primary bg-surface">
      {versions.map(v => <option key={v.id} value={v.id}>{label(v)}</option>)}
    </select>
  )

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-6">
      <div className="absolute inset-0 bg-black/40" onClick={onClose} />
      <div role="dialog" aria-modal="true" aria-label="Compare versions"
        className="relative bg-white rounded-xl shadow-xl flex flex-col overflow-hidden w-full max-w-4xl h-[80vh]">
        <div className="flex items-center justify-between gap-4 px-6 py-4 border-b border-gray-100 shrink-0">
          <div className="flex items-center gap-2 text-sm text-primary">
            <h2 className="font-semibold mr-2">Compare</h2>
            {picker(from, setFrom, 'Older version')} <span className="text-muted">with</span> {picker(to, setTo, 'Newer version')}
          </div>
          <button type="button" onClick={onClose} aria-label="Close" className="text-muted hover:text-primary text-xl leading-none">&times;</button>
        </div>
        <div className="flex-1 overflow-y-auto p-6">
          {!ready ? (
            <p className="text-sm text-muted text-center py-8">Loading…</p>
          ) : !changed ? (
            <p className="text-sm text-muted italic text-center py-8">No differences.</p>
          ) : (
            <div className="font-mono text-xs border border-gray-200 rounded-lg overflow-hidden" data-testid="diff">
              {lines.map((line, i) => (
                <div key={i} className={`px-4 py-0.5 whitespace-pre-wrap ${
                  line.type === 'added' ? 'bg-green-50 text-green-900'
                    : line.type === 'removed' ? 'bg-red-50 text-red-900 line-through' : 'text-gray-700'}`}>
                  <span className="select-none mr-3 text-gray-400 w-4 inline-block">
                    {line.type === 'added' ? '+' : line.type === 'removed' ? '−' : ' '}
                  </span>
                  {line.text || ' '}
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
