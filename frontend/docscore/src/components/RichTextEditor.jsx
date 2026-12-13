import { useState, useEffect, useRef, useCallback } from 'react'
import { useEditor, useEditorState, EditorContent } from '@tiptap/react'
import StarterKit from '@tiptap/starter-kit'
import Underline from '@tiptap/extension-underline'
import Link from '@tiptap/extension-link'
import Placeholder from '@tiptap/extension-placeholder'
import { Table as BaseTable, TableRow, TableCell as BaseTableCell, TableHeader as BaseTableHeader } from '@tiptap/extension-table'
import { Markdown } from 'tiptap-markdown'
import { Extension } from '@tiptap/core'
import { EditorState, Plugin, PluginKey } from '@tiptap/pm/state'
import { Decoration, DecorationSet } from '@tiptap/pm/view'
import { anchorFor, docText, findAnchor } from '../lib/commentAnchors'
import { canMoveRow, moveRow } from '../lib/tableRows'
import { CELL_COLOURS, withCellColours } from '../lib/cellColours'
import { createMarkdownTables, lostMessage, unsavable, widenTables } from '../lib/markdownTables'
import { createPictureExtension } from './pictureNode'

// The document editor, from blue's librarycore RichTextEditor, without AI suggestions and (until D-3) tracked
// changes; with pictures (components/pictureNode). Text in and out is Markdown (tiptap-markdown). It also draws the comments' words (each in its
// author's colour), the words a comment is being written on, and the line a link was followed to; and offers
// Comment, Highlight and Copy link by the words selected.

// A link to a document or a line in it (/docs/ref/DOC-0001#a=key), as pasted (Copy link puts the whole address
// on the clipboard, so it pastes as a link):
// - kept as /docs/ref/..., without the site's address: the same wherever it was copied from;
// - pasted on its own (no words selected), named by the document's reference: DOC-0001, not the address.
export const REF_PATH = '/docs/ref/'
const SITE = /^https?:\/\/[^/\s]+(?=\/docs\/ref\/)/
const DOC_HREF = /^(?:https?:\/\/[^/\s]+)?\/docs\/ref\/([A-Za-z0-9._-]*[A-Za-z0-9_-])(?:#a=[a-z0-9]+)?/
const DOC_ADDRESS = /(?:https?:\/\/[^/\s]+)?\/docs\/ref\/([A-Za-z0-9._-]*[A-Za-z0-9_-])(?:#a=[a-z0-9]+[^\s)\]]*)?/g
const WHOLE_ADDRESS = new RegExp(`^${DOC_ADDRESS.source}$`)
const DocumentLinks = Extension.create({
  name: 'documentLinks',
  addProseMirrorPlugins() {
    return [new Plugin({
      key: new PluginKey('documentLinks'),
      appendTransaction(trs, _old, state) {
        if (!trs.some(tr => tr.docChanged)) return null
        const link = state.schema.marks.link
        if (!link) return null
        const edits = []          // {from, to, text, marks}: made last first, so the places stay right
        state.doc.descendants((node, pos) => {
          if (!node.isText) return
          const mark = node.marks.find(m => m.type === link && DOC_HREF.test(m.attrs.href || ''))
          if (mark) {
            const href = mark.attrs.href.replace(SITE, '')
            const named = WHOLE_ADDRESS.test(node.text.trim())     // the link's words are its address
            if (href === mark.attrs.href && !named) return
            const marks = node.marks.filter(m => m !== mark).concat(link.create({ ...mark.attrs, href }))
            edits.push({ from: pos, to: pos + node.nodeSize, text: named ? href.match(DOC_HREF)[1] : node.text, marks })
            return
          }
          if (node.marks.some(m => m.type === link)) return
          // The address as words (pasted where it didn't become a link): made a link, named by the reference.
          for (const m of node.text.matchAll(DOC_ADDRESS)) {
            if (!SITE.test(m[0])) continue                      // only a whole address: not words that mention one
            const href = m[0].replace(SITE, '')
            edits.push({ from: pos + m.index, to: pos + m.index + m[0].length, text: m[1],
                         marks: node.marks.concat(link.create({ href })) })
          }
        })
        if (!edits.length) return null
        const tr = state.tr
        for (const e of edits.reverse()) tr.replaceWith(e.from, e.to, state.schema.text(e.text, e.marks))
        return tr
      },
    })]
  },
})

// What the toolbar's buttons reflect ([type, attrs]): see useEditorState below.
const TOOLBAR_STATES = [
  ['bold'], ['italic'], ['underline'], ['strike'], ['code'], ['link'], ['blockquote'], ['bulletList'],
  ['orderedList'], ['table'], ['heading', { level: 1 }], ['heading', { level: 2 }], ['heading', { level: 3 }],
]

// Tables kept in Markdown's shape, and text with a lost table never saved (lib/markdownTables).
export const MarkdownTables = createMarkdownTables({ Extension, Plugin })
// Table cells can be coloured (lib/cellColours: a {bg:green} tag at the start of the cell in Markdown).
const { Table, TableCell, TableHeader } = withCellColours({
  Table: BaseTable, TableCell: BaseTableCell, TableHeader: BaseTableHeader,
})
export { unsavable }

// ── Comments on highlighted text ──────────────────────────────────────────────
// Each open comment's words highlighted wherever they now are (lib/commentAnchors), the focused comment's
// more strongly; clicking a highlight opens its comment. commentRef.current holds the comments ({id, quote,
// prefix, suffix}), the focused one's id, the words a comment is being written on (pending), and what to do
// on a click. The plugin's state also says where each comment's words start, or null if they're gone.
// A highlight (kind 'highlight': the reader's own, no text) is drawn as a marker pen, not a comment.

const commentKey = new PluginKey('commentAnchors')

// A comment's words, in its author's colour: tinted with a dotted underline, stronger while it is open.
const commentStyle = (c, focused) =>
  `background-color: ${c}${focused ? '4d' : '1f'}; border-bottom: 2px ${focused ? 'solid' : 'dotted'} ${c};`

function buildCommentAnchors(doc, c) {
  const info = docText(doc)
  const decos = [], found = {}
  const pending = c?.pending && findAnchor(info, c.pending)
  if (pending && pending.to > pending.from) decos.push(Decoration.inline(pending.from, pending.to, { class: 'comment-pending' }))
  for (const comment of c?.comments || []) {
    const r = findAnchor(info, comment) || (comment.first && findAnchor(info, comment.first))
    found[comment.id] = r ? r.from : null
    if (!r || r.to <= r.from) continue
    const focused = comment.id === c.focused
    if (comment.kind === 'highlight') {
      decos.push(Decoration.inline(r.from, r.to, {
        class: focused ? 'note-highlight note-highlight-focus' : 'note-highlight',
        'data-comment-id': String(comment.id),
        title: 'Your highlight: only you see it',
      }))
      continue
    }
    decos.push(Decoration.inline(r.from, r.to, {
      class: focused ? 'comment-anchor comment-anchor-focus' : 'comment-anchor',
      'data-comment-id': String(comment.id),
      ...(comment.private ? { title: 'Your private comment: only you see it' } : {}),
      ...(comment.colour ? { style: commentStyle(comment.colour, focused) } : {}),
    }))
  }
  return { decos: DecorationSet.create(doc, decos), found }
}

function createCommentAnchorsExtension(commentRef) {
  return Extension.create({
    name: 'commentAnchors',
    addProseMirrorPlugins() {
      return [new Plugin({
        key: commentKey,
        state: {
          init: (_, state) => buildCommentAnchors(state.doc, commentRef.current),
          apply: (tr, old, _oldState, newState) =>
            tr.docChanged || tr.getMeta(commentKey) ? buildCommentAnchors(newState.doc, commentRef.current) : old,
        },
        props: {
          decorations: state => commentKey.getState(state).decos,
          handleDOMEvents: {
            click(_view, event) {
              if (!window.getSelection()?.isCollapsed) return false      // selecting, not opening
              const el = event.target.closest?.('[data-comment-id]')
              if (el) commentRef.current?.onClick?.(Number(el.dataset.commentId))
              return false
            },
          },
        },
      })]
    },
  })
}

// The words selected in the editor, as a comment's anchor, and where to show the Comment button.
function selectedAnchor(view) {
  const sel = window.getSelection()
  if (!sel || sel.isCollapsed || !sel.rangeCount) return null
  const range = sel.getRangeAt(0)
  if (!view.dom.contains(range.commonAncestorContainer)) return null
  let a, b
  try {
    a = view.posAtDOM(range.startContainer, range.startOffset)
    b = view.posAtDOM(range.endContainer, range.endOffset)
  } catch { return null }
  const anchor = anchorFor(view.state.doc, Math.min(a, b), Math.max(a, b))
  if (!anchor) return null
  const rect = range.getBoundingClientRect?.() || { right: 0, bottom: 0 }
  return { anchor, left: Math.min(rect.right, window.innerWidth - 110), top: rect.bottom + 6 }
}

// ── Toolbar ───────────────────────────────────────────────────────────────────

// The table toolbar's Cell colour button: a row of swatches, for the cell the cursor is in or the cells
// selected; None takes the colour off.
function CellColourPicker({ editor }) {
  const [open, setOpen] = useState(false)
  const current = editor.getAttributes('tableCell').background || editor.getAttributes('tableHeader').background
  const fill = CELL_COLOURS.find(c => c.key === current)?.fill
  const choose = key => { editor.chain().focus().setCellAttribute('background', key).run(); setOpen(false) }
  return (
    <span className="relative inline-flex">
      <Btn onClick={() => setOpen(o => !o)} active={open} title="Cell colour">
        <svg viewBox="0 0 16 16" className="w-3.5 h-3.5">
          <rect x="1.5" y="1.5" width="13" height="13" rx="1.5" fill={fill || 'none'} stroke="currentColor" strokeWidth="1.5" />
          <path d="M5 11 8 4l3 7M6.2 8.6h3.6" fill="none" stroke="currentColor" strokeWidth="1.3" />
        </svg>
      </Btn>
      {open && (
        <span className="absolute left-0 top-8 z-30 flex items-center gap-1 rounded-lg border border-gray-200 bg-white p-1.5 shadow-md"
              onMouseDown={ev => ev.preventDefault()}>
          {CELL_COLOURS.map(c => (
            <button key={c.key} type="button" title={c.label} aria-label={c.label}
                    onMouseDown={ev => { ev.preventDefault(); choose(c.key) }}
                    className={`w-6 h-6 rounded border ${current === c.key ? 'border-stone-700 ring-1 ring-stone-700' : 'border-gray-300 hover:border-stone-500'}`}
                    style={{ backgroundColor: c.fill }} />
          ))}
          <button type="button" title="No colour" onMouseDown={ev => { ev.preventDefault(); choose(null) }}
                  className="ml-1 px-1.5 h-6 rounded border border-gray-300 text-xs text-muted hover:text-primary hover:border-stone-500">
            None
          </button>
        </span>
      )}
    </span>
  )
}

function Btn({ onClick, active, title, disabled = false, children }) {
  return (
    <button
      type="button"
      disabled={disabled}
      onMouseDown={e => { e.preventDefault(); if (!disabled) onClick() }}
      title={title}
      aria-label={title}
      className={`inline-flex items-center justify-center w-7 h-7 rounded text-sm font-medium select-none transition-colors ${
        disabled ? 'text-gray-300 cursor-default'
          : active ? 'bg-accent/10 text-accent' : 'text-muted hover:text-primary hover:bg-gray-100'
      }`}
    >
      {children}
    </button>
  )
}

const Sep = () => <span className="w-px h-4 bg-border mx-0.5 self-center shrink-0" />

// ── Adjustable page width ─────────────────────────────────────────────────────

const WIDTH_KEY = 'docs_page_width'
const MIN_WIDTH = 420
// Narrower than most screens, so the margins show the page can be widened.
const DEFAULT_WIDTH = 860
const FULL = 'full'

// The document's width in px, or null for the full width of the window; remembered in this browser.
function useResizableWidth(enabled) {
  const [width, setWidth] = useState(() => {
    if (!enabled) return null
    try {
      const saved = localStorage.getItem(WIDTH_KEY)
      if (saved === FULL) return null
      const w = Number(saved)
      return w >= MIN_WIDTH ? w : DEFAULT_WIDTH
    } catch { return DEFAULT_WIDTH }
  })
  const save = useCallback(w => {
    setWidth(w)
    try { localStorage.setItem(WIDTH_KEY, w ? String(w) : FULL) } catch { /* storage unavailable */ }
  }, [])
  return [width, save]
}

// Drag handles on both edges of the centred document column. Dragging one edge moves both (the column stays
// centred); double-click restores the default.
function WidthHandles({ width, onChange, containerRef }) {
  const startDrag = (ev, side) => {
    ev.preventDefault()
    const available = containerRef.current?.clientWidth || window.innerWidth
    const startX = ev.clientX
    const startWidth = width ?? available
    let latest = width
    const move = e => {
      const w = Math.round(Math.max(MIN_WIDTH, Math.min(available, startWidth + (e.clientX - startX) * side * 2)))
      latest = w >= available ? null : w
      onChange(latest)
    }
    const up = () => {
      window.removeEventListener('mousemove', move)
      window.removeEventListener('mouseup', up)
      document.body.style.cursor = ''
      document.body.style.userSelect = ''
      onChange(latest)
    }
    document.body.style.cursor = 'col-resize'
    document.body.style.userSelect = 'none'
    window.addEventListener('mousemove', move)
    window.addEventListener('mouseup', up)
  }
  return (
    <div className="pointer-events-none absolute inset-y-0 left-1/2 -translate-x-1/2 w-full" style={{ maxWidth: width ?? undefined }}>
      {[-1, 1].map(side => (
        <div
          key={side}
          onMouseDown={e => startDrag(e, side)}
          onDoubleClick={() => onChange(DEFAULT_WIDTH)}
          title="Drag to adjust the page width; double-click for the default"
          className={`group pointer-events-auto absolute inset-y-0 w-2 cursor-col-resize flex justify-center ${side < 0 ? 'left-0' : 'right-0'}`}
        >
          <span className="w-px h-full bg-transparent group-hover:bg-accent/60 transition-colors" />
        </div>
      ))}
    </div>
  )
}

// ── Format Markdown ───────────────────────────────────────────────────────────
// Pasting from most editors brings HTML along with the text, so the Markdown in it (#, **, |, -) arrives as
// literal characters, one paragraph per line. Copying from a chat or a code editor can instead bring the whole
// thing in as one code block. This re-reads the selection, or the whole document, as Markdown: unformatted
// paragraphs, and code blocks with no language (or Markdown's), by their text; anything already formatted
// (headings, tables, bold) by its own Markdown, so it comes through unchanged.

const TABLE_ROW = /^\s*\|/
const LIST_ITEM = /^\s*([-*+]|\d+[.)])\s/
const QUOTE     = /^\s*>/
const FENCE     = /^\s*(```|~~~)/

// Lines of one table, list, quote or code block stay on consecutive lines; everything else becomes its own
// Markdown block.
function joinLines(lines) {
  let out = ''
  let prev = null
  let inFence = false
  for (const line of lines) {
    if (line.plain && !inFence && !line.text.trim()) continue
    const sameBlock = prev?.plain && line.plain && (
      inFence || [TABLE_ROW, LIST_ITEM, QUOTE].some(re => re.test(prev.text) && re.test(line.text)))
    if (prev) out += sameBlock ? '\n' : '\n\n'
    out += line.text
    if (line.plain && FENCE.test(line.text)) inFence = !inFence
    prev = line
  }
  return out
}

const isMarkdownSource = node =>
  node.type.name === 'codeBlock' && ['', 'markdown', 'md'].includes(node.attrs.language || '')

export function formatAsMarkdown(editor) {
  const { doc, selection } = editor.state
  // Whole top-level blocks: from the start of the first selected to the end of the last.
  const $from = doc.resolve(selection.from)
  const $to = doc.resolve(selection.to)
  const from = selection.empty || !$from.depth ? 0 : $from.before(1)
  const to = selection.empty || !$to.depth ? doc.content.size : $to.after(1)
  const serializer = editor.storage.markdown.serializer
  const lines = []
  doc.nodesBetween(from, to, node => {
    if (isMarkdownSource(node)) {
      lines.push({ text: node.textContent, plain: false })
      return false
    }
    let formatted = node.type.name !== 'paragraph'
    node.descendants(child => { if (child.marks.length) formatted = true })
    lines.push(formatted
      ? { text: serializer.serialize(editor.schema.topNodeType.create(null, node)).trimEnd(), plain: false }
      : { text: node.textBetween(0, node.content.size, '\n', leaf => (leaf.type.name === 'hardBreak' ? '\n' : '')), plain: true })
    return false
  })
  const markdown = joinLines(lines)
  if (!markdown.trim()) return
  editor.chain().focus().insertContentAt({ from, to }, markdown).run()
}

// ── RichTextEditor ────────────────────────────────────────────────────────────

const NO_COMMENTS = []

export default function RichTextEditor({
  body = '',
  onBodyChange,
  readOnly = false,
  comments = NO_COMMENTS,     // open comments on highlighted text (the API's: id, quote, quote_prefix, quote_suffix)
  focusedCommentId = null,
  pendingAnchor = null,       // {quote, prefix, suffix}: the words a comment is being written on, kept highlighted
  onCommentClick,             // (id): a highlight clicked
  onCommentSelection,         // ({quote, prefix, suffix}): Comment pressed on selected words
  onHighlightSelection,       // ({quote, prefix, suffix}): Highlight pressed on selected words
  onLinkSelection,            // ({quote, prefix, suffix}): Copy link pressed on selected words (a link to this line)
  lineTarget = null,          // {quote, prefix, suffix, first}: the line a link was followed to, highlighted and shown
  onLineTarget,               // (found): whether lineTarget's words are in the document
  documentRef = null,         // this document's reference (DOC-0001): a link to it stays on the page
  onLinkHere,                 // (hash): a link to this document followed ('#a=key' for a line, or '')
  onAnchorsResolved,          // ({id: position, or null if the words are gone}): as the text changes
  onPictureUpload,            // (file) => {url}: stores a picture with the document (lib/pictures uploadPicture); none: no pictures added
  placeholder = 'Start writing…',
  className = '',
  resizable = false,
}) {
  const [docWidth, setDocWidth] = useResizableWidth(resizable)
  const lastBodyRef    = useRef('')
  const onBodyRef      = useRef(onBodyChange)
  const commentRef     = useRef({ comments: [], focused: null, onClick: null })
  const commentExtRef  = useRef(null)
  const onResolvedRef  = useRef(onAnchorsResolved)
  const lastFoundRef   = useRef('')
  const scrollRef      = useRef(null)
  const [selection, setSelection] = useState(null)   // selected words, for the Comment button
  const [lost, setLost] = useState(null)             // what the last change would lose if saved (unsavable)
  const pictureRef      = useRef({ upload: null, onStatus: null })
  const pictureExtRef   = useRef(null)
  const pictureInputRef = useRef(null)
  const [pictureStatus, setPictureStatus] = useState({ busy: null, error: null })   // a picture being added, or why it wasn't
  pictureRef.current.upload = onPictureUpload || null
  pictureRef.current.onStatus = setPictureStatus

  useEffect(() => { onBodyRef.current     = onBodyChange }, [onBodyChange])
  useEffect(() => { onResolvedRef.current = onAnchorsResolved }, [onAnchorsResolved])
  commentRef.current.onClick = onCommentClick

  if (!commentExtRef.current) commentExtRef.current = createCommentAnchorsExtension(commentRef)
  if (!pictureExtRef.current) pictureExtRef.current = createPictureExtension(pictureRef)

  const reportAnchors = useRef(null)
  const editor = useEditor({
    editable: !readOnly,
    extensions: [
      StarterKit,
      Underline,
      Link.configure({ openOnClick: false }),
      DocumentLinks,
      Placeholder.configure({ placeholder }),
      Table.configure({ resizable: false }),
      TableRow,
      TableCell,
      TableHeader,
      Markdown.configure({ html: false, tightLists: true, transformPastedText: true }),
      MarkdownTables,
      pictureExtRef.current,
      commentExtRef.current,
    ],
    content: '',
    editorProps: { attributes: { spellcheck: 'false' } },
    onUpdate({ editor }) {
      try {
        const md = editor.storage.markdown?.getMarkdown?.() ?? editor.getText()
        // Never save text that has lost part of the document; say so instead (the last change can be undone).
        const lost = unsavable(md, editor.schema)
        setLost(lost)
        if (lost) return
        lastBodyRef.current = md
        onBodyRef.current?.(md)
      } catch { /* serialization edge case */ }
    },
    // Where each comment's words now are, told to the page when that changes.
    onTransaction() { reportAnchors.current?.() },
  })

  reportAnchors.current = () => {
    if (!editor || editor.isDestroyed) return
    const found = commentKey.getState(editor.state)?.found || {}
    const key = JSON.stringify(found)
    if (key === lastFoundRef.current) return
    lastFoundRef.current = key
    onResolvedRef.current?.(found)
  }

  // The comments' highlights follow the comments, the one focused, and the words being commented on.
  useEffect(() => {
    if (!editor || editor.isDestroyed) return
    commentRef.current.comments = comments.map(c => ({
      id: c.id, quote: c.quote, prefix: c.quote_prefix, suffix: c.quote_suffix, kind: c.kind, private: c.private,
      first: c.first_quote ? { quote: c.first_quote, prefix: c.first_prefix, suffix: c.first_suffix } : null,
      colour: c.author?.colour || null,
    }))
    commentRef.current.focused = focusedCommentId
    commentRef.current.pending = pendingAnchor
    editor.view.dispatch(editor.view.state.tr.setMeta(commentKey, true))
  }, [editor, comments, focusedCommentId, pendingAnchor])

  // A comment chosen in the panel: its words brought into view.
  useEffect(() => {
    if (!editor || editor.isDestroyed || focusedCommentId == null) return
    editor.view.dom.querySelector('.comment-anchor-focus, .note-highlight-focus')?.scrollIntoView?.({ behavior: 'smooth', block: 'nearest' })
  }, [editor, focusedCommentId])

  // Words selected (by mouse or keyboard, editable or not): the Comment button shows by them.
  const selectable = !!onCommentSelection
  useEffect(() => {
    if (!editor || !selectable) return
    const check = () => {
      if (editor.isDestroyed) return
      setSelection(selectedAnchor(editor.view))
    }
    const hide = () => setSelection(null)
    const scroller = scrollRef.current
    document.addEventListener('mouseup', check)
    document.addEventListener('keyup', check)
    scroller?.addEventListener('scroll', hide)
    return () => {
      document.removeEventListener('mouseup', check)
      document.removeEventListener('keyup', check)
      scroller?.removeEventListener('scroll', hide)
    }
  }, [editor, selectable])

  // A link followed to a line here: its words highlighted and brought into view (by the words first linked to,
  // where only those are shown); onLineTarget says whether they were found. Tried again as the text arrives (it
  // may not be in the editor yet), until found: then once only, so typing doesn't bring it back into view.
  const onLineTargetRef = useRef(onLineTarget)
  useEffect(() => { onLineTargetRef.current = onLineTarget }, [onLineTarget])
  const lineShownRef = useRef(null)
  useEffect(() => () => {
    if (typeof CSS !== 'undefined') CSS.highlights?.delete('line-target')
  }, [lineTarget])
  useEffect(() => {
    const highlights = typeof CSS !== 'undefined' ? CSS.highlights : undefined
    if (!editor || editor.isDestroyed || !lineTarget?.quote || lineShownRef.current === lineTarget) return
    const frame = requestAnimationFrame(() => {
      if (editor.isDestroyed) return
      const info = docText(editor.state.doc)
      const at = findAnchor(info, lineTarget) || (lineTarget.first?.quote && findAnchor(info, lineTarget.first))
      if (!at) {                         // not there: said once the text is in (not while it's loading)
        if (info.text.trim()) onLineTargetRef.current?.(false)
        return
      }
      onLineTargetRef.current?.(true)
      lineShownRef.current = lineTarget
      const start = editor.view.domAtPos(at.from), end = editor.view.domAtPos(at.to)
      const range = document.createRange()
      try { range.setStart(start.node, start.offset); range.setEnd(end.node, end.offset) } catch { return }
      if (highlights && typeof Highlight !== 'undefined') highlights.set('line-target', new Highlight(range))
      else editor.commands.setTextSelection({ from: at.from, to: at.to })
      const el = start.node.nodeType === 1 ? start.node : start.node.parentElement
      el?.scrollIntoView?.({ behavior: 'smooth', block: 'center' })
    })
    return () => cancelAnimationFrame(frame)
  }, [editor, lineTarget, body])

  // A link to a document (/docs/ref/...) opens it in a new tab: in a document being read, on a click; in one
  // being edited (where a click puts the cursor there), on Ctrl or Cmd and click. A link to this same document
  // (documentRef) stays on the page: onLinkHere gets its #a=key, to go to the line.
  const linkHereRef = useRef({ documentRef, onLinkHere })
  useEffect(() => { linkHereRef.current = { documentRef, onLinkHere } }, [documentRef, onLinkHere])
  useEffect(() => {
    if (!editor) return
    const dom = editor.view.dom
    const click = ev => {
      const a = ev.target.closest?.('a[href]')
      if (!a || !(readOnly || ev.ctrlKey || ev.metaKey)) return
      let url
      try { url = new URL(a.getAttribute('href'), window.location.origin) } catch { return }
      ev.preventDefault()
      if (!url.pathname.startsWith(REF_PATH)) {
        setTimeout(() => window.open(url.href, '_blank', 'noopener'), 0)
        return
      }
      const here = linkHereRef.current
      let ref = url.pathname.slice(REF_PATH.length).replace(/\/$/, '')
      try { ref = decodeURIComponent(ref) } catch { /* left as written */ }
      if (here.onLinkHere && here.documentRef && ref.toUpperCase() === here.documentRef.toUpperCase()) {
        here.onLinkHere(url.hash)
        return
      }
      // Opened just after the click, not during it: a Ctrl or Cmd click would otherwise open it behind.
      setTimeout(() => window.open(url.pathname + url.hash, '_blank', 'noopener'), 0)
    }
    dom.addEventListener('click', click)
    return () => dom.removeEventListener('click', click)
  }, [editor, readOnly])

  // `editable` above is only read when the editor is made: follow readOnly as it changes.
  useEffect(() => {
    if (!editor || editor.isDestroyed || editor.isEditable === !readOnly) return
    editor.setEditable(!readOnly)
  }, [editor, readOnly])

  useEffect(() => {
    if (!editor || editor.isDestroyed) return
    if (body === lastBodyRef.current) return
    lastBodyRef.current = body
    // Loaded, not typed: no update back to the page, and a fresh undo history, so Ctrl+Z can't undo the load
    // (leaving an empty document) or reach back into another version's edits.
    editor.commands.setContent(widenTables(body || ''), { emitUpdate: false })
    editor.view.updateState(EditorState.create({ doc: editor.state.doc, plugins: editor.state.plugins }))
    editor.view.dispatch(editor.view.state.tr.setMeta(commentKey, true))
  }, [editor, body])

  // What the toolbar shows depends on where the cursor is (in a table: the row and column buttons; in bold
  // text: Bold highlighted). Tiptap 3 doesn't redraw for a cursor move alone, so this redraws when one of these
  // changes, not on every keystroke.
  useEditorState({
    editor,
    selector: ({ editor: ed }) => (ed ? [...TOOLBAR_STATES.map(([name, attrs]) => ed.isActive(name, attrs)),
                                        canMoveRow(ed, -1), canMoveRow(ed, 1)].join() : ''),
  })

  if (!editor) return null
  const e = editor

  return (
    <div className={`flex flex-col h-full min-h-0 overflow-hidden ${className}`}>
      {!readOnly && (
        <div role="toolbar" aria-label="Formatting" className="shrink-0 flex items-center gap-0.5 px-2 py-1.5 border-b border-border bg-surface flex-wrap">
          <Btn onClick={() => e.chain().focus().toggleBold().run()} active={e.isActive('bold')} title="Bold">
            <strong>B</strong>
          </Btn>
          <Btn onClick={() => e.chain().focus().toggleItalic().run()} active={e.isActive('italic')} title="Italic">
            <em>I</em>
          </Btn>
          <Btn onClick={() => e.chain().focus().toggleUnderline().run()} active={e.isActive('underline')} title="Underline">
            <span className="underline">U</span>
          </Btn>
          <Btn onClick={() => e.chain().focus().toggleStrike().run()} active={e.isActive('strike')} title="Strikethrough">
            <span className="line-through">S</span>
          </Btn>
          <Sep />
          {[1, 2, 3].map(level => (
            <Btn key={level} onClick={() => e.chain().focus().toggleHeading({ level }).run()} active={e.isActive('heading', { level })} title={`Heading ${level}`}>
              <span className="text-xs">H{level}</span>
            </Btn>
          ))}
          <Sep />
          <Btn onClick={() => e.chain().focus().toggleBulletList().run()} active={e.isActive('bulletList')} title="Bullet list">
            <svg viewBox="0 0 16 16" fill="currentColor" className="w-3.5 h-3.5">
              <circle cx="2" cy="4" r="1.5"/><rect x="5" y="3" width="9" height="2" rx="1"/>
              <circle cx="2" cy="8" r="1.5"/><rect x="5" y="7" width="9" height="2" rx="1"/>
              <circle cx="2" cy="12" r="1.5"/><rect x="5" y="11" width="9" height="2" rx="1"/>
            </svg>
          </Btn>
          <Btn onClick={() => e.chain().focus().toggleOrderedList().run()} active={e.isActive('orderedList')} title="Numbered list">
            <svg viewBox="0 0 16 16" fill="currentColor" className="w-3.5 h-3.5">
              <text x="0" y="5" fontSize="5" fontFamily="monospace">1.</text><rect x="5" y="3" width="9" height="2" rx="1"/>
              <text x="0" y="9" fontSize="5" fontFamily="monospace">2.</text><rect x="5" y="7" width="9" height="2" rx="1"/>
              <text x="0" y="13" fontSize="5" fontFamily="monospace">3.</text><rect x="5" y="11" width="9" height="2" rx="1"/>
            </svg>
          </Btn>
          <Sep />
          <Btn onClick={() => e.chain().focus().toggleBlockquote().run()} active={e.isActive('blockquote')} title="Blockquote">
            <svg viewBox="0 0 16 16" fill="currentColor" className="w-3.5 h-3.5">
              <rect x="1" y="3" width="2" height="10" rx="1"/>
              <rect x="5" y="3" width="10" height="2" rx="1"/><rect x="5" y="7" width="8" height="2" rx="1"/><rect x="5" y="11" width="6" height="2" rx="1"/>
            </svg>
          </Btn>
          <Btn onClick={() => e.chain().focus().toggleCode().run()} active={e.isActive('code')} title="Code">
            <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" className="w-3.5 h-3.5">
              <polyline points="5,4 1,8 5,12"/><polyline points="11,4 15,8 11,12"/>
            </svg>
          </Btn>
          <Btn
            onClick={() => {
              if (e.isActive('link')) { e.chain().focus().unsetLink().run() }
              else { const url = window.prompt('URL:'); if (url) e.chain().focus().setLink({ href: url }).run() }
            }}
            active={e.isActive('link')}
            title={e.isActive('link') ? 'Remove link' : 'Add link'}
          >
            <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" className="w-3.5 h-3.5">
              <path d="M6.5 9.5a3.5 3.5 0 005 0l2-2a3.5 3.5 0 00-5-5l-1 1"/>
              <path d="M9.5 6.5a3.5 3.5 0 00-5 0l-2 2a3.5 3.5 0 005 5l1-1"/>
            </svg>
          </Btn>
          <Btn onClick={() => e.chain().focus().setHorizontalRule().run()} title="Horizontal rule">
            <svg viewBox="0 0 16 16" fill="currentColor" className="w-3.5 h-3.5"><rect x="1" y="7" width="14" height="2" rx="1"/></svg>
          </Btn>
          <Sep />
          <Btn onClick={() => e.chain().focus().insertTable({ rows: 3, cols: 3, withHeaderRow: true }).run()} title="Insert table">
            <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" className="w-3.5 h-3.5">
              <rect x="1" y="1" width="14" height="14" rx="1"/>
              <line x1="1" y1="5" x2="15" y2="5"/><line x1="1" y1="9" x2="15" y2="9"/>
              <line x1="5" y1="5" x2="5" y2="15"/><line x1="10" y1="5" x2="10" y2="15"/>
            </svg>
          </Btn>
          {onPictureUpload && (
            <>
              <Btn onClick={() => pictureInputRef.current?.click()} disabled={!!pictureStatus.busy}
                   title="Add a picture (or paste one, or drag it in)">
                <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" className="w-3.5 h-3.5">
                  <rect x="1" y="2" width="14" height="12" rx="1"/><circle cx="5.5" cy="6" r="1.5"/>
                  <path d="M1.5 12.5l4-4 3 3 2-2 4 4"/>
                </svg>
              </Btn>
              <input ref={pictureInputRef} type="file" accept="image/png,image/jpeg,image/gif,image/webp" multiple
                     className="hidden" data-testid="picture-input"
                     onChange={ev => { e.commands.insertPictureFiles(ev.target.files); ev.target.value = '' }} />
            </>
          )}
          {e.isActive('table') && (
            <>
              <Sep />
              {/* Above the header row, the new row goes below it: the header stays the first row. */}
              <Btn onClick={() => (e.isActive('tableHeader') ? e.chain().focus().addRowAfter() : e.chain().focus().addRowBefore()).run()}
                   title="Add row above">
                <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" className="w-3.5 h-3.5">
                  <rect x="1" y="6" width="14" height="9" rx="1"/>
                  <line x1="6" y1="6" x2="6" y2="15"/><line x1="11" y1="6" x2="11" y2="15"/>
                  <line x1="8" y1="1" x2="8" y2="5"/><line x1="5.5" y1="3" x2="10.5" y2="3"/>
                </svg>
              </Btn>
              <Btn onClick={() => e.chain().focus().addRowAfter().run()} title="Add row below">
                <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" className="w-3.5 h-3.5">
                  <rect x="1" y="1" width="14" height="9" rx="1"/>
                  <line x1="6" y1="1" x2="6" y2="10"/><line x1="11" y1="1" x2="11" y2="10"/>
                  <line x1="8" y1="11" x2="8" y2="15"/><line x1="5.5" y1="13" x2="10.5" y2="13"/>
                </svg>
              </Btn>
              <Btn onClick={() => moveRow(e, -1)} disabled={!canMoveRow(e, -1)} title="Move row up">
                <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" className="w-3.5 h-3.5">
                  <rect x="1" y="8" width="14" height="6" rx="1"/>
                  <line x1="8" y1="1.5" x2="8" y2="6"/><polyline points="5.5,4 8,1.5 10.5,4"/>
                </svg>
              </Btn>
              <Btn onClick={() => moveRow(e, 1)} disabled={!canMoveRow(e, 1)} title="Move row down">
                <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" className="w-3.5 h-3.5">
                  <rect x="1" y="2" width="14" height="6" rx="1"/>
                  <line x1="8" y1="10" x2="8" y2="14.5"/><polyline points="5.5,12 8,14.5 10.5,12"/>
                </svg>
              </Btn>
              <Btn onClick={() => e.chain().focus().deleteRow().run()} title="Delete row">
                <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" className="w-3.5 h-3.5">
                  <rect x="1" y="4" width="14" height="8" rx="1"/>
                  <line x1="6" y1="4" x2="6" y2="12"/><line x1="11" y1="4" x2="11" y2="12"/>
                  <line x1="4" y1="14.5" x2="12" y2="14.5" strokeDasharray="2 1"/>
                </svg>
              </Btn>
              <Sep />
              <Btn onClick={() => e.chain().focus().addColumnBefore().run()} title="Add column left">
                <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" className="w-3.5 h-3.5">
                  <rect x="6" y="1" width="9" height="14" rx="1"/>
                  <line x1="6" y1="6" x2="15" y2="6"/><line x1="6" y1="11" x2="15" y2="11"/>
                  <line x1="1" y1="8" x2="5" y2="8"/><line x1="3" y1="5.5" x2="3" y2="10.5"/>
                </svg>
              </Btn>
              <Btn onClick={() => e.chain().focus().addColumnAfter().run()} title="Add column right">
                <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" className="w-3.5 h-3.5">
                  <rect x="1" y="1" width="9" height="14" rx="1"/>
                  <line x1="1" y1="6" x2="10" y2="6"/><line x1="1" y1="11" x2="10" y2="11"/>
                  <line x1="11" y1="8" x2="15" y2="8"/><line x1="13" y1="5.5" x2="13" y2="10.5"/>
                </svg>
              </Btn>
              <Btn onClick={() => e.chain().focus().deleteColumn().run()} title="Delete column">
                <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" className="w-3.5 h-3.5">
                  <rect x="4" y="1" width="8" height="14" rx="1"/>
                  <line x1="4" y1="6" x2="12" y2="6"/><line x1="4" y1="11" x2="12" y2="11"/>
                  <line x1="14.5" y1="4" x2="14.5" y2="12" strokeDasharray="2 1"/>
                </svg>
              </Btn>
              <Sep />
              <CellColourPicker editor={e} />
              <Sep />
              <Btn onClick={() => e.chain().focus().deleteTable().run()} title="Delete table">
                <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" className="w-3.5 h-3.5">
                  <rect x="1" y="1" width="14" height="14" rx="1"/>
                  <line x1="1" y1="5" x2="15" y2="5"/><line x1="1" y1="9" x2="15" y2="9"/>
                  <line x1="5" y1="5" x2="5" y2="15"/><line x1="10" y1="5" x2="10" y2="15"/>
                  <line x1="4" y1="4" x2="12" y2="12" stroke="#ef4444"/><line x1="12" y1="4" x2="4" y2="12" stroke="#ef4444"/>
                </svg>
              </Btn>
            </>
          )}
          <button
            type="button"
            onMouseDown={ev => { ev.preventDefault(); formatAsMarkdown(e) }}
            title="Pasted Markdown showing as plain text (# headings, **bold**, | tables)? Format it: the selection, or the whole document if nothing is selected."
            className="ml-auto shrink-0 inline-flex items-center gap-1 h-7 px-2 rounded text-xs font-medium text-muted hover:text-primary hover:bg-gray-100 transition-colors select-none"
          >
            <span className="font-mono text-[11px]">M↓</span> Format Markdown
          </button>
        </div>
      )}

      <div className="relative flex-1 min-h-0 flex flex-col">
        {lost && (
          <div role="alert" className="shrink-0 px-4 py-1.5 bg-red-50 border-b border-red-200 text-xs text-red-700">
            {lostMessage(lost)}
          </div>
        )}
        {pictureStatus.busy && (
          <div role="status" className="shrink-0 px-4 py-1.5 bg-blue-50 border-b border-blue-200 text-xs text-blue-700">
            {pictureStatus.busy}
          </div>
        )}
        {pictureStatus.error && (
          <div role="alert" className="shrink-0 flex items-center px-4 py-1.5 bg-red-50 border-b border-red-200 text-xs text-red-700">
            <span className="flex-1">{pictureStatus.error}</span>
            <button type="button" onClick={() => setPictureStatus({ busy: null, error: null })} className="ml-2 underline">Dismiss</button>
          </div>
        )}
        <div ref={scrollRef} className={`flex-1 overflow-y-auto ${docWidth ? 'bg-gray-100' : 'bg-white'}`}>
          <style>{`
            .wysiwyg-root .ProseMirror {
              min-height: 100%;
              padding: 20px 24px 24px 44px;
              outline: none;
              font-size: 0.875rem;
              line-height: 1.7;
            }
            .wysiwyg-root .ProseMirror h1 { font-size: 1.25rem; font-weight: 700; margin: 1rem 0 0.5rem; }
            .wysiwyg-root .ProseMirror h2 { font-size: 1.1rem;  font-weight: 600; margin: 0.9rem 0 0.4rem; }
            .wysiwyg-root .ProseMirror h3 { font-size: 1rem;    font-weight: 600; margin: 0.75rem 0 0.35rem; }
            .wysiwyg-root .ProseMirror p  { margin-bottom: 0.75rem; }
            .wysiwyg-root .ProseMirror ul { list-style: disc;    padding-left: 1.5rem; margin-bottom: 0.75rem; }
            .wysiwyg-root .ProseMirror ol { list-style: decimal; padding-left: 1.5rem; margin-bottom: 0.75rem; }
            .wysiwyg-root .ProseMirror li { margin-bottom: 0.2rem; }
            .wysiwyg-root .ProseMirror blockquote { border-left: 3px solid #cbd5e1; padding-left: 1rem; color: #64748b; margin: 0.75rem 0; font-style: italic; }
            .wysiwyg-root .ProseMirror code { background: #f1f5f9; color: #0f766e; padding: 0.1em 0.3em; border-radius: 3px; font-size: 0.85em; font-family: monospace; }
            .wysiwyg-root .ProseMirror pre  { background: #f1f5f9; padding: 0.75rem; border-radius: 6px; overflow-x: auto; margin-bottom: 0.75rem; }
            .wysiwyg-root .ProseMirror pre code { background: none; padding: 0; color: inherit; }
            .wysiwyg-root .ProseMirror hr   { border: none; border-top: 1px solid #e2e8f0; margin: 1.25rem 0; }
            .wysiwyg-root .ProseMirror a    { color: #0f766e; text-decoration: underline; cursor: pointer; }
            .wysiwyg-root .ProseMirror table { border-collapse: collapse; width: 100%; margin-bottom: 0.75rem; font-size: 0.8125rem; }
            .wysiwyg-root .ProseMirror th   { background: #f8fafc; font-weight: 600; text-align: left; padding: 0.4rem 0.6rem; border: 1px solid #e2e8f0; }
            .wysiwyg-root .ProseMirror td   { padding: 0.4rem 0.6rem; border: 1px solid #e2e8f0; vertical-align: top; }
            .wysiwyg-root .doc-picture { display: inline-block; max-width: 100%; vertical-align: bottom; line-height: 0; }
            .wysiwyg-root .doc-picture img { display: block; max-width: 100%; height: auto; }
            .wysiwyg-root .doc-picture.ProseMirror-selectednode { outline: 2px solid #3b82f6; outline-offset: 2px; }
            .wysiwyg-root .doc-picture-missing { line-height: normal; }
            .wysiwyg-root .doc-picture-missing img { display: none; }
            .wysiwyg-root .doc-picture-missing::after { content: '[Picture: ' attr(data-error) ']'; color: #b91c1c; font-size: 12px; font-style: italic; }
            .wysiwyg-root .ProseMirror p.is-editor-empty:first-child::before {
              content: attr(data-placeholder);
              float: left; color: #94a3b8; pointer-events: none; height: 0;
            }
            .wysiwyg-root .ProseMirror .comment-anchor {
              background-color: rgba(250, 204, 21, 0.2);
              border-bottom: 2px solid rgba(234, 179, 8, 0.6);
              cursor: pointer;
            }
            .wysiwyg-root .ProseMirror .comment-pending {
              background-color: rgba(59, 130, 246, 0.22);
              border-bottom: 2px solid rgba(37, 99, 235, 0.75);
              border-radius: 2px;
            }
            ::highlight(line-target) { background-color: rgba(96, 165, 250, 0.35); }
            .wysiwyg-root .ProseMirror .note-highlight {
              background-color: rgba(253, 224, 71, 0.55);
              border-radius: 2px;
              cursor: pointer;
            }
            .wysiwyg-root .ProseMirror .note-highlight-focus {
              background-color: rgba(250, 204, 21, 0.8);
              box-shadow: 0 0 0 1px rgba(202, 138, 4, 0.8);
            }
            .wysiwyg-root .ProseMirror .comment-anchor-focus {
              background-color: rgba(250, 204, 21, 0.45);
              border-bottom-color: rgba(202, 138, 4, 0.9);
            }
          `}</style>
          <div
            className={`wysiwyg-root relative mx-auto bg-white ${docWidth ? 'min-h-full border-x border-gray-200' : 'h-full'}`}
            style={{ maxWidth: docWidth ?? undefined }}
          >
            <EditorContent editor={editor} className="h-full" />
          </div>
        </div>
        {resizable && <WidthHandles width={docWidth} onChange={setDocWidth} containerRef={scrollRef} />}
      </div>
      {selection && onCommentSelection && (
        <div
          style={{ position: 'fixed', left: Math.min(selection.left, window.innerWidth - 110 - (onHighlightSelection ? 90 : 0) - (onLinkSelection ? 100 : 0)), top: selection.top }}
          className="z-50 inline-flex items-center gap-1"
        >
          <button
            type="button"
            onMouseDown={ev => ev.preventDefault()}      // keeps the words selected
            onClick={() => { onCommentSelection(selection.anchor); setSelection(null) }}
            className="inline-flex items-center gap-1 text-xs font-medium px-2.5 py-1 rounded-md shadow-md bg-stone-700 text-white hover:bg-stone-800"
          >
            <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" strokeWidth="2" viewBox="0 0 24 24">
              <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
            </svg>
            Comment
          </button>
          {onHighlightSelection && (
            <button
              type="button"
              onMouseDown={ev => ev.preventDefault()}
              onClick={() => { onHighlightSelection(selection.anchor); setSelection(null); window.getSelection()?.removeAllRanges() }}
              title="Highlight these words: only you see your highlights"
              className="inline-flex items-center gap-1 text-xs font-medium px-2.5 py-1 rounded-md shadow-md bg-yellow-300 text-stone-800 hover:bg-yellow-400"
            >
              Highlight
            </button>
          )}
          {onLinkSelection && (
            <button
              type="button"
              onMouseDown={ev => ev.preventDefault()}
              onClick={() => { onLinkSelection(selection.anchor); setSelection(null) }}
              title="Copy a link to these words, to paste into another document"
              className="inline-flex items-center gap-1 text-xs font-medium px-2.5 py-1 rounded-md shadow-md bg-white text-stone-700 border border-stone-300 hover:bg-stone-50"
            >
              Copy link
            </button>
          )}
        </div>
      )}
    </div>
  )
}

