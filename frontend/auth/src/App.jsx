import { useState } from 'react'
import { OPERATOR_BASE, clearAuth, getToken, setAuth, withHandoff } from '../../shared/auth'

// Where a signed-in person goes: back to the page that sent them here (?next=), or the operator screen.
// Only addresses on this site, or the local dev servers, are followed, so a link can't send a token away.
function destination() {
  const next = new URLSearchParams(window.location.search).get('next')
  if (next) {
    try {
      const url = new URL(next, window.location.origin)
      const local = /^(localhost|127\.0\.0\.1)$/.test(url.hostname)
      if (url.origin === window.location.origin || (import.meta.env.DEV && local)) return url.toString()
    } catch { /* not a URL: ignore it */ }
  }
  return OPERATOR_BASE
}


export default function App() {
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  // Sent here to sign out (?logout=true), or because a sign-in ended: forget the old token.
  if (new URLSearchParams(window.location.search).get('logout') && getToken()) clearAuth()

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
        window.location.assign(withHandoff(destination()))
      } else {
        setError(data.detail || data.non_field_errors?.[0] || 'Something went wrong.')
      }
    } catch {
      setError('Network error. Is the server running?')
    } finally {
      setLoading(false)
    }
  }

  const inputCls = 'w-full border border-border rounded px-3 py-2 text-sm text-primary bg-surface focus:outline-none focus:ring-2 focus:ring-accent focus:border-transparent'

  return (
    <div className="min-h-screen bg-background flex items-center justify-center">
      <div className="bg-surface border border-border border-t-4 border-t-accent rounded-lg shadow-sm w-full max-w-sm p-8">
        <div className="mb-6 text-center">
          <h1 className="text-xl font-semibold text-primary">Fleet</h1>
          <p className="text-sm text-muted mt-1">Sign in to the fleet management system</p>
        </div>
        <form onSubmit={submit} className="space-y-4">
          <div>
            <label htmlFor="email" className="block text-sm font-medium text-primary mb-1">Email</label>
            <input id="email" type="email" autoComplete="username" required value={email}
              onChange={e => setEmail(e.target.value)} className={inputCls} />
          </div>
          <div>
            <label htmlFor="password" className="block text-sm font-medium text-primary mb-1">Password</label>
            <input id="password" type="password" autoComplete="current-password" required value={password}
              onChange={e => setPassword(e.target.value)} className={inputCls} />
          </div>
          {error && <p role="alert" className="text-sm text-danger">{error}</p>}
          <button type="submit" disabled={loading}
            className="w-full bg-primary text-white rounded py-2 text-sm font-medium hover:opacity-90 disabled:opacity-50">
            {loading ? 'Signing in…' : 'Sign in'}
          </button>
        </form>
      </div>
    </div>
  )
}
