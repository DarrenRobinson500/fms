// The frame every signed-in FMS app shares: a header with the app's name, links to the person's other apps,
// who is signed in and Sign out. `useMe` loads who is signed in from the server (a 401 goes back to sign in).
// Each app's vite.config dedupes react, so this file outside the app uses the app's own React.
import { useEffect, useState } from 'react'
import { APPS, AUTH_BASE, appsFor, clearAuth, getToken, request, signInAgain, takeHandoff, withHandoff } from './auth'

export function useMe() {
  const [state, setState] = useState({ user: null, error: '' })
  useEffect(() => {
    takeHandoff()
    if (!getToken()) {
      signInAgain()
      return
    }
    request('/api/auth/me/').then(res => setState(res.ok ? { user: res.data, error: '' } : { user: null, error: res.error }))
  }, [])
  return state
}

export default function AppShell({ app, user, nav, children }) {
  const signOut = async () => {
    await request('/api/auth/logout/', { method: 'POST' })
    clearAuth()
    window.location.assign(AUTH_BASE + '?logout=true')
  }
  const others = appsFor(user).filter(a => a.key !== app)
  // Framed in another FMS page (Site setup's Simulation, Run): the page alone, as that page has the header.
  if (typeof window !== 'undefined' && window.self !== window.top) {
    return <div className="min-h-screen bg-background"><main className="p-2">{children}</main></div>
  }
  return (
    <div className="min-h-screen bg-background flex flex-col">
      <header className="bg-surface border-b border-border px-6 py-3 flex items-center justify-between gap-6">
        <div className="flex items-center gap-6">
          <h1 className="text-lg font-semibold text-primary whitespace-nowrap">
            <a href={withHandoff(AUTH_BASE)} className="hover:underline" title="The overview of the whole system">Fleet</a> · {appLabel(app)}
          </h1>
          {nav}
        </div>
        <div className="flex items-center gap-4 text-sm">
          <a href={withHandoff(AUTH_BASE)} className="flex items-center gap-1 text-muted hover:text-primary"
            title="The overview of the whole system">
            <svg aria-hidden="true" width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor"
              strokeWidth="1.6" strokeLinejoin="round"><path d="M2 7.5 8 2.5l6 5M3.5 6.5V13.5h3.5v-4h2v4h3.5V6.5" /></svg>
            Home
          </a>
          {others.map(a => (
            <a key={a.key} href={withHandoff(a.href)} className="text-muted hover:text-primary">{a.label}</a>
          ))}
          <span className="text-muted" data-testid="who">{user.display_name}</span>
          <button onClick={signOut} className="text-primary hover:underline">Sign out</button>
        </div>
      </header>
      <main className="flex-1 p-6">{children}</main>
    </div>
  )
}

function appLabel(key) {
  return APPS.find(a => a.key === key)?.label || key
}

// Shown in place of an app to someone whose functions don't include it.
export function NoAccess({ app }) {
  return (
    <p role="alert" className="p-6 text-muted">
      Your functions don't include {appLabel(app)}. Ask whoever manages people to add it.
    </p>
  )
}

// Small shared pieces, styled as blue's forms are.
export const inputCls = 'border border-border rounded px-2 py-1 text-sm text-primary bg-surface focus:outline-none focus:ring-2 focus:ring-accent'
export const buttonCls = 'bg-primary text-white rounded px-3 py-1.5 text-sm font-medium hover:opacity-90 disabled:opacity-50'
// A file input whose Choose File button looks like buttonCls.
export const fileInputCls = 'text-sm text-muted file:mr-2 file:border-0 file:bg-primary file:text-white file:rounded file:px-3 file:py-1.5 file:text-sm file:font-medium file:cursor-pointer hover:file:opacity-90'
export const linkButtonCls = 'text-accent hover:underline text-sm'

export function ErrorText({ error }) {
  return error ? <p role="alert" className="text-sm text-danger">{error}</p> : null
}
