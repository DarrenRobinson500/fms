import { request } from '../../shared/auth'

const BASE = '/api/core'
const send = (method) => (path, payload) => request(BASE + path, { method, body: JSON.stringify(payload ?? {}) })
const post = send('POST')
const patch = send('PATCH')

export const getRegistry = () => request(`${BASE}/registry/`)

export const getPeople = () => request(`${BASE}/users/`)
export const createPerson = (payload) => post('/users/', payload)
export const updatePerson = (id, payload) => patch(`/users/${id}/`, payload)
export const setPassword = (id, password) => post(`/users/${id}/password/`, { password })

export const getFunctions = () => request(`${BASE}/functions/`)
export const createFunction = (payload) => post('/functions/', payload)
export const updateFunction = (id, payload) => patch(`/functions/${id}/`, payload)

export const getAudit = (params = {}) => {
  const q = new URLSearchParams(Object.entries(params).filter(([, v]) => v)).toString()
  return request(`${BASE}/audit/${q ? `?${q}` : ''}`)
}
