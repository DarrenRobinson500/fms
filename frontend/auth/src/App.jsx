import { useState } from 'react'
import { clearAuth, getToken, getUser, setAuth, takeHandoff, withHandoff } from '../../shared/auth'
import Overview from './Overview'

// Coming back from another app (development: each has its own port), the sign-in arrives in the address.
takeHandoff()

// Where a signed-in person goes: back to the page that sent them here (?next=), else nowhere: they stay
// here, on the overview of the whole system. Only addresses on this site, or the local dev servers, are
// followed, so a link can't send a token away.
function destination() {
  const next = new URLSearchParams(window.location.search).get('next')
  if (next) {
    try {
      const url = new URL(next, window.location.origin)
      const local = /^(localhost|127\.0\.0\.1)$/.test(url.hostname)
      if (url.origin === window.location.origin || (import.meta.env.DEV && local)) return url.toString()
    } catch { /* not a URL: ignore it */ }
  }
  return null
}

const inputCls = 'w-full border border-border rounded px-3 py-2 text-sm text-primary bg-surface focus:outline-none focus:ring-2 focus:ring-accent focus:border-transparent'
const buttonCls = 'w-full bg-primary text-white rounded py-2 text-sm font-medium hover:opacity-90 disabled:opacity-50'

function Card({ subtitle, children }) {
  return (
    <div className="min-h-screen bg-background flex items-center justify-center">
      <div className="bg-surface border border-border border-t-4 border-t-accent rounded-lg shadow-sm w-full max-w-sm p-8">
        <div className="mb-6 text-center">
          <h1 className="text-xl font-semibold text-primary">Fleet</h1>
          <p className="text-sm text-muted mt-1">{subtitle}</p>
        </div>
        {children}
      </div>
    </div>
  )
}

function Field({ id, label, ...props }) {
  return (
    <div>
      <label htmlFor={id} className="block text-sm font-medium text-primary mb-1">{label}</label>
      <input id={id} required className={inputCls} {...props} />
    </div>
  )
}

// A password someone else set must be replaced before anything else (the server refuses the rest).
function ChoosePassword({ onDone }) {
  const [password, setPassword] = useState('')
  const [again, setAgain] = useState('')
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)

  const submit = async (e) => {
    e.preventDefault()
    if (password !== again) {
      setError('The two passwords are different.')
      return
    }
    setError('')
    setSaving(true)
    try {
      const res = await fetch('/api/auth/change-password/', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Token ${getToken()}` },
        body: JSON.stringify({ new_password: password }),
      })
      const data = await res.json()
      if (res.ok) onDone(data.user)
      else setError(data.new_password?.join(' ') || data.detail || 'Something went wrong.')
    } catch {
      setError('Network error. Is the server running?')
    } finally {
      setSaving(false)
    }
  }

  return (
    <Card subtitle="Choose your own password to carry on">
      <form onSubmit={submit} className="space-y-4">
        <Field id="new" label="New password" type="password" autoComplete="new-password" value={password}
          onChange={e => setPassword(e.target.value)} />
        <Field id="again" label="New password again" type="password" autoComplete="new-password" value={again}
          onChange={e => setAgain(e.target.value)} />
        {error && <p role="alert" className="text-sm text-danger">{error}</p>}
        <button type="submit" disabled={saving} className={buttonCls}>{saving ? 'Saving…' : 'Save and carry on'}</button>
      </form>
    </Card>
  )
}

export default function App() {
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [mustChange, setMustChange] = useState(false)
  // Who is signed in and shown the overview; null shows the sign-in form.
  const [home, setHome] = useState(() => {
    const params = new URLSearchParams(window.location.search)
    if (params.get('logout') || params.get('next')) return null
    const user = getUser()
    return getToken() && user && !user.must_change_password ? user : null
  })

  // Sent here to sign out (?logout=true), or because a sign-in ended: forget the old token.
  if (new URLSearchParams(window.location.search).get('logout') && getToken()) clearAuth()

  const carryOn = (user) => {
    setAuth(getToken(), user)
    const next = destination()
    if (next) window.location.assign(withHandoff(next))
    else {
      setMustChange(false)
      setHome(user)
    }
  }

  const submit = async (e) => {
    e.preventDefault()
    setError('')
    setLoading(true)
    try {
      const res = await fetch('/api/auth/login/', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email: email.trim().toLowerCase(), password }),
      })
      const data = await res.json()
      if (res.ok) {
        setAuth(data.token, data.user)
        if (data.user.must_change_password) setMustChange(true)
        else carryOn(data.user)
      } else {
        setError(data.detail || data.non_field_errors?.[0] || 'Something went wrong.')
      }
    } catch {
      setError('Network error. Is the server running?')
    } finally {
      setLoading(false)
    }
  }

  if (home) return <Overview user={home} onSignedOut={() => setHome(null)} />
  if (mustChange) return <ChoosePassword onDone={user => carryOn(user || getUser())} />

  return (
    <Card subtitle="Sign in to the fleet management system">
      <form onSubmit={submit} className="space-y-4">
        <Field id="email" label="Email" type="email" autoComplete="username" value={email}
          onChange={e => setEmail(e.target.value)} />
        <Field id="password" label="Password" type="password" autoComplete="current-password" value={password}
          onChange={e => setPassword(e.target.value)} />
        {error && <p role="alert" className="text-sm text-danger">{error}</p>}
        <button type="submit" disabled={loading} className={buttonCls}>{loading ? 'Signing in…' : 'Sign in'}</button>
      </form>
    </Card>
  )
}
