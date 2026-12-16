import { useEffect, useRef, useState } from 'react'
import * as api from './api'
import { changeGraph, readGraph } from './graphText'

const CHECK_AFTER_MS = 600

// The text of a draft's route graph and zones, as YAML, with what the server's checks found in it. Typing in the
// editor and drawing on the map both change it. onTyped(graph) gives the preview what the text says.
export function useGraphText(version, onTyped, onSaved) {
  const [saved, setSaved] = useState('')
  const [text, setText] = useState('')
  const [checked, setChecked] = useState(null)
  const [reason, setReason] = useState('')
  const [error, setError] = useState('')
  const [ready, setReady] = useState(false)    // the text has been read: changes before that would be lost
  const [history, setHistory] = useState([])   // { text, from }: before each change made by drawing
  const latest = useRef('')   // the text now, for changes made faster than the page is drawn
  const timer = useRef(null)
  const seq = useRef(0)
  const id = version?.id

  const put = (yaml) => {
    latest.current = yaml
    setText(yaml)
  }
  useEffect(() => {
    let live = true
    seq.current += 1
    put('')
    setReady(false)
    setSaved('')
    setChecked(null)
    setError('')
    setHistory([])
    if (!id) return
    api.getGraphYaml(id).then(res => {
      if (!live || !res.ok) return
      setSaved(res.data.yaml)
      put(res.data.yaml)
      setReady(true)
    })
    return () => { live = false; clearTimeout(timer.current) }
  }, [id])   // not again after a save: what is drawn meanwhile would be lost

  const check = async (yaml) => {
    const n = ++seq.current
    const res = await api.checkGraphYaml(id, yaml)
    if (n !== seq.current || !res.ok) return
    setChecked(res.data)
    onTyped(res.data.graph)
  }
  const type = (yaml) => {
    if (yaml === latest.current) return
    put(yaml)
    setHistory([])   // the editor's own undo covers typing
    clearTimeout(timer.current)
    timer.current = setTimeout(() => check(yaml), CHECK_AFTER_MS)
  }
  const show = (yaml) => {
    clearTimeout(timer.current)
    put(yaml)
    onTyped(readGraph(yaml, checked?.graph?.zones || version.zones))
    check(yaml)
  }
  // from: kept with the change, and given back by the undo of it (where the drawing was up to).
  const apply = (change, from = null) => {
    const before = latest.current
    const after = changeGraph(before, change)
    if (after == null) return false
    setHistory(all => [...all, { text: before, from }])
    show(after)
    return true
  }
  const undo = () => {
    if (!history.length) return null
    const { text: before, from } = history[history.length - 1]
    show(before)
    setHistory(all => all.slice(0, -1))
    return from
  }
  const save = async () => {
    clearTimeout(timer.current)
    const res = await api.putGraphYaml(id, text, reason)
    if (!res.ok) {
      setError(res.error)
      if (res.body?.errors) setChecked({ errors: res.body.errors, warnings: [], graph: checked?.graph })
      return
    }
    setError('')
    setReason('')
    setSaved(text)
    onSaved()
  }

  const errors = checked?.errors || []
  const changed = text !== saved
  // Leaving the site with a drawing not saved: the browser asks first.
  useEffect(() => {
    if (!changed) return
    const ask = (e) => e.preventDefault()
    window.addEventListener('beforeunload', ask)
    return () => window.removeEventListener('beforeunload', ask)
  }, [changed])
  return { ready, text, type, apply, undo, canUndo: history.length > 0, save, canSave: changed && !errors.length, changed, errors,
    reason, setReason, error, setError }
}
