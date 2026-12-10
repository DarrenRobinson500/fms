import { request } from '../../shared/auth'

// The Documents API (apps/docs/views.py).
const BASE = '/api/docs'
const json = (method, payload) => ({ method, body: JSON.stringify(payload ?? {}) })

export const listDocuments = (q = '') => request(`${BASE}/documents/${q ? `?q=${encodeURIComponent(q)}` : ''}`)
export const createDocument = (title) => request(`${BASE}/documents/`, json('POST', { title }))
export const getDocument = (id) => request(`${BASE}/documents/${id}/`)
// fields: any of {title, reference, author (a person's id)}.
export const updateDocument = (id, fields) => request(`${BASE}/documents/${id}/`, json('PATCH', fields))
export const listAuthors = () => request(`${BASE}/documents/authors/`)
export const resetDocument = (id, reason) => request(`${BASE}/documents/${id}/reset/`, json('POST', { reason }))
export const documentByRef = (ref) => request(`${BASE}/documents/by-ref/${encodeURIComponent(ref)}/`)

export const getVersion = (id) => request(`${BASE}/versions/${id}/`)
// base: the text the editor started from. The server answers 409 with the text saved meanwhile if it differs.
export const saveVersion = (id, content, base) => request(`${BASE}/versions/${id}/`, json('PATCH', { content, base }))
export const publishVersion = (id) => request(`${BASE}/versions/${id}/publish/`, json('POST'))
export const downloadUrl = (id) => `${BASE}/versions/${id}/download/`

export const linkToLine = (versionId, anchor) => request(`${BASE}/versions/${versionId}/line-anchors/`, json('POST', anchor))
export const getLine = (key, versionId) => request(`${BASE}/line-anchors/${key}/${versionId ? `?version=${versionId}` : ''}`)

export const listComments = (versionId) => request(`${BASE}/comments/?version=${versionId}`)
export const addComment = (payload) => request(`${BASE}/comments/`, json('POST', payload))
export const deleteComment = (id) => request(`${BASE}/comments/${id}/`, { method: 'DELETE' })
export const resolveComment = (id) => request(`${BASE}/comments/${id}/resolve/`, json('POST'))
