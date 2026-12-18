import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useLocation, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { ErrorText, inputCls } from '../../../shared/AppShell'
import useTitle from '../../../shared/useTitle'
import {
  addComment, downloadUrl, getDocument, getLine, getVersion, linkToLine, listAuthors, publishVersion,
  resetDocument, saveVersion, updateDocument,
} from '../api'
import { apiFetch } from '../../../shared/auth'
import CommentSidebar, { useComments } from '../components/CommentSidebar'
import ConfirmDialog from '../components/ConfirmDialog'
import RichTextEditor from '../components/RichTextEditor'
import VersionDiffModal from '../components/VersionDiffModal'
import { createPdf } from '../lib/documentPdf'
import { merge3 } from '../lib/merge'
import { uploadPicture } from '../lib/pictures'

const AUTOSAVE_MS = 1500

// A document: its versions (the draft is edited, published ones are read), the editor, and its comments beside
// it. Whoever holds docs.documents edits the draft, saved as they type; the author publishes it (D3); the author
// or an administrator resets it (D5). Links to a line here (/docs/ref/DOC-0001#a=key) arrive with #a=key and
// the line's words are highlighted and brought into view.
export default function DocumentPage({ me }) {
  const { id } = useParams()
  const [params, setParams] = useSearchParams()
  const location = useLocation()
  const navigate = useNavigate()
  const [doc, setDoc] = useState(null)
  const [error, setError] = useState('')
  const [version, setVersion] = useState(null)       // the version shown, its text as last saved
  const [editorBody, setEditorBody] = useState('')
  const [saveError, setSaveError] = useState('')
  const [notice, setNotice] = useState('')
  const [mode, setMode] = useState('rendered')       // rendered | markdown
  const [dialog, setDialog] = useState(null)         // 'publish' | 'reset' | 'diff' | 'details'
  const [busy, setBusy] = useState(false)
  const [makingPdf, setMakingPdf] = useState(false)
  const [dialogError, setDialogError] = useState('')
  const [reason, setReason] = useState('')
  const [details, setDetails] = useState(null)       // the Details dialog's fields: {title, reference, author}
  const [authors, setAuthors] = useState([])
  // Comments: the one chosen, the words a new one is on, where each one's words are.
  const [focusedId, setFocusedId] = useState(null)
  const [pendingAnchor, setPendingAnchor] = useState(null)
  const [writeRequest, setWriteRequest] = useState(0)
  const [anchorPositions, setAnchorPositions] = useState({})
  const [lineTarget, setLineTarget] = useState(null)
  const [versionKey, setVersionKey] = useState(0)    // bumped to load the version again (after a reset, its id is the same)

  useTitle(doc ? `${doc.reference} ${doc.title} · Fleet` : 'Documents · Fleet')

  const loadDoc = useCallback(() => getDocument(id).then(res => {
    if (res.ok) setDoc(res.data)
    else setError(res.status === 404 ? 'There is no such document.' : res.error)
    return res
  }), [id])
  useEffect(() => { loadDoc() }, [loadDoc])

  // The version shown: the one in the address, else the draft for whoever edits, the published one for others.
  const versions = doc?.versions || []
  const draft = versions.find(v => v.status === 'draft')
  const published = versions.find(v => v.status === 'published')
  const chosen = Number(params.get('v')) || (doc?.can_edit ? draft?.id : (published || draft)?.id)
  const shown = versions.find(v => v.id === chosen)

  const versionRef = useRef(null)
  const bodyRef = useRef('')
  useEffect(() => {
    if (!chosen) return
    getVersion(chosen).then(res => {
      if (!res.ok) { setError(res.error); return }
      versionRef.current = res.data
      bodyRef.current = res.data.content
      setVersion(res.data)
      setEditorBody(res.data.content)
      setSaveError('')
    })
  }, [chosen, versionKey])

  const [comments, setComments, reloadComments] = useComments(version?.id)
  const editable = !!(version && doc?.can_edit && version.status === 'draft' && version.id === chosen)

  // ── Saving ──────────────────────────────────────────────────────────────────
  // Saves what's in the editor (autosaved, or before publishing or moving away), saying what text it started
  // from: if someone else saved since, nothing is saved and their text comes back, merged here word by word with
  // the typing not yet saved (lib/merge; where both changed the same words, the typing here is kept), then saved.
  const inFlight = useRef(null)
  const doSave = async () => {
    const current = versionRef.current
    const body = bodyRef.current
    if (!current || current.status !== 'draft' || body === current.content) return true
    setSaveError('')
    const res = await saveVersion(current.id, body, current.content)
    if (res.status === 409 && typeof res.body?.content === 'string') {
      const theirs = res.body.content
      const merged = merge3(current.content, bodyRef.current, theirs).text
      versionRef.current = { ...current, content: theirs }
      bodyRef.current = merged
      setEditorBody(merged)
      setNotice(`${res.body.saved_by?.name || 'Someone'} saved this draft meanwhile: their changes are merged with yours.`)
      return false
    }
    if (!res.ok) { setSaveError(res.error || 'Not saved.'); return false }
    versionRef.current = res.data
    setVersion(res.data)
    reloadComments()                   // a save moves comments onto reworded words
    return true
  }
  const save = () => {
    const run = (inFlight.current || Promise.resolve()).then(doSave)
    inFlight.current = run
    return run.finally(() => { if (inFlight.current === run) inFlight.current = null })
  }
  const dirty = editable && editorBody !== version?.content
  useEffect(() => {
    if (!dirty) return
    const t = setTimeout(save, AUTOSAVE_MS)
    return () => clearTimeout(t)
  }, [editorBody, dirty])       // eslint-disable-line react-hooks/exhaustive-deps

  const onBodyChange = useCallback(md => { bodyRef.current = md; setEditorBody(md) }, [])

  const showVersion = async vid => {
    if (dirty) await save()
    setParams(vid ? { v: String(vid) } : {})
    setFocusedId(null)
    setPendingAnchor(null)
  }

  // ── Links to lines ──────────────────────────────────────────────────────────
  useEffect(() => {
    const key = location.hash.match(/^#a=([a-z0-9]+)/)?.[1]
    if (!key || !version) { setLineTarget(null); return }
    getLine(key, version.id).then(res => {
      if (!res.ok) { setNotice('The line this link goes to is not in this document.'); return }
      const d = res.data
      setLineTarget({ quote: d.quote, prefix: d.prefix, suffix: d.suffix,
                      first: d.first_quote ? { quote: d.first_quote, prefix: d.first_prefix, suffix: d.first_suffix } : null })
    })
  }, [location.hash, version?.id])   // eslint-disable-line react-hooks/exhaustive-deps
  const onLineTarget = useCallback(found => {
    if (!found && lineTarget) setNotice(`The linked line is no longer in this version. It read: “${lineTarget.first?.quote || lineTarget.quote}”`)
  }, [lineTarget])
  const onLinkHere = useCallback(hash => navigate({ search: location.search, hash }), [navigate, location.search])

  const copyLink = async anchor => {
    const res = await linkToLine(version.id, anchor)
    if (!res.ok) { setNotice(res.error); return }
    const url = window.location.origin + res.data.path
    try {
      await navigator.clipboard.writeText(url)
      setNotice('Link copied: paste it onto words in another document.')
    } catch {
      setNotice(`Copy this link: ${url}`)
    }
  }
  const copyDocumentLink = async () => {
    const url = `${window.location.origin}/docs/ref/${doc.reference}`
    try { await navigator.clipboard.writeText(url); setNotice('Link to the document copied.') } catch { setNotice(`Copy this link: ${url}`) }
  }

  const highlight = async anchor => {
    const res = await addComment({ version: version.id, kind: 'highlight', anchor_type: 'text', quote: anchor.quote,
                                   quote_prefix: anchor.prefix, quote_suffix: anchor.suffix })
    if (res.ok) setComments(prev => [res.data, ...prev])
    else setNotice(res.error)
  }

  // ── Publish, reset, rename ──────────────────────────────────────────────────
  const closeDialog = useCallback(() => { setDialog(null); setDialogError(''); setReason(''); setDetails(null) }, [])
  const publish = async () => {
    setBusy(true)
    if (!(await save())) { setBusy(false); setDialogError('Your typing could not be saved first.'); return }
    const res = await publishVersion(versionRef.current.id)
    setBusy(false)
    if (!res.ok) { setDialogError(res.error); return }
    setDoc(res.data)
    closeDialog()
    setParams({})
    setVersionKey(k => k + 1)
    setNotice(`Published as v${versionRef.current.number}. A new draft follows it.`)
  }
  const reset = async () => {
    setBusy(true)
    if (editable) await save()
    const res = await resetDocument(doc.id, reason)
    setBusy(false)
    if (!res.ok) { setDialogError(res.error); return }
    setDoc(res.data)
    closeDialog()
    setParams({})
    setVersionKey(k => k + 1)
    reloadComments()
    setNotice('Reset: the latest text is kept as v1, a draft.')
  }
  // Details: the title (anyone who edits documents), the reference and author (the author or an administrator).
  const openDetails = () => {
    setDetails({ title: doc.title, reference: doc.reference, author: doc.author.id })
    setDialog('details')
    if (doc.can_change_details) listAuthors().then(res => res.ok && setAuthors(res.data))
  }
  const saveDetails = async () => {
    const fields = {}
    if (details.title.trim() !== doc.title) fields.title = details.title
    if (details.reference.trim() !== doc.reference) fields.reference = details.reference
    if (details.author !== doc.author.id) fields.author = details.author
    if (!Object.keys(fields).length) { closeDialog(); return }
    setBusy(true)
    const res = await updateDocument(doc.id, fields)
    setBusy(false)
    if (!res.ok) { setDialogError(res.error); return }
    setDoc(d => ({ ...d, ...res.data }))
    closeDialog()
    setNotice(fields.reference ? `Details saved. Links made with ${doc.reference} still open this document.` : 'Details saved.')
  }
  const download = async () => {
    const res = await apiFetch(downloadUrl(version.id))
    if (!res?.ok) { setNotice('The download failed.'); return }
    const url = URL.createObjectURL(await res.blob())
    const a = Object.assign(document.createElement('a'), { href: url, download: `${doc.reference} v${version.number}.md` })
    a.click()
    URL.revokeObjectURL(url)
  }
  // Create PDF: the version shown, as it is on screen (a draft's text as typed, saved or not).
  const makePdf = async () => {
    setMakingPdf(true)
    setNotice('')
    try {
      const name = await createPdf(doc, version, editable ? editorBody : version.content)
      setNotice(`Saved ${name}.`)
    } catch (e) {
      setNotice(e.message || 'The PDF could not be made.')
    } finally {
      setMakingPdf(false)
    }
  }

  if (error) return <div className="space-y-2"><ErrorText error={error} /><Link to="/documents" className="text-accent text-sm">All documents</Link></div>
  if (!doc || !version) return <p className="text-sm text-muted">Loading…</p>

  const older = versions.find(v => v.number === version.number - 1) || versions[versions.length - 1]
  const btn = 'px-2.5 py-1 text-xs rounded border border-border text-primary hover:bg-gray-50 disabled:opacity-50'

  return (
    <div className="flex flex-col h-[calc(100vh-7.5rem)] -m-6">
      <div className="shrink-0 px-6 py-3 border-b border-border bg-surface space-y-2">
        <div className="flex items-center gap-3 flex-wrap">
          <Link to="/documents" className={`${btn} inline-flex items-center gap-1`}>
            <span aria-hidden="true">←</span> All documents
          </Link>
          <span className="font-mono text-xs text-muted">{doc.reference}</span>
          <h2 className="text-lg font-semibold text-primary">{doc.title}</h2>
          <span className="text-xs text-muted">Author: {doc.author.name}</span>
          {doc.can_edit && <button type="button" onClick={openDetails} className={btn}>Details</button>}
        </div>
        <div className="flex items-center gap-2 flex-wrap text-xs">
          <label className="text-muted" htmlFor="version">Version</label>
          <select id="version" value={version.id} onChange={e => showVersion(Number(e.target.value))}
            className="border border-border rounded px-2 py-1 text-xs text-primary bg-surface">
            {versions.map(v => (
              <option key={v.id} value={v.id}>
                v{v.number} · {v.status === 'draft' ? 'Draft' : v.status === 'published' ? 'Published' : 'Superseded'}
                {v.published_at ? ` ${new Date(v.published_at).toLocaleDateString('en-AU')}` : ''}
              </option>
            ))}
          </select>
          <span className="inline-flex rounded border border-border overflow-hidden" role="group" aria-label="Show as">
            {[['rendered', 'Rendered'], ['markdown', 'Markdown']].map(([key, label]) => (
              <button key={key} type="button" onClick={() => setMode(key)} aria-pressed={mode === key}
                className={`px-2 py-1 ${mode === key ? 'bg-primary text-white' : 'text-primary hover:bg-gray-50'}`}>{label}</button>
            ))}
          </span>
          <span className="flex-1" />
          {versions.length > 1 && <button type="button" onClick={() => setDialog('diff')} className={btn}>Compare versions</button>}
          <button type="button" onClick={copyDocumentLink} className={btn}>Copy link</button>
          <button type="button" onClick={download} className={btn}>Download .md</button>
          <button type="button" onClick={makePdf} disabled={makingPdf} className={btn}>{makingPdf ? 'Making PDF…' : 'Create PDF'}</button>
          {doc.is_author && version.status === 'draft' && doc.can_edit && (
            <button type="button" onClick={() => setDialog('publish')} className={`${btn} bg-primary text-white border-primary hover:bg-primary/90`}>Publish</button>
          )}
          {doc.can_reset && <button type="button" onClick={() => setDialog('reset')} className={`${btn} text-danger`}>Reset</button>}
        </div>
        {(notice || saveError) && (
          <div role="status" className="flex items-center gap-2 text-xs bg-blue-50 border border-blue-200 text-blue-800 rounded px-3 py-1.5">
            <span className="flex-1">{saveError || notice}</span>
            <button type="button" onClick={() => { setNotice(''); setSaveError('') }} aria-label="Dismiss" className="text-blue-700">✕</button>
          </div>
        )}
      </div>
      <div className="flex-1 min-h-0 flex">
        <div className="flex-1 min-w-0 flex flex-col">
          {mode === 'markdown' ? (
            <pre data-testid="markdown" className="flex-1 overflow-auto p-6 bg-white text-xs font-mono whitespace-pre-wrap text-primary">{editorBody}</pre>
          ) : (
            <RichTextEditor
              key={version.id}
              body={editorBody}
              onBodyChange={onBodyChange}
              readOnly={!editable}
              resizable
              placeholder={editable ? 'Start writing…' : 'This version has no text.'}
              comments={comments.filter(c => c.status === 'open' && c.quote)}
              focusedCommentId={focusedId}
              pendingAnchor={pendingAnchor}
              onCommentClick={setFocusedId}
              onCommentSelection={anchor => { setPendingAnchor(anchor); setWriteRequest(n => n + 1) }}
              onHighlightSelection={highlight}
              onLinkSelection={copyLink}
              lineTarget={lineTarget}
              onLineTarget={onLineTarget}
              documentRef={doc.reference}
              onLinkHere={onLinkHere}
              onAnchorsResolved={setAnchorPositions}
              onPictureUpload={editable ? file => uploadPicture(doc.id, file) : undefined}
            />
          )}
        </div>
        <aside className="w-80 shrink-0 border-l border-border flex flex-col" aria-label="Comments">
          <div className="shrink-0 px-4 py-2 border-b border-border bg-surface text-xs font-semibold text-primary">
            Comments{shown ? ` on v${shown.number}` : ''}
          </div>
          <CommentSidebar
            versionId={version.id}
            me={me}
            comments={comments}
            setComments={setComments}
            pendingAnchor={pendingAnchor}
            onClearAnchor={() => setPendingAnchor(null)}
            writeRequest={writeRequest}
            focusedId={focusedId}
            onFocus={setFocusedId}
            anchorPositions={anchorPositions}
            published={version.status !== 'draft'}
          />
        </aside>
      </div>

      {dialog === 'diff' && (
        <VersionDiffModal versions={versions} older={older.id} newer={version.id} onClose={closeDialog} />
      )}
      {dialog === 'details' && details && (
        <ConfirmDialog title={`Details of ${doc.reference}`} confirmLabel="Save" busyLabel="Saving…"
          busy={busy} error={dialogError} canConfirm={!!details.title.trim() && !!details.reference.trim()}
          onConfirm={saveDetails} onCancel={closeDialog}>
          <label className="block text-xs text-muted">Title
            <input value={details.title} onChange={e => setDetails(d => ({ ...d, title: e.target.value }))}
              autoFocus className={`${inputCls} w-full mt-1`} />
          </label>
          <label className="block text-xs text-muted">Reference
            <input value={details.reference} onChange={e => setDetails(d => ({ ...d, reference: e.target.value }))}
              disabled={!doc.can_change_details} maxLength={20} className={`${inputCls} w-full mt-1 font-mono disabled:opacity-60`} />
          </label>
          <label className="block text-xs text-muted">Author
            <select value={details.author} onChange={e => setDetails(d => ({ ...d, author: Number(e.target.value) }))}
              disabled={!doc.can_change_details} className={`${inputCls} w-full mt-1 disabled:opacity-60`}>
              {(authors.some(a => a.id === doc.author.id) ? authors : [doc.author, ...authors]).map(a => (
                <option key={a.id} value={a.id}>{a.name}</option>
              ))}
            </select>
          </label>
          <p className="text-xs text-muted">
            {doc.can_change_details
              ? 'The author publishes the document. Links made with an old reference still open it.'
              : 'Only the author or an administrator changes the reference and the author.'}
          </p>
        </ConfirmDialog>
      )}
      {dialog === 'publish' && (
        <ConfirmDialog title={`Publish v${version.number}`} confirmLabel="Publish" busyLabel="Publishing…"
          message={`v${version.number} becomes the published version${published ? ` and v${published.number} is superseded` : ''}. Its comments are kept as a record, and a new draft follows it.`}
          busy={busy} error={dialogError} onConfirm={publish} onCancel={closeDialog} />
      )}
      {dialog === 'reset' && (
        <ConfirmDialog danger title={`Reset ${doc.reference}`} confirmLabel="Reset" busyLabel="Resetting…"
          busy={busy} error={dialogError} canConfirm={!!reason.trim()} onConfirm={reset} onCancel={closeDialog}
          message="The latest text is kept, as v1 and a draft. Everything else goes for good: every other version, published ones included, every comment and highlight, and the record of who changed what. Links from other documents still work.">
          <textarea value={reason} onChange={e => setReason(e.target.value)} rows={2} aria-label="Reason"
            placeholder="Why it is being reset (kept in the audit log)" className={`${inputCls} w-full`} />
        </ConfirmDialog>
      )}
    </div>
  )
}
