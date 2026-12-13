import { getToken, request } from '../../../shared/auth'

// Pictures in a document's text (apps.docs.pictures), from blue's librarycore lib/pictures. The text holds each
// as a line of Markdown, ![what it shows](/api/docs/pictures/<key>/), so a picture is part of the version like
// its words. The address needs the reader's sign-in, which an <img> can't send: each picture is fetched with it
// and shown from the copy fetched (an object URL), kept for the page's life (a stored picture never changes).

const PICTURE_SRC = /^\/api\/docs\/pictures\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\/$/
export const isPictureSrc = src => PICTURE_SRC.test(src || '')

const fetched = new Map()        // src -> Promise of an object URL

// The address to show a picture from: a document picture's fetched copy; any other address as it is.
export function pictureSource(src) {
  if (!isPictureSrc(src)) return Promise.resolve(src)
  if (!fetched.has(src)) {
    const token = getToken()
    const promise = fetch(src, { headers: token ? { Authorization: `Token ${token}` } : {} })
      .then(res => {
        if (!res.ok) throw new Error(res.status === 404 ? 'Picture not found' : `Picture not loaded (${res.status})`)
        return res.blob()
      })
      .then(blob => URL.createObjectURL(blob))
    promise.catch(() => fetched.delete(src))           // tried again next time it's shown
    fetched.set(src, promise)
  }
  return fetched.get(src)
}

// The pictures a pasted or dropped transfer carries (as files), if any.
export function picturesIn(dataTransfer) {
  return Array.from(dataTransfer?.files || []).filter(f => /^image\//.test(f.type))
}

// Stores a picture with the document: {url, markdown, key, width, height}. Throws with the server's reason.
export async function uploadPicture(documentId, file) {
  const form = new FormData()
  form.append('file', file, file.name || 'picture.png')
  const res = await request(`/api/docs/documents/${documentId}/pictures/`, { method: 'POST', body: form })
  if (!res.ok) throw new Error(res.error || "The picture wasn't added.")
  return res.data
}
