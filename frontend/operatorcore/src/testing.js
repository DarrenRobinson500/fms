import { vi } from 'vitest'

// A stand-in for the browser's WebSocket: tests open it, then send the server's messages or close it.
export class FakeSocket {
  static all = []

  constructor(url) {
    this.url = url
    this.closed = false
    FakeSocket.all.push(this)
  }

  open() {
    this.onopen?.()
  }

  receive(message) {
    this.onmessage?.({ data: JSON.stringify(message) })
  }

  drop(code = 1006) {
    this.onclose?.({ code })
  }

  close() {
    this.closed = true
  }

  static last() {
    return FakeSocket.all[FakeSocket.all.length - 1]
  }
}

export function useFakeSockets() {
  FakeSocket.all = []
  vi.stubGlobal('WebSocket', FakeSocket)
}

export const json = (body, status = 200) => ({ ok: status < 400, status, json: async () => body })

// A fake API. routes maps 'METHOD /path' (or 'METHOD /path?query') to a body, or to a function of
// (url, options) giving a body or [body, status]. Unknown GETs answer [].
export function serve(routes) {
  return vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options = {}) => {
    const method = options.method || 'GET'
    const path = url.split('?')[0]
    const route = routes[`${method} ${url}`] ?? routes[`${method} ${path}`]
    if (route === undefined) return json(method === 'GET' ? [] : {})
    const out = typeof route === 'function' ? route(url, options) : route
    return Array.isArray(out) && out.length === 2 && typeof out[1] === 'number' ? json(out[0], out[1]) : json(out)
  })
}

// The POSTs the page made: [[path, body], ...].
export const posts = (fetchMock) => fetchMock.mock.calls
  .filter(([, options]) => options?.method === 'POST')
  .map(([url, options]) => [url, JSON.parse(options.body)])
