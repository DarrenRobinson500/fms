// Create PDF (the document page): the version on screen as a PDF that looks as it does on screen. From blue's
// librarycore lib/documentPdf, cut down: one document, no procedure parts (requirements, flow chart), no folder.
//
// Made in this browser: the text is drawn by the page's own editor, read only, out of sight at the page's width
// (the stage), and what's there is drawn into a PDF (lib/pdfDraw). So the file is saved with no print window,
// and nothing is needed on the server. The text is in fonts the PDF can carry (Open Sans), not the screen's.
// Comments, highlights and tracked changes are left out.
import { createRoot } from 'react-dom/client'
import RichTextEditor from '../components/RichTextEditor'
import { MONO, newPdf, record, SANS } from './pdfDraw'

// A4 at 96 px an inch, less the margins (lib/pdfDraw MARGIN, and room for the footer).
const PAGE_WIDTH = 702
const PAGE_HEIGHT = 1015
const READY_MS = 20000

const STATUS = { draft: 'Draft', published: 'Published', superseded: 'Superseded' }

// Where each page starts (and the last ends): as far down as a page allows, in the last 40% of it, where it cuts
// through the least. boxes: [{top, bottom, weight}], weight: how bad a cut through it is; edge: true for a
// table's row, as a cut beside one is moved on to its edge (so its border isn't lost); whole: true for a
// picture, which, rather than be cut, starts the next page if it begins below the page's first quarter (not in
// blue: there a picture is cut unless it starts in the page's last 40%).
export function pageCuts(height, pageHeight, boxes) {
  const cuts = [0]
  let start = 0
  while (height - start > pageHeight) {
    let best = null
    const from = start + pageHeight * 0.6, to = start + pageHeight
    const near = boxes.filter(b => b.top < to && b.bottom > from)
    for (let y = to; y >= from; y -= 2) {
      const cost = near.reduce((sum, b) => sum + (b.top + (b.edge ? 1.5 : 0) < y && b.bottom - (b.edge ? 1.5 : 0) > y ? b.weight : 0), 0)
      if (!best || cost < best.cost) best = { y, cost }
      if (cost === 0) break
    }
    const row = near.find(b => b.edge && Math.abs(b.bottom - best.y) <= 2)
    const picture = best.cost && boxes.find(b => b.whole && b.top < best.y && b.bottom > best.y && b.top > start + pageHeight / 4)
    start = picture ? picture.top : row ? Math.min(row.bottom, to) : best.y
    cuts.push(start)
  }
  return [...cuts, height]
}

const frame = () => new Promise(resolve => setTimeout(resolve, 50))

// Once the text is in the editor, its pictures have arrived, and nothing has moved for a few frames.
async function settled(stage) {
  const until = Date.now() + READY_MS
  await document.fonts?.ready
  let before = null, still = 0
  while (still < 3) {
    if (Date.now() > until) throw new Error('The PDF took too long to prepare. Try again')
    await frame()
    const text = stage.querySelector('.ProseMirror')
    const pictures = [...stage.querySelectorAll('.doc-picture:not(.doc-picture-missing) img')]
    const ready = text && (text.textContent.trim() || pictures.length || text.querySelector('table, hr'))
      && pictures.every(img => img.getAttribute('src') && img.complete)
    const now = ready ? stage.innerHTML : null
    still = ready && now === before ? still + 1 : 0
    before = now
  }
}

const CSS = `
  .pdf-stage { position: absolute; left: -20000px; top: 0; width: ${PAGE_WIDTH}px; background: #fff; color: #000; }
  .pdf-stage, .pdf-stage * { font-family: '${SANS}', sans-serif !important; font-kerning: none !important;
    font-variant-ligatures: none !important; font-feature-settings: normal !important; }
  .pdf-stage code, .pdf-stage pre, .pdf-stage .font-mono { font-family: '${MONO}', monospace !important; }
  .pdf-stage .wysiwyg-root { max-width: none !important; height: auto !important; }
  .pdf-stage .wysiwyg-root > div { height: auto !important; }
  .pdf-stage .wysiwyg-root .ProseMirror { padding: 0; min-height: 0; color: #000; }
  .pdf-stage .wysiwyg-root .ProseMirror > :first-child { margin-top: 0; }
  .pdf-stage .wysiwyg-root .ProseMirror pre { white-space: pre-wrap; }
  .pdf-stage .wysiwyg-root .tableWrapper { overflow: visible; }
  .pdf-stage .wysiwyg-root .doc-picture img { max-height: ${PAGE_HEIGHT - 60}px; width: auto; }
`
// (A picture is made no taller than a page, so it's moved whole onto one, not cut in two: not in blue.)

// A table too wide for the page: its text made smaller until it fits.
function fitTables(text) {
  text.querySelectorAll('table').forEach(table => {
    for (let size = 12.5; table.offsetWidth > PAGE_WIDTH + 1 && size >= 6; size -= 0.5) table.style.fontSize = `${size}px`
  })
}

// Where the text is better not cut: through a line or a picture, a row that fits on a page, between a heading
// and what follows it, or between a table's headings and its first row.
function textBoxes(text, ops) {
  const base = text.getBoundingClientRect().top
  const span = (a, b, weight, more = 0) => ({ top: a.getBoundingClientRect().top - base, bottom: b.getBoundingClientRect().bottom - base + more, weight })
  return [
    ...ops.filter(o => o.kind === 'text').map(o => ({ top: o.top, bottom: o.bottom, weight: 4 })),
    ...[...text.querySelectorAll('img')].map(el => ({ ...span(el, el, 20), whole: true })),
    ...[...text.querySelectorAll('tr')].map(el => ({ ...span(el, el, 6), edge: true })),
    ...[...text.querySelectorAll('table')].filter(t => t.rows.length > 1 && t.rows[1].offsetHeight < 300).map(t => span(t.rows[0], t.rows[1], 8)),
    ...[...text.querySelectorAll('h1, h2, h3, h4, h5, h6')].filter(h => h.nextElementSibling)
      .map(h => ({ ...span(h, h, 10), bottom: h.nextElementSibling.getBoundingClientRect().top - base + 45 })),
  ]
}

// The PDF of a version: {blob, filename}. doc: {reference, title}; version: {number, status}; content: its text
// as on screen. Throws, saying why, if it can't be made.
async function makePdf(doc, version, content) {
  const pdf = await newPdf()
  const style = document.createElement('style')
  style.textContent = CSS
  const stage = document.createElement('div')
  stage.className = 'pdf-stage'
  stage.setAttribute('aria-hidden', 'true')
  document.head.append(style)
  document.body.append(stage)
  const root = createRoot(stage)
  try {
    root.render(<RichTextEditor body={content} readOnly placeholder="" />)
    await settled(stage)
    const shown = stage.querySelector('.wysiwyg-root')
    const text = shown.cloneNode(true)                          // a copy: the editor would undo a table made smaller
    shown.after(text)
    shown.style.display = 'none'
    await Promise.all([...text.querySelectorAll('img')].map(img => img.decode?.().catch(() => {})))
    fitTables(text)
    const ops = record(text)
    const cuts = pageCuts(text.getBoundingClientRect().height, PAGE_HEIGHT, textBoxes(text, ops))
    cuts.slice(0, -1).forEach((top, i) => pdf.page(ops, top, cuts[i + 1]))
    const name = `${doc.reference} ${doc.title}`
    const blob = pdf.finish([name, `v${version.number}`, STATUS[version.status]].filter(Boolean).join(' · '), `${name} v${version.number}`)
    return { blob, filename: `${`${name} v${version.number}`.replace(/[<>:"/\\|?*\s]+/g, ' ').trim().slice(0, 150)}.pdf` }
  } finally {
    root.unmount()
    stage.remove(); style.remove()
  }
}

// Saved as any download is (to Downloads, or where the browser is set to ask).
function download(blob, filename) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url; a.download = filename
  document.body.appendChild(a); a.click(); a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 10000)
}

// Create PDF: the version, with this text, as a PDF, saved. Resolves to the file's name.
export async function createPdf(doc, version, content) {
  if (!content?.trim()) throw new Error('This version has no text to make a PDF of')
  const { blob, filename } = await makePdf(doc, version, content)
  download(blob, filename)
  return filename
}
