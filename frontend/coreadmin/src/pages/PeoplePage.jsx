import { useCallback, useEffect, useState } from 'react'
import { ErrorText, buttonCls, inputCls, linkButtonCls } from '../../../shared/AppShell'
import * as api from '../api'

// People: who can sign in, their names, access level and functions. A new person gets a first password
// they must change at first sign-in. People are deactivated, never deleted.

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

function NewPerson({ functions, onSaved }) {
  const empty = { email: '', first_name: '', last_name: '', password: '', functions: [] }
  const [values, setValues] = useState(empty)
  const [error, setError] = useState('')
  const set = (k) => (e) => setValues({ ...values, [k]: e.target.value })
  const submit = async (e) => {
    e.preventDefault()
    const res = await api.createPerson(values)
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
      <ErrorText error={error} />
      <button type="submit" className={buttonCls}>Add person</button>
      <p className="text-xs text-muted">They choose their own password when they first sign in.</p>
    </form>
  )
}

function PersonRow({ person, functions, roles, me, onSaved }) {
  const [editing, setEditing] = useState(false)
  const [values, setValues] = useState(person)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const names = functions.filter(f => person.functions.includes(f.id)).map(f => f.name).join(', ')
  const self = person.id === me.id

  const save = async () => {
    const payload = { first_name: values.first_name, last_name: values.last_name, is_active: values.is_active }
    if (!self || me.is_admin) payload.functions = values.functions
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
  const [error, setError] = useState('')

  const load = useCallback(async () => {
    const [p, f, r] = await Promise.all([api.getPeople(), api.getFunctions(), api.getRegistry()])
    if (!p.ok) return setError(p.error)
    setPeople(p.data)
    if (f.ok) setFunctions(f.data)
    if (r.ok) setRoles(Object.fromEntries(r.data.roles.map(x => [x.key, x.label])))
  }, [])
  useEffect(() => { load() }, [load])

  return (
    <div className="space-y-4">
      <ErrorText error={error} />
      <NewPerson functions={functions} onSaved={load} />
      <table className="w-full bg-surface border border-border rounded-lg text-sm text-primary">
        <thead className="text-left text-muted">
          <tr><th className="p-2">Email</th><th>Name</th><th>Access</th><th>Functions</th><th>Status</th><th /></tr>
        </thead>
        <tbody>
          {people.map(p => <PersonRow key={p.id} person={p} functions={functions} roles={roles} me={me} onSaved={load} />)}
        </tbody>
      </table>
    </div>
  )
}
