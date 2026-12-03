import { useEffect, useState } from 'react'
import { BrowserRouter, Route, Routes } from 'react-router-dom'
import { AUTH_BASE, clearAuth, getToken, request, signInAgain, takeHandoff } from '../../shared/auth'

takeHandoff()

// The operator screen's shell: who is signed in, and signing out. The live map, missions, robots and
// alerts arrive as their slices are built (S7).
function Shell({ user, children }) {
  const signOut = async () => {
    await request('/api/auth/logout/', { method: 'POST' })
    clearAuth()
    window.location.assign(AUTH_BASE + '?logout=true')
  }
  return (
    <div className="min-h-screen bg-background flex flex-col">
      <header className="bg-surface border-b border-border px-6 py-3 flex items-center justify-between">
        <h1 className="text-lg font-semibold text-primary">Fleet · Operator</h1>
        <div className="flex items-center gap-4 text-sm">
          <span className="text-muted" data-testid="who">{user.display_name}</span>
          <button onClick={signOut} className="text-primary hover:underline">Sign out</button>
        </div>
      </header>
      <main className="flex-1 p-6">{children}</main>
    </div>
  )
}

function Home() {
  return (
    <div className="bg-surface border border-border rounded-lg p-6 text-sm text-muted max-w-xl">
      The live map, missions and robots will appear here.
    </div>
  )
}

export default function App() {
  const [user, setUser] = useState(null)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!getToken()) {
      signInAgain()
      return
    }
    // Asked of the server, not taken from storage, so an ended sign-in goes straight back to sign in (401).
    request('/api/auth/me/').then(res => (res.ok ? setUser(res.data) : setError(res.error)))
  }, [])

  if (error) return <p role="alert" className="p-6 text-danger">{error}</p>
  if (!user) return <p className="p-6 text-muted">Loading…</p>
  return (
    <BrowserRouter basename="/operator">
      <Shell user={user}>
        <Routes>
          <Route path="*" element={<Home />} />
        </Routes>
      </Shell>
    </BrowserRouter>
  )
}
