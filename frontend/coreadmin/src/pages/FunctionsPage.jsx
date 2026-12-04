import { useCallback, useEffect, useState } from 'react'
import { ErrorText, buttonCls, inputCls, linkButtonCls } from '../../../shared/AppShell'
import * as api from '../api'

// Functions and their authority: which apps each opens and what it may change, as blue's Authority page.
// Anyone here may rename or describe a function; only an administrator may change what it may do.

function toggle(list, key) {
  return list.includes(key) ? list.filter(k => k !== key) : [...list, key]
}

function FunctionCard({ fn, registry, isAdmin, onSaved }) {
  const [values, setValues] = useState(fn)
  const [error, setError] = useState('')
  const [saved, setSaved] = useState(false)
  const dirty = JSON.stringify(values) !== JSON.stringify(fn)

  const save = async () => {
    const payload = { name: values.name, description: values.description, is_active: values.is_active }
    if (isAdmin) Object.assign(payload, { app_access: values.app_access, capabilities: values.capabilities })
    const res = await api.updateFunction(fn.id, payload)
    setError(res.ok ? '' : res.error)
    setSaved(res.ok)
    if (res.ok) onSaved()
  }

  return (
    <div className="bg-surface border border-border rounded-lg p-4 space-y-3">
      <div className="flex items-center gap-3">
        <input aria-label={`Name of ${fn.code}`} className={`${inputCls} font-medium`} value={values.name}
          onChange={e => setValues({ ...values, name: e.target.value })} />
        <span className="text-xs text-muted">{fn.code} · {fn.holders} {fn.holders === 1 ? 'person' : 'people'}</span>
        <label className="flex items-center gap-1 text-sm text-muted ml-auto">
          <input type="checkbox" checked={values.is_active} onChange={e => setValues({ ...values, is_active: e.target.checked })} />
          Active
        </label>
      </div>
      <textarea aria-label={`Description of ${fn.code}`} className={`${inputCls} w-full`} rows={2} value={values.description}
        onChange={e => setValues({ ...values, description: e.target.value })} />
      <div className="grid grid-cols-2 gap-4 text-sm">
        <fieldset>
          <legend className="text-muted mb-1">Opens</legend>
          {registry.apps.map(a => (
            <label key={a.key} className="flex items-center gap-1 text-primary">
              <input type="checkbox" disabled={!isAdmin} checked={values.app_access.includes(a.key)}
                onChange={() => setValues({ ...values, app_access: toggle(values.app_access, a.key) })} />
              {a.label}
            </label>
          ))}
        </fieldset>
        <fieldset>
          <legend className="text-muted mb-1">May change</legend>
          {registry.capabilities.map(c => (
            <label key={c.key} className="flex items-center gap-1 text-primary">
              <input type="checkbox" disabled={!isAdmin} checked={values.capabilities.includes(c.key)}
                onChange={() => setValues({ ...values, capabilities: toggle(values.capabilities, c.key) })} />
              {c.label}
            </label>
          ))}
        </fieldset>
      </div>
      <div className="flex items-center gap-3">
        <button className={buttonCls} disabled={!dirty} onClick={save}>Save</button>
        {dirty && <button className={linkButtonCls} onClick={() => setValues(fn)}>Undo changes</button>}
        {saved && !dirty && <span className="text-xs text-muted">Saved.</span>}
        <ErrorText error={error} />
      </div>
    </div>
  )
}

export default function FunctionsPage({ me }) {
  const [functions, setFunctions] = useState([])
  const [registry, setRegistry] = useState(null)
  const [error, setError] = useState('')
  const [adding, setAdding] = useState({ code: '', name: '' })

  const load = useCallback(async () => {
    const [f, r] = await Promise.all([api.getFunctions(), api.getRegistry()])
    if (!f.ok) return setError(f.error)
    setFunctions(f.data)
    if (r.ok) setRegistry(r.data)
  }, [])
  useEffect(() => { load() }, [load])

  const add = async (e) => {
    e.preventDefault()
    const res = await api.createFunction(adding)
    setError(res.ok ? '' : res.error)
    if (res.ok) {
      setAdding({ code: '', name: '' })
      load()
    }
  }

  if (!registry) return <ErrorText error={error} />
  return (
    <div className="space-y-4 max-w-3xl">
      {!me.is_admin && <p className="text-sm text-muted">Only an administrator can change what a function opens or may change.</p>}
      <ErrorText error={error} />
      {functions.map(fn => <FunctionCard key={`${fn.id}-${JSON.stringify(fn)}`} fn={fn} registry={registry} isAdmin={me.is_admin} onSaved={load} />)}
      <form onSubmit={add} className="flex gap-2 items-center">
        <input aria-label="New function code" placeholder="Code" required className={inputCls} value={adding.code}
          onChange={e => setAdding({ ...adding, code: e.target.value })} />
        <input aria-label="New function name" placeholder="Name" required className={inputCls} value={adding.name}
          onChange={e => setAdding({ ...adding, name: e.target.value })} />
        <button type="submit" className={buttonCls}>Add function</button>
      </form>
    </div>
  )
}
