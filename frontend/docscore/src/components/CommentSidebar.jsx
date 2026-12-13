import { useState, useEffect, useRef, useCallback } from 'react'
import { addComment, deleteComment, listComments, resolveComment } from '../api'
import ConfirmDialog from './ConfirmDialog'

// A version's comments (blue's librarycore CommentSidebar, without meetings and APRA): on the whole document, or
// on words highlighted in it (the words, and the words either side, which the editor finds again and highlights;
// see lib/commentAnchors). Select words and press Comment to comment on them. Choosing a comment here highlights
// its words in the editor, and clicking highlighted words chooses their comment.
//
// Comments are seen by everyone who can open the document, unless made Private: then, as with a highlight (words
// marked, no text: Highlight, beside Comment in the editor), only their author ever sees them. On a published
// version only private comments and highlights can be added: the others are the record, read only.

function fmtDate(iso) {
  if (!iso) return ''
  const d = new Date(iso)
  return d.toLocaleDateString('en-AU', { day: 'numeric', month: 'short', year: 'numeric' }) +
    ' ' + d.toLocaleTimeString('en-AU', { hour: '2-digit', minute: '2-digit' })
}

function Quote({ text, gone = false, colour = null }) {
  return (
    <p className={`text-[11px] italic border-l-2 pl-2 mb-1.5 line-clamp-3 whitespace-pre-line ${
      gone ? 'border-gray-300 text-muted line-through' : 'border-yellow-400 text-primary/80'}`}
      style={!gone && colour ? { borderLeftColor: colour } : undefined}>
      {text}
    </p>
  )
}

// A comment's words: as they were when it was made, and, if reworded since (the comment follows the edits onto
// the new words: apps/docs/anchors.py), what they read now.
function CommentQuote({ comment, gone = false }) {
  const reworded = comment.first_quote && comment.first_quote !== comment.quote
  return (
    <>
      <Quote text={reworded ? comment.first_quote : comment.quote} gone={gone} colour={comment.author?.colour} />
      {reworded && (
        <div className="text-[10px] text-muted mb-1.5">
          Wording changed since this comment. Now:
          <span className="block italic text-primary/80 line-clamp-3 whitespace-pre-line">{comment.quote}</span>
        </div>
      )}
    </>
  )
}

function Author({ item, className = '' }) {
  const colour = item.author?.colour
  return (
    <span className={`flex items-center gap-1.5 min-w-0 font-semibold ${className}`}>
      {colour && <span aria-hidden className="w-2 h-2 rounded-full shrink-0" style={{ background: colour }} />}
      <span className="truncate">{item.author?.name}</span>
    </span>
  )
}

function PrivateBadge() {
  return (
    <span title="Only you see this" className="shrink-0 text-[10px] font-medium text-stone-600 bg-stone-100 rounded px-1.5 py-0.5">
      Private
    </span>
  )
}

function DeleteButton({ onClick, title }) {
  return (
    <button type="button" onClick={e => { e.stopPropagation(); onClick() }} title={title} aria-label={title}
      className="shrink-0 text-muted hover:text-red-600 transition-colors">
      <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" strokeWidth="2" viewBox="0 0 24 24">
        <polyline points="3 6 5 6 21 6" /><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6" /><path d="M10 11v6M14 11v6M9 6V4h6v2" />
      </svg>
    </button>
  )
}

// A highlight: the words alone, the reader's own. Chosen, its words are brought into view; removed with the bin.
function HighlightCard({ item, gone, isSelected, onSelect, onRemove }) {
  return (
    <div onClick={() => onSelect?.()}
      className={`rounded-lg border p-3 text-xs cursor-pointer transition-colors ${
        isSelected ? 'border-yellow-400 bg-yellow-50 ring-1 ring-yellow-300' : 'border-gray-200 bg-white hover:border-gray-300'}`}>
      <div className="flex items-center justify-between gap-2 mb-1.5">
        <span className="flex items-center gap-1.5 font-semibold text-primary">
          <span aria-hidden className="w-2.5 h-2.5 rounded-sm bg-yellow-300" />
          Highlight
        </span>
        <div className="flex items-center gap-2">
          <PrivateBadge />
          <DeleteButton title="Remove highlight" onClick={onRemove} />
        </div>
      </div>
      <p className={`text-[11px] border-l-2 pl-2 mb-1 line-clamp-3 whitespace-pre-line ${
        gone ? 'border-gray-300 text-muted line-through' : 'border-yellow-400 text-primary/80'}`}>
        {gone ? item.quote : <mark className="bg-yellow-200 text-inherit">{item.quote}</mark>}
      </p>
      {gone && <p className="text-[10px] text-muted mb-1">These words are no longer in the document.</p>}
      <p className="text-muted text-[10px]">{fmtDate(item.created_at)}</p>
    </div>
  )
}

function CommentCard({ comment, gone, me, onReplyAdded, onResolved, onAskDelete, isSelected = false, onSelect, record = false }) {
  const [showReply, setShowReply] = useState(false)
  const [replyText, setReplyText] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const cardRef = useRef(null)
  const clickedRef = useRef(false)

  // Chosen by clicking its words in the document: the card brought into view. Not when the card itself was
  // clicked: it's in view already, and a second smooth scroll at that moment cancels the document's (Chrome),
  // so the document wouldn't move to the comment's words.
  useEffect(() => {
    if (isSelected && !clickedRef.current) cardRef.current?.scrollIntoView?.({ behavior: 'smooth', block: 'nearest' })
    clickedRef.current = false
  }, [isSelected])

  const handleReply = async () => {
    if (!replyText.trim()) return
    setBusy(true)
    const res = await addComment({ parent: comment.id, body: replyText.trim() })
    setBusy(false)
    if (!res.ok) { setError(res.error); return }
    onReplyAdded(comment.id, res.data)
    setReplyText('')
    setShowReply(false)
  }

  const handleResolve = async () => {
    setBusy(true)
    const res = await resolveComment(comment.id)
    setBusy(false)
    if (res.ok) onResolved(res.data)
    else setError(res.error)
  }

  const isResolved = comment.status === 'resolved'
  const showSelected = isSelected && !isResolved
  const colour = comment.author?.colour
  const replies = (
    comment.replies?.length > 0 && (
      <div className="mt-2 pl-3 border-l border-gray-100 space-y-2">
        {comment.replies.map(r => (
          <div key={r.id}>
            <div className="flex items-center justify-between gap-2">
              <Author item={r} className="text-primary" />
              {!record && r.author?.id === me && (
                <DeleteButton title="Delete reply" onClick={() => onAskDelete({ item: r, parentId: comment.id })} />
              )}
            </div>
            <p className="text-primary mt-0.5 leading-relaxed" style={{ whiteSpace: 'pre-wrap' }}>{r.body}</p>
            <p className="text-muted text-[10px]">{fmtDate(r.created_at)}</p>
          </div>
        ))}
      </div>
    )
  )

  // A published version's shared comments: the record, read only.
  if (record) {
    return (
      <div className="rounded-lg border border-gray-200 bg-white p-3 text-xs">
        <div className="flex items-start justify-between gap-2 mb-1.5">
          <Author item={comment} className="text-primary" />
          {isResolved && <span className="shrink-0 text-[10px] text-green-700">Resolved</span>}
        </div>
        {comment.anchor_type === 'text' && comment.quote && <CommentQuote comment={comment} />}
        <p className="text-primary leading-relaxed mb-1" style={{ whiteSpace: 'pre-wrap' }}>{comment.body}</p>
        <p className="text-muted text-[10px]">{fmtDate(comment.created_at)}</p>
        {replies}
      </div>
    )
  }

  return (
    <div
      ref={cardRef}
      onClick={() => { if (!isSelected) clickedRef.current = true; onSelect?.() }}
      data-testid={`comment-${comment.id}`}
      className={`rounded-lg border p-3 text-xs transition-colors ${
        isResolved ? 'border-gray-100 bg-gray-50 opacity-60'
          : showSelected ? 'cursor-pointer' : 'border-gray-200 bg-white cursor-pointer hover:border-gray-300'}`}
      // Chosen: tinted in its author's colour, as its words are in the document.
      style={showSelected && colour
        ? { borderColor: `${colour}80`, backgroundColor: `${colour}14`, boxShadow: `0 0 0 1px ${colour}40` }
        : undefined}
    >
      <div className="flex items-start justify-between gap-2 mb-1.5">
        <Author item={comment} className={isResolved ? 'line-through text-muted' : 'text-primary'} />
        <div className="flex items-center gap-2 shrink-0">
          {comment.private && <PrivateBadge />}
          {!isResolved && (
            <button type="button" onClick={e => { e.stopPropagation(); handleResolve() }} disabled={busy}
              title="Resolve comment" aria-label="Resolve comment"
              className="shrink-0 text-muted hover:text-green-600 transition-colors disabled:opacity-50">
              <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" strokeWidth="2" viewBox="0 0 24 24">
                <polyline points="20 6 9 17 4 12" />
              </svg>
            </button>
          )}
          {comment.author?.id === me && (
            <DeleteButton title={comment.replies?.length ? 'Delete comment (and its replies)' : 'Delete comment'}
              onClick={() => onAskDelete({ item: comment })} />
          )}
        </div>
      </div>
      {comment.anchor_type === 'text' && comment.quote && <CommentQuote comment={comment} gone={gone && !isResolved} />}
      {gone && !isResolved && <p className="text-[10px] text-muted mb-1">These words are no longer in the document.</p>}
      <p className="text-primary leading-relaxed mb-1" style={{ whiteSpace: 'pre-wrap' }}>{comment.body}</p>
      <p className="text-muted text-[10px]">{fmtDate(comment.created_at)}</p>
      {replies}
      {error && <p className="text-[10px] text-red-500 mt-1">{error}</p>}
      {!isResolved && !comment.private && (
        <div className="mt-2" onClick={e => e.stopPropagation()}>
          {showReply ? (
            <div className="space-y-1.5">
              <textarea value={replyText} onChange={e => setReplyText(e.target.value)} rows={2} autoFocus
                placeholder="Write a reply…" aria-label="Reply"
                className="w-full border border-gray-200 rounded px-2 py-1.5 text-xs resize-none focus:outline-none focus:ring-1 focus:ring-blue-300" />
              <div className="flex gap-1.5">
                <button type="button" onClick={handleReply} disabled={busy || !replyText.trim()}
                  className="text-[10px] px-2.5 py-1 bg-stone-700 text-white rounded hover:bg-stone-800 disabled:opacity-50">
                  {busy ? 'Sending…' : 'Send reply'}
                </button>
                <button type="button" onClick={() => { setShowReply(false); setReplyText('') }}
                  className="text-[10px] px-2.5 py-1 border border-gray-200 rounded text-muted hover:text-primary">
                  Cancel
                </button>
              </div>
            </div>
          ) : (
            <button type="button" onClick={() => setShowReply(true)} className="text-[10px] text-muted hover:text-primary">
              Reply
            </button>
          )}
        </div>
      )}
    </div>
  )
}

export default function CommentSidebar({
  versionId,
  me,                         // the signed-in person's id
  comments,                   // the version's comments, kept by the page (the editor draws their words too)
  setComments,
  pendingAnchor = null,       // {quote, prefix, suffix}: the words chosen to comment on (Comment, in the editor)
  onClearAnchor,
  writeRequest = 0,           // bumped when Comment is pressed: the cursor goes to the comment box
  focusedId = null,           // the comment chosen (here, or by clicking its words)
  onFocus,
  anchorPositions = {},       // {comment id: where its words are, or null if gone}, from the editor
  published = false,          // a published version: its shared comments are the record, read only
}) {
  const [showResolved, setShowResolved] = useState(false)
  const [addBody, setAddBody] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [addError, setAddError] = useState('')
  const [showRecord, setShowRecord] = useState(false)
  const [makePrivate, setMakePrivate] = useState(false)
  const addRef = useRef(null)
  const isPrivate = makePrivate || published

  // Only when asked (Comment pressed): just selecting words leaves them selected in the document.
  useEffect(() => { if (writeRequest) addRef.current?.focus() }, [writeRequest])

  const handleAdd = async () => {
    if (!addBody.trim()) return
    setSubmitting(true)
    setAddError('')
    const payload = { version: versionId, body: addBody.trim(), anchor_type: 'document', private: isPrivate }
    if (pendingAnchor) {
      Object.assign(payload, { anchor_type: 'text', quote: pendingAnchor.quote,
                               quote_prefix: pendingAnchor.prefix, quote_suffix: pendingAnchor.suffix })
    }
    const res = await addComment(payload)
    setSubmitting(false)
    if (!res.ok) { setAddError(res.error || 'The comment could not be added.'); return }
    setComments(prev => [res.data, ...prev])
    onClearAnchor?.()
    onFocus?.(res.data.id)
    setAddBody('')
  }

  const handleReplyAdded = (parentId, reply) => {
    setComments(prev => prev.map(c => (c.id === parentId ? { ...c, replies: [...(c.replies || []), reply] } : c)))
  }
  const handleResolved = updated => setComments(prev => prev.map(c => (c.id === updated.id ? updated : c)))

  // Deleting a comment (with its replies) or a reply, once confirmed: its author's to do.
  const [deleting, setDeleting] = useState(null)      // {item, parentId (a reply's comment)}
  const [deleteBusy, setDeleteBusy] = useState(false)
  const [deleteError, setDeleteError] = useState('')
  const askDelete = target => { setDeleting(target); setDeleteError('') }
  const cancelDelete = useCallback(() => setDeleting(null), [])
  const confirmDelete = async () => {
    const { item, parentId } = deleting
    setDeleteBusy(true)
    const res = await deleteComment(item.id)
    setDeleteBusy(false)
    if (!res.ok) { setDeleteError(res.error || "It couldn't be deleted."); return }
    if (parentId) {
      setComments(prev => prev.map(c => (c.id === parentId ? { ...c, replies: c.replies.filter(r => r.id !== item.id) } : c)))
    } else {
      setComments(prev => prev.filter(c => c.id !== item.id))
      if (focusedId === item.id) onFocus?.(null)
    }
    setDeleting(null)
  }

  // A highlight is removed at once: there's nothing in it to lose but the marking.
  const removeHighlight = async item => {
    const res = await deleteComment(item.id)
    if (!res.ok) return
    setComments(prev => prev.filter(c => c.id !== item.id))
    if (focusedId === item.id) onFocus?.(null)
  }

  // On a published version, other people's comments are the record (below, read only); what's worked with
  // here is the reader's own private comments and highlights.
  const live = published ? comments.filter(c => c.private) : comments
  const record = published ? comments.filter(c => !c.private) : []
  // In document order: comments on words by where the words are, then the rest, newest first.
  const place = c => anchorPositions[c.id] ?? Infinity
  const open = live.filter(c => c.status === 'open').sort((a, b) => place(a) - place(b))
  const resolved = live.filter(c => c.status === 'resolved')
  const isGone = c => c.anchor_type === 'text' && anchorPositions[c.id] === null

  return (
    <div className="flex-1 min-h-0 flex flex-col bg-gray-50 overflow-hidden">
      <div className="flex-1 overflow-y-auto p-3 space-y-3">
        {published && (
          <p className="text-xs text-muted leading-relaxed">
            This version has been published. Its comments are kept as a record; new ones go on the draft. Here you
            can add private comments and highlights, which only you see.
          </p>
        )}
        <div className="space-y-1.5">
          {pendingAnchor ? (
            <div className="flex items-start gap-1.5">
              <div className="flex-1 min-w-0"><Quote text={pendingAnchor.quote} /></div>
              <button type="button" onClick={onClearAnchor} title="Comment on the whole document instead"
                aria-label="Comment on the whole document instead"
                className="shrink-0 text-muted hover:text-primary text-xs leading-none">✕</button>
            </div>
          ) : (
            <p className="text-[10px] text-muted">To comment on or highlight particular words, select them in the document first.</p>
          )}
          <textarea ref={addRef} value={addBody} onChange={e => setAddBody(e.target.value)} rows={3}
            aria-label="New comment"
            placeholder={isPrivate
              ? (pendingAnchor ? 'A private comment on these words…' : 'A private comment on this document…')
              : (pendingAnchor ? 'Comment on these words…' : 'Add a comment on this document…')}
            className="w-full border border-gray-200 rounded px-2.5 py-2 text-xs resize-none focus:outline-none focus:ring-1 focus:ring-blue-300 bg-white" />
          {!published && (
            <label className="flex items-center gap-1.5 text-[11px] text-primary cursor-pointer select-none">
              <input type="checkbox" checked={makePrivate} onChange={e => setMakePrivate(e.target.checked)} className="rounded border-gray-300" />
              Private: only I see it
            </label>
          )}
          {addError && <p role="alert" className="text-[10px] text-red-500">{addError}</p>}
          <button type="button" onClick={handleAdd} disabled={submitting || !addBody.trim()}
            className="w-full text-xs py-1.5 bg-stone-700 text-white rounded hover:bg-stone-800 disabled:opacity-50">
            {submitting ? 'Adding…' : isPrivate ? 'Add private comment' : 'Add comment'}
          </button>
        </div>

        {open.length === 0 ? (
          <p className="text-xs text-muted text-center py-2 italic">
            {published ? 'You have no private comments or highlights on this version.' : 'No open comments.'}
          </p>
        ) : (
          open.map(c => (c.kind === 'highlight' ? (
            <HighlightCard key={c.id} item={c} gone={isGone(c)} isSelected={focusedId === c.id}
              onSelect={() => onFocus?.(c.id)} onRemove={() => removeHighlight(c)} />
          ) : (
            <CommentCard key={c.id} comment={c} gone={isGone(c)} me={me} onReplyAdded={handleReplyAdded}
              onResolved={handleResolved} onAskDelete={askDelete} isSelected={focusedId === c.id}
              onSelect={() => onFocus?.(c.id)} />
          )))
        )}

        {resolved.length > 0 && (
          <div>
            <button type="button" onClick={() => setShowResolved(v => !v)}
              className="text-[10px] text-muted hover:text-primary w-full text-left py-1">
              {showResolved ? '▾' : '▸'} Show resolved ({resolved.length})
            </button>
            {showResolved && (
              <div className="space-y-2 mt-1">
                {resolved.map(c => (
                  <CommentCard key={c.id} comment={c} gone={false} me={me} onReplyAdded={handleReplyAdded}
                    onResolved={handleResolved} onAskDelete={askDelete} />
                ))}
              </div>
            )}
          </div>
        )}

        {published && (record.length === 0 ? (
          <p className="text-xs text-muted italic">No comments were made on this version.</p>
        ) : (
          <div>
            <button type="button" onClick={() => setShowRecord(v => !v)} className="text-xs text-primary hover:underline w-full text-left py-1">
              {showRecord ? '▾' : '▸'} Comments made on this version ({record.length})
            </button>
            {showRecord && (
              <div className="space-y-2 mt-2">
                <p className="text-[10px] text-muted">Kept as a record: they can't be changed.</p>
                {record.map(c => <CommentCard key={c.id} comment={c} record />)}
              </div>
            )}
          </div>
        ))}
      </div>

      {deleting && (
        <ConfirmDialog danger title={deleting.parentId ? 'Delete reply' : 'Delete comment'}
          message={deleting.parentId ? 'This reply will be permanently deleted. The comment it answers will stay.'
            : deleting.item.replies?.length ? `This comment and its ${deleting.item.replies.length === 1 ? 'reply' : `${deleting.item.replies.length} replies`} will be permanently deleted.`
            : 'This comment will be permanently deleted.'}
          confirmLabel="Delete" busyLabel="Deleting…" busy={deleteBusy} error={deleteError}
          onConfirm={confirmDelete} onCancel={cancelDelete} />
      )}
    </div>
  )
}

// Fetches a version's comments: [comments, setComments, reload].
export function useComments(versionId) {
  const [comments, setComments] = useState([])
  const reload = useCallback(() => {
    if (!versionId) return
    listComments(versionId).then(res => { if (res.ok) setComments(res.data) })
  }, [versionId])
  useEffect(() => { setComments([]); reload() }, [reload])
  return [comments, setComments, reload]
}
