import { allTablets, tablets } from '../versions'

// A floor's latest versions as tablets: the last superseded one, the published one (live: the green dot) and the
// draft. A click shows that version. onNewDraft: makes a draft, offered when there is none. showAll: every version
// instead; onShowAll(bool): offers the button that switches between them, at the left.
export default function VersionTablets({ versions, selected, onSelect, onNewDraft, showAll = false, onShowAll }) {
  const shown = showAll ? allTablets(versions) : tablets(versions)
  const cls = 'inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full border text-xs'
  return (
    <div role="group" aria-label="Map versions" className="flex flex-wrap items-center gap-1.5">
      {onShowAll && (
        <button aria-pressed={showAll} onClick={() => onShowAll(!showAll)}
          className={`${cls} ${showAll ? 'border-accent bg-accent/10 text-primary' : 'border-border text-subtle hover:text-primary'}`}>
          Show all versions
        </button>
      )}
      {shown.map(({ version, number, status }) => {
        const on = version.id === selected
        const look = !on ? 'border-border text-muted hover:text-primary hover:bg-background'
          : status === 'Draft' ? 'border-warning bg-warning text-white' : 'border-primary bg-primary text-white'
        return (
          <button key={version.id} aria-pressed={on} onClick={() => onSelect(version)} className={`${cls} ${look}`}
            title={status === 'Published' ? 'The live map: robots use this one' : undefined}>
            {status === 'Published' && <span aria-hidden="true" className="w-2 h-2 rounded-full bg-green-500" />}
            v{number} · {status}
          </button>
        )
      })}
      {onNewDraft && !shown.some(t => t.status === 'Draft') && (
        <button onClick={onNewDraft} className={`${cls} border-dashed border-border text-subtle hover:text-primary`}>+ Draft</button>
      )}
    </div>
  )
}
