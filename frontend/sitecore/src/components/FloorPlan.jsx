import { useEffect, useRef, useState } from 'react'
import { ErrorText, buttonCls, fileInputCls, inputCls, linkButtonCls } from '../../../shared/AppShell'
import { apiFetch } from '../../../shared/auth'
import * as api from '../api'
import { isAligned, placed, toMetres } from '../plan'

// A picture of the floor (an architect's plan) behind its stations, route graph and zones. A plan has no scale
// of its own, so someone says how wide or how high it is. Only people see it: robots have their own scanned map.

// An image that needs the sign-in token: fetched, and shown from a blob. url: none for no image.
export function useImage(url) {
  const [src, setSrc] = useState(null)
  useEffect(() => {
    setSrc(null)
    if (!url) return
    let blob = null
    let live = true
    apiFetch(url).then(async (res) => {
      if (!res?.ok || typeof URL.createObjectURL !== 'function') return
      const data = await res.blob()
      if (!live) return
      blob = URL.createObjectURL(data)
      setSrc(blob)
    })
    return () => {
      live = false
      if (blob) URL.revokeObjectURL(blob)
    }
  }, [url])
  return src
}

// The floor's plan, null if it has none: [plan, setPlan].
export function usePlan(floorId) {
  const [plan, setPlan] = useState(null)
  useEffect(() => {
    setPlan(null)
    if (!floorId) return
    let live = true
    api.getPlan(floorId).then(res => { if (live && res.ok) setPlan(res.data?.plan || null) })
    return () => { live = false }
  }, [floorId])
  return [plan, setPlan]
}

export function PlanControls({ floorId, plan, onPlan, onSize, canEdit }) {
  const [error, setError] = useState('')
  const [removing, setRemoving] = useState(false)
  useEffect(() => { setError(''); setRemoving(false) }, [floorId])
  const done = (res) => {
    setError(res.ok ? '' : res.error)
    return res.ok
  }
  const upload = async (e) => {
    const input = e.target
    const file = input.files?.[0]
    if (!file) return
    const res = await api.putPlan(floorId, file)
    input.value = ''
    if (!done(res)) return
    onPlan(res.data.plan)
    if (!isAligned(res.data.plan)) onSize()
  }
  const remove = async () => {
    if (!done(await api.deletePlan(floorId))) return
    setRemoving(false)
    onPlan(null)
  }
  return (
    <div className="space-y-2 text-sm text-muted">
      {plan ? (
        <p>{plan.name || 'A picture'}{isAligned(plan) ? ' is shown behind the map.' : ' needs its size before it is shown.'}</p>
      ) : (
        <p>{canEdit ? 'Add a picture of the floor (PNG or JPEG) to show the stations and nodes on.' : 'This floor has no plan.'}</p>
      )}
      {canEdit && (
        <>
          <label className="flex items-center gap-2"><span className="shrink-0">{plan ? 'Replace it' : 'Picture'}</span>
            <input aria-label="Floor plan picture" type="file" accept="image/*" className={`${fileInputCls} min-w-0 flex-1`} onChange={upload} /></label>
          {plan && (
            <div className="flex gap-3 items-center">
              <button className={buttonCls} onClick={onSize}>{isAligned(plan) ? 'Change its size' : 'Set its size'}</button>
              {removing ? (
                <>
                  <button className={`${linkButtonCls} text-danger`} onClick={remove}>Remove the plan</button>
                  <button className={linkButtonCls} onClick={() => setRemoving(false)}>Keep it</button>
                </>
              ) : <button className={linkButtonCls} onClick={() => setRemoving(true)}>Remove</button>}
            </div>
          )}
        </>
      )}
      <ErrorText error={error} />
    </div>
  )
}

// One button that asks for the picture and stores it, for a floor with none yet.
export function AddPlanButton({ floorId, onPlan }) {
  const [error, setError] = useState('')
  const input = useRef(null)
  const upload = async (e) => {
    const file = e.target.files?.[0]
    if (!file) return
    const res = await api.putPlan(floorId, file)
    if (!res.ok) {
      if (input.current) input.current.value = ''   // so the same file can be chosen again
      return setError(res.error)
    }
    onPlan(res.data.plan)
  }
  return (
    <>
      <input ref={input} aria-label="Floor image" type="file" accept="image/*" className="hidden" onChange={upload} />
      <button className={buttonCls} onClick={() => input.current.click()}>Add floor image</button>
      <ErrorText error={error} />
    </>
  )
}

const number = (v) => (String(v).trim() === '' ? NaN : Number(v))
const shown = (v) => (Number.isFinite(v) ? String(Number(v.toFixed(2))) : '')

// How big the picture is: its width or its height is typed, and the other follows from its shape, so it is never
// stretched or turned. origin: where its bottom-left corner goes unless it has a place already. preview(plan):
// draws it with the floor's stations and route graph, as it would be saved.
export function PlanSize({ floorId, plan, origin, preview, onSaved, onCancel }) {
  const src = useImage(api.planImageUrl(floorId, plan.sha256))
  const [scale, setScale] = useState(isAligned(plan) ? plan.m_per_px : NaN)
  const [typing, setTyping] = useState({ side: null, text: '' })   // the box being typed in shows what is typed
  const [corner, setCorner] = useState(() => {
    const at = isAligned(plan) ? toMetres(plan, 0, plan.height_px) : origin
    return { x: shown(at.x), y: shown(at.y) }
  })
  const [error, setError] = useState('')

  const pixels = { Width: plan.width_px, Height: plan.height_px }
  const type = (side, text) => {
    setTyping({ side, text })
    setScale(number(text) / pixels[side])
  }
  const valid = scale > 0 && Number.isFinite(scale) && Number.isFinite(number(corner.x)) && Number.isFinite(number(corner.y))
  const alignment = valid ? placed(plan, scale, number(corner.x), number(corner.y)) : null
  const save = async (e) => {
    e.preventDefault()
    const res = await api.alignPlan(floorId, alignment)
    if (!res.ok) return setError(res.error)
    onSaved(res.data.plan)
  }
  const box = `${inputCls} w-24`
  return (
    <form onSubmit={save} aria-label="Floor image size" className="space-y-3 text-sm text-muted">
      <p>Enter the width or the height of the whole picture, edge to edge. The other is worked out.</p>
      <div className="flex flex-wrap items-end gap-3">
        {Object.keys(pixels).map(side => (
          <label key={side} className="flex flex-col gap-1 text-xs">{side} (m)
            <input type="number" step="any" min="0" className={box} autoFocus={side === 'Width'} onChange={e => type(side, e.target.value)}
              value={typing.side === side ? typing.text : shown(pixels[side] * scale)} /></label>
        ))}
        <button type="submit" className={buttonCls} disabled={!valid}>Save</button>
        <button type="button" className={`${linkButtonCls} py-1.5`} onClick={onCancel}>Cancel</button>
      </div>
      <div className="flex flex-wrap items-center gap-2 text-xs">
        Bottom-left corner at
        {['x', 'y'].map(k => (
          <label key={k} className="flex items-center gap-1">{k} (m)
            <input aria-label={`Corner ${k} (m)`} type="number" step="any" className={`${inputCls} w-20`} value={corner[k]}
              onChange={e => setCorner(c => ({ ...c, [k]: e.target.value }))} /></label>
        ))}
        <span>Change these only if the stations are not in the right place on the picture.</span>
      </div>
      <ErrorText error={error} />
      {alignment ? preview({ ...plan, ...alignment })
        : src && <img src={src} alt="The floor" className="max-w-full max-h-[32rem] border border-border rounded" />}
    </form>
  )
}
