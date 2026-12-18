import { cleanup, act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { createPdf } from './lib/documentPdf'

// Create PDF lays the text out in the browser (lib/documentPdf, tested there): here, only what it's given.
vi.mock('./lib/documentPdf', () => ({ createPdf: vi.fn(async () => 'DOC-0001 Charging v1.pdf') }))

// jsdom lays nothing out: the editor's measuring answers nothing.
document.elementFromPoint ??= () => null
Range.prototype.getBoundingClientRect ??= () => ({ left: 0, right: 0, top: 0, bottom: 0, width: 0, height: 0 })
Range.prototype.getClientRects ??= () => []

const ME = { id: 1, display_name: 'Sam', apps: ['docs'], capabilities: ['docs.documents'] }
const SAM = { id: 1, name: 'Sam', colour: '#2563eb' }
const ALEX = { id: 2, name: 'Alex', colour: '#16a34a' }

const doc = (over = {}) => ({
  id: 1, reference: 'DOC-0001', title: 'Charging', author: SAM, created_at: '2026-12-01T00:00:00Z',
  updated_at: '2026-12-01T00:00:00Z', is_author: true, can_edit: true, can_reset: true, can_change_details: true, published: false,
  versions: [{ id: 10, number: 1, status: 'draft', published_at: null }], ...over,
})
const version = (over = {}) => ({ id: 10, number: 1, status: 'draft', content: 'Robots charge at night.',
  saved_at: '2026-12-01T00:00:00Z', saved_by: SAM, ...over })

// A fake server: routes are 'METHOD path' → body, or a function of the sent body giving [status, body].
function serve(routes, me = ME) {
  const all = { 'GET /api/auth/me/': me, 'GET /api/docs/comments/?version=10': [], ...routes }
  return vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options = {}) => {
    const key = `${options.method || 'GET'} ${url}`
    let route = all[key]
    let status = 200
    if (typeof route === 'function') [status, route] = route(options.body ? JSON.parse(options.body) : null)
    if (route === undefined) status = 404
    return { ok: status < 400, status, json: async () => route ?? { detail: 'Not found.' } }
  })
}
const sent = (fetchMock, method, url) => fetchMock.mock.calls
  .filter(([u, o]) => (o?.method || 'GET') === method && (!url || u === url))
  .map(([, o]) => (o.body ? JSON.parse(o.body) : null))

const at = path => window.history.replaceState({}, '', `/docs${path}`)
const editorOf = () => document.querySelector('.ProseMirror').editor

describe('documents', () => {
  beforeEach(() => {
    localStorage.clear()
    localStorage.setItem('fleet_token', 'tok')
  })
  afterEach(() => { cleanup(); vi.restoreAllMocks() })

  it('lists the documents', async () => {
    at('/documents')
    serve({ 'GET /api/docs/documents/': [doc({ published: true })] })
    render(<App />)
    expect(await screen.findByRole('link', { name: 'Charging' })).toBeTruthy()
    expect(screen.getByText('DOC-0001')).toBeTruthy()
    expect(screen.getByText('Yes')).toBeTruthy()
  })

  it('makes a document and opens it', async () => {
    at('/documents')
    const fetchMock = serve({
      'GET /api/docs/documents/': [],
      'POST /api/docs/documents/': () => [201, doc({ title: 'Parking' })],
      'GET /api/docs/documents/1/': doc({ title: 'Parking' }),
      'GET /api/docs/versions/10/': version({ content: '' }),
    })
    render(<App />)
    fireEvent.change(await screen.findByLabelText('New document title'), { target: { value: 'Parking' } })
    fireEvent.click(screen.getByRole('button', { name: 'New document' }))
    expect(await screen.findByRole('heading', { name: /Parking/ })).toBeTruthy()
    expect(sent(fetchMock, 'POST', '/api/docs/documents/')).toEqual([{ title: 'Parking' }])
  })

  it('has no New document without docs.documents', async () => {
    at('/documents')
    serve({ 'GET /api/docs/documents/': [] }, { ...ME, capabilities: [] })
    render(<App />)
    expect(await screen.findByText('No documents yet.')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'New document' })).toBeNull()
  })

  it('opens a link to a document by its reference, keeping the line', async () => {
    at('/ref/DOC-0001')
    serve({
      'GET /api/docs/documents/by-ref/DOC-0001/': doc(),
      'GET /api/docs/documents/1/': doc(),
      'GET /api/docs/versions/10/': version(),
    })
    render(<App />)
    expect(await screen.findByRole('heading', { name: /Charging/ })).toBeTruthy()
    expect(window.location.pathname).toBe('/docs/documents/1')
  })
})

describe('a document', () => {
  beforeEach(() => {
    localStorage.clear()
    localStorage.setItem('fleet_token', 'tok')
    at('/documents/1')
  })
  afterEach(() => { cleanup(); vi.restoreAllMocks() })

  it('shows the draft, and its Markdown', async () => {
    serve({ 'GET /api/docs/documents/1/': doc(), 'GET /api/docs/versions/10/': version() })
    render(<App />)
    expect(await screen.findByText('Robots charge at night.')).toBeTruthy()
    expect(screen.queryByTestId('save-status')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Markdown' }))
    expect(screen.getByTestId('markdown').textContent).toBe('Robots charge at night.')
  })

  it('makes a PDF of the version shown, with the text as typed', async () => {
    serve({ 'GET /api/docs/documents/1/': doc(), 'GET /api/docs/versions/10/': version() })
    render(<App />)
    await screen.findByText('Robots charge at night.')
    act(() => editorOf().commands.insertContentAt(1, 'Each '))
    fireEvent.click(screen.getByRole('button', { name: 'Create PDF' }))
    expect(await screen.findByText('Saved DOC-0001 Charging v1.pdf.')).toBeTruthy()
    const [given, shown, text] = createPdf.mock.calls.at(-1)
    expect([given.reference, shown.number, shown.status]).toEqual(['DOC-0001', 1, 'draft'])
    expect(text).toMatch(/^Each Robots charge at night\./)
  })

  it('goes back to the list of documents', async () => {
    serve({ 'GET /api/docs/documents/1/': doc(), 'GET /api/docs/versions/10/': version(),
            'GET /api/docs/documents/': [doc()] })
    render(<App />)
    await screen.findByText('Robots charge at night.')
    fireEvent.click(screen.getByRole('link', { name: /All documents/ }))
    expect(await screen.findByRole('link', { name: 'Charging' })).toBeTruthy()
    expect(window.location.pathname).toBe('/docs/documents')
  })

  it('changes the title, reference and author in Details', async () => {
    const fetchMock = serve({
      'GET /api/docs/documents/1/': doc(),
      'GET /api/docs/versions/10/': version(),
      'GET /api/docs/documents/authors/': [SAM, ALEX],
      'PATCH /api/docs/documents/1/': body => [200, doc({ title: body.title, reference: body.reference, author: ALEX,
                                                          is_author: false })],
    })
    render(<App />)
    await screen.findByText('Robots charge at night.')
    fireEvent.click(screen.getByRole('button', { name: 'Details' }))
    const dialog = await screen.findByRole('dialog')
    await within(dialog).findByRole('option', { name: 'Alex' })
    fireEvent.change(within(dialog).getByLabelText('Title'), { target: { value: 'Charging at night' } })
    fireEvent.change(within(dialog).getByLabelText('Reference'), { target: { value: 'PROC-CHG-01' } })
    fireEvent.change(within(dialog).getByLabelText('Author'), { target: { value: '2' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Details saved. Links made with DOC-0001 still open this document.')).toBeTruthy()
    expect(sent(fetchMock, 'PATCH', '/api/docs/documents/1/')).toEqual([
      { title: 'Charging at night', reference: 'PROC-CHG-01', author: 2 }])
    expect(screen.getByRole('heading', { name: 'Charging at night' })).toBeTruthy()
    expect(screen.getByText('Author: Alex')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Publish' })).toBeNull()
  })

  it('lets others change only the title in Details', async () => {
    const fetchMock = serve({
      'GET /api/docs/documents/1/': doc({ is_author: false, can_change_details: false, author: ALEX }),
      'GET /api/docs/versions/10/': version(),
      'PATCH /api/docs/documents/1/': body => [200, doc({ title: body.title, author: ALEX })],
    })
    render(<App />)
    await screen.findByText('Robots charge at night.')
    fireEvent.click(screen.getByRole('button', { name: 'Details' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByLabelText('Reference').disabled).toBe(true)
    expect(within(dialog).getByLabelText('Author').disabled).toBe(true)
    fireEvent.change(within(dialog).getByLabelText('Title'), { target: { value: 'Charging at night' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(sent(fetchMock, 'PATCH', '/api/docs/documents/1/')).toEqual([{ title: 'Charging at night' }]))
    expect(fetchMock.mock.calls.some(([u]) => u === '/api/docs/documents/authors/')).toBe(false)
  })

  it('saves what is typed, saying what it started from', async () => {
    const fetchMock = serve({
      'GET /api/docs/documents/1/': doc(),
      'GET /api/docs/versions/10/': version(),
      'PATCH /api/docs/versions/10/': body => [200, version({ content: body.content })],
    })
    render(<App />)
    await screen.findByText('Robots charge at night.')
    act(() => { editorOf().commands.setContent('Robots charge at noon.', { contentType: 'markdown', emitUpdate: true }) })
    await waitFor(() => expect(sent(fetchMock, 'PATCH')).toHaveLength(1), { timeout: 3000 })
    expect(sent(fetchMock, 'PATCH')[0]).toEqual({ content: 'Robots charge at noon.', base: 'Robots charge at night.' })
  })

  it('merges what someone else saved meanwhile with what was typed', async () => {
    let first = true
    const fetchMock = serve({
      'GET /api/docs/documents/1/': doc(),
      'GET /api/docs/versions/10/': version({ content: 'Robots charge at night.\n\nThey park by day.' }),
      'PATCH /api/docs/versions/10/': body => {
        if (first) {
          first = false
          return [409, { detail: 'Saved meanwhile.', content: 'Robots charge at night.\n\nThey park by the lift.',
                         saved_at: '2026-12-01T01:00:00Z', saved_by: ALEX }]
        }
        return [200, version({ content: body.content })]
      },
    })
    render(<App />)
    await screen.findByText('Robots charge at night.')
    act(() => { editorOf().commands.setContent('Robots charge at noon.\n\nThey park by day.', { contentType: 'markdown', emitUpdate: true }) })
    expect(await screen.findByText(/Alex saved this draft meanwhile/, {}, { timeout: 3000 })).toBeTruthy()
    await waitFor(() => expect(sent(fetchMock, 'PATCH')).toHaveLength(2), { timeout: 3000 })
    expect(sent(fetchMock, 'PATCH')[1]).toEqual({ content: 'Robots charge at noon.\n\nThey park by the lift.',
                                                  base: 'Robots charge at night.\n\nThey park by the lift.' })
  })

  it('publishes the draft', async () => {
    const after = doc({ versions: [{ id: 11, number: 2, status: 'draft', published_at: null },
                                   { id: 10, number: 1, status: 'published', published_at: '2026-12-02T00:00:00Z' }] })
    const fetchMock = serve({
      'GET /api/docs/documents/1/': doc(),
      'GET /api/docs/versions/10/': version(),
      'GET /api/docs/versions/11/': version({ id: 11, number: 2 }),
      'GET /api/docs/comments/?version=11': [],
      'POST /api/docs/versions/10/publish/': () => [200, after],
    })
    render(<App />)
    await screen.findByText('Robots charge at night.')
    fireEvent.click(screen.getByRole('button', { name: 'Publish' }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Publish' }))
    expect(await screen.findByText('Published as v1. A new draft follows it.')).toBeTruthy()
    expect(sent(fetchMock, 'POST', '/api/docs/versions/10/publish/')).toHaveLength(1)
    await waitFor(() => expect(screen.getByLabelText('Version').value).toBe('11'))
  })

  it('resets only with a reason', async () => {
    const fetchMock = serve({
      'GET /api/docs/documents/1/': doc(),
      'GET /api/docs/versions/10/': version(),
      'POST /api/docs/documents/1/reset/': () => [200, doc()],
    })
    render(<App />)
    await screen.findByText('Robots charge at night.')
    fireEvent.click(screen.getByRole('button', { name: 'Reset' }))
    const dialog = await screen.findByRole('dialog')
    const confirm = within(dialog).getByRole('button', { name: 'Reset' })
    expect(confirm.disabled).toBe(true)
    fireEvent.change(within(dialog).getByLabelText('Reason'), { target: { value: 'Starting over' } })
    fireEvent.click(confirm)
    expect(await screen.findByText('Reset: the latest text is kept as v1, a draft.')).toBeTruthy()
    expect(sent(fetchMock, 'POST', '/api/docs/documents/1/reset/')).toEqual([{ reason: 'Starting over' }])
  })

  it('adds a private comment on the document', async () => {
    const fetchMock = serve({
      'GET /api/docs/documents/1/': doc(),
      'GET /api/docs/versions/10/': version(),
      'POST /api/docs/comments/': body => [201, { id: 5, ...body, kind: 'comment', author: SAM, status: 'open',
                                                   replies: [], created_at: '2026-12-01T00:00:00Z' }],
    })
    render(<App />)
    await screen.findByText('Robots charge at night.')
    fireEvent.change(screen.getByLabelText('New comment'), { target: { value: 'Check the times' } })
    fireEvent.click(screen.getByLabelText('Private: only I see it'))
    fireEvent.click(screen.getByRole('button', { name: 'Add private comment' }))
    expect(await screen.findByText('Check the times')).toBeTruthy()
    expect(sent(fetchMock, 'POST', '/api/docs/comments/')).toEqual([
      { version: 10, body: 'Check the times', anchor_type: 'document', private: true }])
  })

  it('adds a picture to the draft, and saves it in the text', async () => {
    const url = '/api/docs/pictures/0f8fad5b-d9cb-469f-a165-70867728950e/'
    URL.createObjectURL ??= () => 'blob:picture'
    const fetchMock = serve({
      'GET /api/docs/documents/1/': doc(),
      'GET /api/docs/versions/10/': version(),
      'POST /api/docs/documents/1/pictures/': { key: 'k', url, width: 4, height: 3, markdown: `![](${url})` },
      'PATCH /api/docs/versions/10/': body => [200, version({ content: body.content })],
    })
    render(<App />)
    await screen.findByText('Robots charge at night.')
    fireEvent.change(screen.getByTestId('picture-input'), { target: { files: [new File(['x'], 'hall.png', { type: 'image/png' })] } })
    await waitFor(() => expect(sent(fetchMock, 'PATCH')).toHaveLength(1), { timeout: 3000 })
    expect(sent(fetchMock, 'PATCH')[0].content).toBe(`Robots charge at night.\n\n![](${url})`)
    const posted = fetchMock.mock.calls.find(([u, o]) => u === '/api/docs/documents/1/pictures/' && o?.method === 'POST')
    expect(posted[1].body.get('file').name).toBe('hall.png')
  })

  it('offers no picture button on a published version', async () => {
    const versions = [{ id: 11, number: 2, status: 'draft', published_at: null },
                      { id: 10, number: 1, status: 'published', published_at: '2026-12-02T00:00:00Z' }]
    serve({
      'GET /api/docs/documents/1/': doc({ versions, is_author: false, can_edit: false, can_reset: false, author: ALEX }),
      'GET /api/docs/versions/10/': version({ status: 'published' }),
    }, { ...ME, capabilities: [] })
    render(<App />)
    await screen.findByText('Robots charge at night.')
    expect(screen.queryByTestId('picture-input')).toBeNull()
  })

  it('brings a comment chosen in the panel into view in the document', async () => {
    serve({
      'GET /api/docs/documents/1/': doc(),
      'GET /api/docs/versions/10/': version(),
      'GET /api/docs/comments/?version=10': [{ id: 7, version: 10, kind: 'comment', private: false, body: 'Which night?',
        author: ALEX, status: 'open', replies: [], anchor_type: 'text', quote: 'at night', quote_prefix: 'Robots charge ',
        quote_suffix: '.', created_at: '2026-12-01T00:00:00Z' }],
    })
    const scrolled = []
    Element.prototype.scrollIntoView = function () { scrolled.push(this) }
    try {
      render(<App />)
      await screen.findByText('Which night?')
      fireEvent.click(screen.getByTestId('comment-7'))
      await waitFor(() => expect(document.querySelector('.comment-anchor-focus')).toBeTruthy())
      // Only the comment's words are scrolled to: a second smooth scroll (the card's) would cancel it in Chrome.
      expect(scrolled).toEqual([document.querySelector('.comment-anchor-focus')])
    } finally {
      delete Element.prototype.scrollIntoView
    }
  })

  it('shows a reader the published version, its comments a record', async () => {
    const versions = [{ id: 11, number: 2, status: 'draft', published_at: null },
                      { id: 10, number: 1, status: 'published', published_at: '2026-12-02T00:00:00Z' }]
    serve({
      'GET /api/docs/documents/1/': doc({ versions, is_author: false, can_edit: false, can_reset: false, author: ALEX }),
      'GET /api/docs/versions/10/': version({ status: 'published' }),
      'GET /api/docs/comments/?version=10': [{ id: 7, version: 10, kind: 'comment', private: false, body: 'Agreed',
        author: ALEX, status: 'open', replies: [], anchor_type: 'document', created_at: '2026-12-01T00:00:00Z' }],
    }, { ...ME, capabilities: [] })
    render(<App />)
    await screen.findByText('Robots charge at night.')
    expect(screen.getByLabelText('Version').value).toBe('10')
    expect(screen.queryByTestId('save-status')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Publish' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Reset' })).toBeNull()
    expect(screen.getByText(/This version has been published/)).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Add private comment' })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /Comments made on this version \(1\)/ }))
    expect(screen.getByText('Agreed')).toBeTruthy()
  })

  it('compares two versions line by line', async () => {
    const versions = [{ id: 11, number: 2, status: 'draft', published_at: null },
                      { id: 10, number: 1, status: 'published', published_at: '2026-12-02T00:00:00Z' }]
    serve({
      'GET /api/docs/documents/1/': doc({ versions }),
      'GET /api/docs/versions/11/': version({ id: 11, number: 2, content: 'One\nTwo and a half\nThree' }),
      'GET /api/docs/comments/?version=11': [],
      'GET /api/docs/versions/10/': version({ status: 'published', content: 'One\nTwo\nThree' }),
    })
    render(<App />)
    await screen.findByText(/Two and a half/)
    fireEvent.click(screen.getByRole('button', { name: 'Compare versions' }))
    const diff = await screen.findByTestId('diff')
    expect([...diff.children].map(d => d.textContent.replace(/\s+/g, ' ').trim()))
      .toEqual(['One', '−Two', '+Two and a half', 'Three'])
  })
})
