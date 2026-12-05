import { useCallback, useState } from 'react'

// A width the user sets by dragging a Splitter, kept in localStorage under key so it holds between visits.
export function useWidth(key, initial, min, max) {
  const clamp = useCallback(w => Math.min(max, Math.max(min, Math.round(w))), [min, max])
  const [width, setWidthState] = useState(() => {
    const saved = Number(localStorage.getItem(key))
    return saved ? clamp(saved) : initial
  })
  const setWidth = useCallback((w) => {
    if (!Number.isFinite(w)) return
    const next = clamp(w)
    setWidthState(next)
    localStorage.setItem(key, String(next))
  }, [key, clamp])
  return [width, setWidth]
}

// A thin bar between two panels; dragging it (or the arrow keys, when it has focus) changes width by the
// distance moved. side says which way grows it: 'left' for a panel to the bar's left, 'right' for one to its right.
// Double-click puts it back to initial.
export function Splitter({ width, setWidth, side, initial, label }) {
  const sign = side === 'left' ? 1 : -1
  const onMouseDown = (e) => {
    e.preventDefault()
    const startX = e.clientX
    const startWidth = width
    const move = (ev) => setWidth(startWidth + sign * (ev.clientX - startX))
    const up = () => {
      window.removeEventListener('mousemove', move)
      window.removeEventListener('mouseup', up)
      document.body.style.cursor = ''
      document.body.style.userSelect = ''
    }
    window.addEventListener('mousemove', move)
    window.addEventListener('mouseup', up)
    document.body.style.cursor = 'col-resize'
    document.body.style.userSelect = 'none'
  }
  const onKeyDown = (e) => {
    const step = e.shiftKey ? 64 : 16
    if (e.key === 'ArrowLeft') setWidth(width - sign * step)
    else if (e.key === 'ArrowRight') setWidth(width + sign * step)
    else return
    e.preventDefault()
  }
  return (
    <div role="separator" aria-orientation="vertical" aria-label={label} aria-valuenow={width} tabIndex={0}
      title="Drag to resize; double-click to reset"
      onMouseDown={onMouseDown} onKeyDown={onKeyDown} onDoubleClick={() => setWidth(initial)}
      className="w-1.5 shrink-0 cursor-col-resize rounded bg-border/40 hover:bg-primary/50 focus:bg-primary/50 focus:outline-none" />
  )
}
