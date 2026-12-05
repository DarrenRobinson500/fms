import { useCallback, useEffect, useState } from 'react'
import { ErrorText, buttonCls, inputCls, linkButtonCls } from '../../../shared/AppShell'
import * as api from '../api'

// People: who can sign in, their names, access level, functions and where they work. A new person gets a
// first password they must change at first sign-in. People are deactivated, never deleted.
//
// Where they work (their scope) is a hard limit the server enforces: whole sites (and so every floor on
// them, new ones too) and single floors. With neither they work everywhere. Only an administrator changes
// their own.

function FunctionPicker({ functions, value, onChange, disabled }) {
  const toggle = (id) => onChange(value.includes(id) ? value.filter(v => v !== id) : [...value, id])
  return (
    <div className="flex flex-wrap gap-x-4 gap-y-1">
      {functions.filter(f => f.is_active || value.includes(f.id)).map(f => (
        <label key={f.id} className="flex items-center gap-1 text-sm text-primary">
          <input type="checkbox" checked={value.includes(f.id)} disabled={disabled} onChange={() => toggle(f.id)} />
          {f.name}
        </label>
      ))}
    </div>
  )
}

// Where a person works, in words: "Everywhere", or the sites and floors.
export function scopeLabel(person, sites) {
  const parts = []
  for (const site of sites) {
    if ((person.sites || []).includes(site.id)) parts.push(site.name)
    else {
      for (const f of site.floors) if ((person.floors || []).includes(f.id)) parts.push(`${site.name} / ${f.name}`)
    }
  }
  return parts.length ? parts.join(', ') : 'Everywhere'
}

function ScopePicker({ sites, value, onChange, disabled }) {
  const toggle = (key, id) => {
    const list = value[key] || []
    onChange({ ...value, [key]: list.includes(id) ? list.filter(v => v !== id) : [...list, id] })
  }
  return (
    <fieldset className="space-y-1 text-sm text-primary" disabled={disabled}>
      <legend className="text-xs text-muted">
        Works on: limits everything this person sees and does, whatever their functions or access level.
        None ticked: everywhere.
      </legend>
      {sites.map(site => {
        const whole = (value.sites || []).includes(site.id)
        return (
          <div key={site.id} className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <label className="flex items-center gap-1 font-medium">
              <input type="checkbox" checked={whole} onChange={() => toggle('sites', site.id)} />
              {site.name} (all floors)
            </label>
            {!whole && site.floors.map(f => (
              <label key={f.id} className="flex items-center gap-1">
                <input type="checkbox" aria-label={`${site.name} / ${f.name}`} checked={(value.floors || []).includes(f.id)}
                  onChange={() => toggle('floors', f.id)} />
                {f.name}
              </label>
            ))}
          </div>
        )
      })}
    </fieldset>
  )
}

// A whole site covers its floors, so its single floors are dropped when it is ticked.
const tidyScope = (values, sites) => {
  const whole = new Set(values.sites || [])
  const covered = new Set(sites.filter(s => whole.has(s.id)).flatMap(s => s.floors.map(f => f.id)))
  return { sites: [...whole], floors: (values.floors || []).filter(id => !covered.has(id)) }
}

function NewPerson({ functions, sites, onSaved }) {
  const empty = { email: '', first_name: '', last_name: '', password: '', functions: [], sites: [], floors: [] }
  const [values, setValues] = useState(empty)
  const [error, setError] = useState('')
  const set = (k) => (e) => setValues({ ...values, [k]: e.target.value })
  const submit = async (e) => {
    e.preventDefault()
    const res = await api.createPerson({ ...values, ...tidyScope(values, sites) })
    if (res.ok) {
      setValues(empty)
      setError('')
      onSaved()
    } else {
      setError(res.error)
    }
  }
  return (
    <form onSubmit={submit} className="bg-surface border border-border rounded-lg p-4 space-y-3">
      <h2 className="text-sm font-semibold text-primary">Add a person</h2>
      <div className="flex flex-wrap gap-2">
        <input aria-label="Email" placeholder="Email" type="email" required className={inputCls} value={values.email} onChange={set('email')} />
        <input aria-label="First name" placeholder="First name" className={inputCls} value={values.first_name} onChange={set('first_name')} />
        <input aria-label="Last name" placeholder="Last name" className={inputCls} value={values.last_name} onChange={set('last_name')} />
        <input aria-label="First password" placeholder="First password" type="password" required className={inputCls}
          value={values.password} onChange={set('password')} />
      </div>
      <FunctionPicker functions={functions} value={values.functions} onChange={v => setValues({ ...values, functions: v })} />
      <ScopePicker sites={sites} value={values} onChange={v => setValues({ ...values, ...v })} />
      <ErrorText error={error} />
      <button type="submit" className={buttonCls}>Add person</button>
      <p className="text-xs text-muted">They choose their own password when they first sign in.</p>
    </form>
  )
}

function PersonRow({ person, functions, roles, sites, me, onSaved }) {
  const [editing, setEditing] = useState(false)
  const [values, setValues] = useState(person)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const names = functions.filter(f => person.functions.includes(f.id)).map(f => f.name).join(', ')
  const self = person.id === me.id

  const save = async () => {
    const payload = { first_name: values.first_name, last_name: values.last_name, is_active: values.is_active }
    if (!self || me.is_admin) Object.assign(payload, { functions: values.functions, ...tidyScope(values, sites) })
    if (me.is_admin) payload.role = values.role
    const res = await api.updatePerson(person.id, payload)
    if (res.ok) {
      setEditing(false)
      setError('')
      onSaved()
    } else {
      setError(res.error)
    }
  }

  const resetPassword = async () => {
    const password = window.prompt(`A new password for ${person.email}. They must change it when they next sign in.`)
    if (!password) return
    const res = await api.setPassword(person.id, password)
    setNotice(res.ok ? 'Password set; their sign-ins have ended.' : '')
    setError(res.ok ? '' : res.error)
  }

  if (!editing) {
    return (
      <tr className={`border-t border-border align-top ${person.is_active ? '' : 'text-subtle'}`}>
        <td className="py-2">{person.email}</td>
        <td>{`${person.first_name} ${person.last_name}`.trim()}</td>
        <td>{roles[person.role] || person.role}</td>
        <td>{names || <span className="text-subtle">None</span>}</td>
        <td>{scopeLabel(person, sites)}</td>
        <td>{person.is_active ? 'Active' : 'Inactive'}{person.must_change_password && ' · new password'}</td>
        <td className="space-x-3 whitespace-nowrap">
          <button className={linkButtonCls} onClick={() => setEditing(true)}>Edit</button>
          <button className={linkButtonCls} onClick={resetPassword}>Set password</button>
          <ErrorText error={error} />
          {notice && <span className="text-xs text-muted">{notice}</span>}
        </td>
      </tr>
    )
  }
  const set = (k) => (e) => setValues({ ...values, [k]: e.target.value })
  return (
    <tr className="border-t border-border align-top">
      <td className="py-2">{person.email}</td>
      <td className="space-y-1">
        <input aria-label="First name" className={inputCls} value={values.first_name} onChange={set('first_name')} />
        <input aria-label="Last name" className={inputCls} value={values.last_name} onChange={set('last_name')} />
      </td>
      <td>
        <select aria-label="Access level" className={inputCls} value={values.role} onChange={set('role')} disabled={!me.is_admin}>
          {Object.entries(roles).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
      </td>
      <td>
        <FunctionPicker functions={functions} value={values.functions} disabled={self && !me.is_admin}
          onChange={v => setValues({ ...values, functions: v })} />
      </td>
      <td>
        <ScopePicker sites={sites} value={values} disabled={self && !me.is_admin}
          onChange={v => setValues({ ...values, ...v })} />
      </td>
      <td>
        <label className="flex items-center gap-1 text-sm">
          <input type="checkbox" checked={values.is_active} disabled={self}
            onChange={e => setValues({ ...values, is_active: e.target.checked })} /> Active
        </label>
      </td>
      <td className="space-x-3 whitespace-nowrap">
        <button className={linkButtonCls} onClick={save}>Save</button>
        <button className={linkButtonCls} onClick={() => { setValues(person); setEditing(false) }}>Cancel</button>
        <ErrorText error={error} />
      </td>
    </tr>
  )
}

export default function PeoplePage({ me }) {
  const [people, setPeople] = useState([])
  const [functions, setFunctions] = useState([])
  const [roles, setRoles] = useState({})
  const [sites, setSites] = useState([])
  const [error, setError] = useState('')

  const load = useCallback(async () => {
    const [p, f, r] = await Promise.all([api.getPeople(), api.getFunctions(), api.getRegistry()])
    if (!p.ok) return setError(p.error)
    setPeople(p.data)
    if (f.ok) setFunctions(f.data)
    if (r.ok) {
      setRoles(Object.fromEntries(r.data.roles.map(x => [x.key, x.label])))
      setSites(r.data.sites || [])
    }
  }, [])
  useEffect(() => { load() }, [load])

  return (
    <div className="space-y-4">
      <ErrorText error={error} />
      <NewPerson functions={functions} sites={sites} onSaved={load} />
      <table className="w-full bg-surface border border-border rounded-lg text-sm text-primary">
        <thead className="text-left text-muted">
          <tr><th className="p-2">Email</th><th>Name</th><th>Access</th><th>Functions</th>
            <th title="Limits everything the person sees and does, whatever their functions or access level">Works on</th><th>Status</th><th /></tr>
        </thead>
        <tbody>
          {people.map(p => <PersonRow key={p.id} person={p} functions={functions} roles={roles} sites={sites} me={me} onSaved={load} />)}
        </tbody>
      </table>
    </div>
  )
}
