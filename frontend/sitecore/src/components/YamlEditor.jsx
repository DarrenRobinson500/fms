import Editor from '@monaco-editor/react'
import { useEffect, useRef, useState } from 'react'
import { setSchema } from './monacoSetup'

// A YAML editor (Monaco, as in blue's admin) that underlines problems on their lines. problems:
// [{ message, line, level: 'error' | 'warning' }]; a problem with no line is listed by the page but not marked.
// goTo: { line, at } moves the cursor to a line (at makes each request new). path keeps one document's undo
// history apart from another's; it is a file-like name (scenario/smoke.yaml). schema: a JSON schema for
// suggestions and hover help (monaco-yaml). links: [{ line, start, end, kind, key, title }] (columns from 1, end
// exclusive) are underlined in the text and followed by a plain click (Monaco's own links need Ctrl+click);
// onLink(kind, key) is called when one is followed. suggestWhen(lineText, column): whether the list of choices
// opens by itself where the cursor is (ctrl+space opens it anywhere): on clicking there, or on typing there with
// nothing chosen yet, so a choice once taken does not open the list again.
export default function YamlEditor({ value, onChange, readOnly = false, problems = [], goTo, path, schema, links = [], onLink,
  suggestWhen }) {
  const editorRef = useRef(null)
  const monacoRef = useRef(null)
  const linksRef = useRef(links)
  const onLinkRef = useRef(onLink)
  const suggestRef = useRef(suggestWhen)
  linksRef.current = links
  onLinkRef.current = onLink
  suggestRef.current = readOnly ? null : suggestWhen
  const disposables = useRef([])
  useEffect(() => () => disposables.current.forEach(d => d.dispose()), [])
  const linkMarks = useRef(null)

  const mark = () => {
    const editor = editorRef.current
    const monaco = monacoRef.current
    const model = editor?.getModel()
    if (!model || !monaco) return
    monaco.editor.setModelMarkers(model, 'fms', problems.filter(p => p.line).map(p => ({
      startLineNumber: p.line, endLineNumber: p.line, startColumn: 1,
      endColumn: model.getLineMaxColumn(Math.min(p.line, model.getLineCount())),
      message: p.message,
      severity: p.level === 'warning' ? monaco.MarkerSeverity.Warning : monaco.MarkerSeverity.Error,
    })))
  }
  useEffect(mark, [problems])
  const [ready, setReady] = useState(false)
  useEffect(() => {
    const uri = ready && editorRef.current?.getModel()?.uri.toString()
    if (!uri) return undefined
    setSchema(uri, schema)
    return () => setSchema(uri, null)
  }, [schema, ready, path])
  useEffect(() => {
    const monaco = monacoRef.current
    if (!ready || !linkMarks.current) return
    linkMarks.current.set(links.map(l => ({
      range: new monaco.Range(l.line, l.start, l.line, l.end),
      options: { inlineClassName: 'fms-part-link', hoverMessage: { value: l.title } },
    })))
  }, [links, ready, value])
  useEffect(() => {
    const editor = editorRef.current
    if (!editor || !goTo?.line) return
    editor.revealLineInCenter(goTo.line)
    editor.setPosition({ lineNumber: goTo.line, column: 1 })
    editor.focus()
  }, [goTo])

  return (
    <Editor
      height="100%"
      language="yaml"
      theme="vs-dark"
      path={path}
      value={value}
      onChange={v => onChange?.(v ?? '')}
      onMount={(editor, monaco) => {
        editorRef.current = editor
        monacoRef.current = monaco
        mark()
        setReady(true)
        disposables.current.push(editor.onDidChangeCursorPosition((e) => {
          if (!suggestRef.current || !editor.hasTextFocus()) return
          const { lineNumber, column } = e.position
          const line = editor.getModel()?.getLineContent(lineNumber) || ''
          if (!suggestRef.current(line, column)) return
          const empty = /(:\s*|\[\s*|,\s*)$/.test(line.slice(0, column - 1)) && !line.slice(column - 1).trim()
          if (e.source === 'mouse' || empty) editor.trigger('fms', 'editor.action.triggerSuggest', {})
        }))
        // Names of other parts: underlined, and a plain left click on one opens it.
        linkMarks.current = editor.createDecorationsCollection([])
        disposables.current.push(editor.onMouseDown((e) => {
          const at = e.target.position
          const { browserEvent } = e.event
          if (!at || !onLinkRef.current || browserEvent.button !== 0 || e.event.ctrlKey || e.event.metaKey
              || e.event.shiftKey || e.event.altKey) return
          if (e.target.type !== monaco.editor.MouseTargetType.CONTENT_TEXT) return
          const link = linksRef.current.find(l => l.line === at.lineNumber && at.column >= l.start && at.column < l.end)
          if (!link) return
          browserEvent.preventDefault()
          onLinkRef.current(link.kind, link.key)
        }))
      }}
      options={{ minimap: { enabled: false }, fontSize: 13, tabSize: 2, wordWrap: 'on', scrollBeyondLastLine: false,
        automaticLayout: true, readOnly, renderValidationDecorations: 'on',
        quickSuggestions: { other: true, comments: false, strings: true } }}
    />
  )
}
