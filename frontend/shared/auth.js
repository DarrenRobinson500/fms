// Sign-in shared by every FMS front end, as blue's auth.js. The auth app signs in and keeps the
// token in localStorage; another app on a different dev port receives it in the URL (withHandoff)
// and takes it out of the address straight away. Apps import this by relative path, as blue's do.

const TOKEN_KEY = 'fleet_token'
const USER_KEY = 'fleet_user'

export const AUTH_BASE = import.meta.env.DEV ? 'http://localhost:5277/auth/' : '/auth/'
export const OPERATOR_BASE = import.meta.env.DEV ? 'http://localhost:5278/operator/' : '/operator/'

// The FMS's apps, in menu order. `key` matches the server's app keys (core.models.APPS): a person sees the
// apps their functions open (user.apps from /api/auth/me/). In development each app has its own port.
const dev = (port, path) => (import.meta.env.DEV ? `http://localhost:${port}${path}` : path)
export const APPS = [
  { key: 'operator', label: 'Operator', href: dev(5278, '/operator/') },
  { key: 'site', label: 'Site setup', href: dev(5280, '/site/') },
  { key: 'people', label: 'People', href: dev(5279, '/coreadmin/') },
  { key: 'docs', label: 'Documents', href: dev(5281, '/docs/') },
]
export const appsFor = (user) => APPS.filter(a => (user?.apps || []).includes(a.key))
export const can = (user, capability) => Boolean(user?.capabilities?.includes(capability))

// A token handed over in the URL (development, where each app has its own port): keep it, then drop it
// from the address so it isn't bookmarked or shared.
export function takeHandoff() {
  const p = new URLSearchParams(window.location.search)
  const t = p.get('fleet_token')
  const u = p.get('fleet_user')
  if (!t || !u) return
  try {
    localStorage.setItem(TOKEN_KEY, t)
    localStorage.setItem(USER_KEY, atob(u))
  } catch { /* ignore malformed params */ }
  const url = new URL(window.location.href)
  url.searchParams.delete('fleet_token')
  url.searchParams.delete('fleet_user')
  window.history.replaceState({}, '', url.toString())
}

export const getToken = () => localStorage.getItem(TOKEN_KEY)
export const getUser = () => {
  try {
    return JSON.parse(localStorage.getItem(USER_KEY) || 'null')
  } catch {
    return null
  }
}
export const setAuth = (token, user) => {
  localStorage.setItem(TOKEN_KEY, token)
  localStorage.setItem(USER_KEY, JSON.stringify(user))
}
export const clearAuth = () => {
  localStorage.removeItem(TOKEN_KEY)
  localStorage.removeItem(USER_KEY)
}

// The URL with the sign-in attached, for moving to another app. Only needed across origins (development).
export const withHandoff = (url) => {
  const token = getToken()
  const userRaw = localStorage.getItem(USER_KEY)
  if (!import.meta.env.DEV || !token || !userRaw) return url
  const sep = url.includes('?') ? '&' : '?'
  return url + sep + `fleet_token=${encodeURIComponent(token)}&fleet_user=${encodeURIComponent(btoa(userRaw))}`
}

export const signInAgain = () => {
  clearAuth()
  window.location.href = AUTH_BASE + '?next=' + encodeURIComponent(window.location.href)
}

// fetch with the token; a 401 means the sign-in has ended, so back to sign in. A FormData body (a file
// upload) is sent as multipart, so the browser sets its own Content-Type.
export const apiFetch = async (path, options = {}) => {
  const token = getToken()
  const isForm = typeof FormData !== 'undefined' && options.body instanceof FormData
  const res = await fetch(path, {
    ...options,
    headers: {
      ...(isForm ? {} : { 'Content-Type': 'application/json' }),
      ...(token ? { Authorization: `Token ${token}` } : {}),
      ...(options.headers || {}),
    },
  })
  if (res.status === 401) {
    signInAgain()
    return null
  }
  return res
}

// blue's request wrapper: always { ok, data } or { ok: false, status, error, body } with a readable error
// (body is the server's answer, for pages that show more than the message).
export async function request(path, options = {}) {
  const res = await apiFetch(path, options)
  if (!res) return { ok: false, error: 'Not signed in.' }
  if (res.status === 204) return { ok: true, data: null }
  let body = null
  try {
    body = await res.json()
  } catch {
    body = null
  }
  if (!res.ok) {
    let error = body?.error ?? body?.detail
    if (!error && body && typeof body === 'object') {
      error = Object.entries(body).map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(' ') : v}`).join(' ')
    }
    return { ok: false, status: res.status, error: error || `Request failed (${res.status}).`, body }
  }
  return { ok: true, data: body }
}
