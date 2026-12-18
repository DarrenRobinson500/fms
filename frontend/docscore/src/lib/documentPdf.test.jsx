// Create PDF (lib/documentPdf): what's put in it, what it's called, and where a long page is cut. (How it's drawn
// and looks, lib/pdfDraw, is the browser's: checked there.) From blue's librarycore lib/documentPdf.test.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'

vi.mock('./pdfDraw', () => ({ SANS: 'Sans', MONO: 'Mono', newPdf: vi.fn(), record: vi.fn() }))
import { newPdf, record } from './pdfDraw'
import { createPdf, pageCuts } from './documentPdf'

document.elementFromPoint ??= () => null
Range.prototype.getBoundingClientRect ??= () => ({ left: 0, right: 0, top: 0, bottom: 0, width: 0, height: 0 })
Range.prototype.getClientRects ??= () => []

const DOC = { reference: 'DOC-0009', title: 'The robot fleet system: an overview' }

let parts, labels, downloads
beforeEach(() => {
  parts = []; labels = []; downloads = []
  record.mockImplementation(el => { parts.push(el.textContent); return [] })
  newPdf.mockImplementation(async () => ({ page: vi.fn(), finish: label => { labels.push(label); return new Blob([label]) } }))
  URL.createObjectURL = vi.fn(() => 'blob:x'); URL.revokeObjectURL = vi.fn()
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function () { downloads.push(this.download) })
})
afterEach(() => {
  expect(document.querySelector('.pdf-stage')).toBeNull()          // nothing left behind
  vi.restoreAllMocks(); vi.clearAllMocks()
})

describe('createPdf', () => {
  it('the text given, labelled with the version and its status, saved under the reference and title', async () => {
    expect(await createPdf(DOC, { number: 1, status: 'draft' }, 'The text on screen.')).toBe('DOC-0009 The robot fleet system an overview v1.pdf')
    expect(parts).toEqual(['The text on screen.'])
    expect(labels).toEqual(['DOC-0009 The robot fleet system: an overview · v1 · Draft'])
    expect(downloads).toEqual(['DOC-0009 The robot fleet system an overview v1.pdf'])
  })

  it('a published version says so', async () => {
    await createPdf(DOC, { number: 3, status: 'published' }, 'Published words.')
    expect(labels).toEqual(['DOC-0009 The robot fleet system: an overview · v3 · Published'])
  })

  it('says so where there is no text, and makes nothing', async () => {
    await expect(createPdf(DOC, { number: 1, status: 'draft' }, '  ')).rejects.toThrow(/no text/)
    expect(downloads).toEqual([])
  })
})

describe('pageCuts', () => {
  it('one page when it fits', () => expect(pageCuts(90, 100, [])).toEqual([0, 90]))
  it('cuts above a box that would cross the page end', () => {
    expect(pageCuts(150, 100, [{ top: 70, bottom: 95, weight: 10 }, { top: 98, bottom: 120, weight: 10 }])).toEqual([0, 98, 150])
  })
  it('cuts through the least where it must, and always moves on', () => {
    expect(pageCuts(250, 100, [{ top: 0, bottom: 250, weight: 10 }])).toEqual([0, 100, 200, 250])
  })
  it('starts a page with a picture rather than cut it, unless it begins in the first quarter', () => {
    expect(pageCuts(200, 100, [{ top: 50, bottom: 140, weight: 20, whole: true }])).toEqual([0, 50, 150, 200])
    expect(pageCuts(200, 100, [{ top: 10, bottom: 105, weight: 20, whole: true }])).toEqual([0, 100, 200])
  })
  it("ends at a table row's edge, so its border is on the page", () => {
    expect(pageCuts(150, 100, [{ top: 40, bottom: 91, weight: 6, edge: true }, { top: 91, bottom: 140, weight: 6, edge: true }])).toEqual([0, 91, 150])
  })
})
