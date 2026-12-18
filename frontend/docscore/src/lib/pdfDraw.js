// Draws what's on the page into a PDF (lib/documentPdf): real text in its own fonts, lines and pictures, not a
// photo of the page. The browser lays everything out (in the same fonts, so every word sits where it will in
// the PDF); this reads where each piece ended up and draws it there. Copied unchanged from blue's librarycore
// lib/pdfDraw, with its fonts (assets/pdf-fonts, with their licences).
//
// It draws what blue's documents, requirements map and flow chart are made of: text, backgrounds, borders
// (dashed and rounded), list bullets and numbers, links, pictures, and an SVG's paths with their arrow heads. No
// shadows, gradients or other shapes.
import regular from '../assets/pdf-fonts/open-sans-400-normal.ttf?url'
import italic from '../assets/pdf-fonts/open-sans-400-italic.ttf?url'
import semibold from '../assets/pdf-fonts/open-sans-600-normal.ttf?url'
import bold from '../assets/pdf-fonts/open-sans-700-normal.ttf?url'
import boldItalic from '../assets/pdf-fonts/open-sans-700-italic.ttf?url'
import mono from '../assets/pdf-fonts/source-code-pro-400-normal.ttf?url'

export const SANS = 'Library PDF', MONO = 'Library PDF Mono'

// ascent: how far the text's baseline is below the top of its line box, for a size of 1 (the font's own figure).
// (Medium text is in the semibold, as Windows shows it on screen.)
const FONTS = [
  { key: 'sans-400', url: regular, family: SANS, weight: '400', style: 'normal', ascent: 2189 / 2048 },
  { key: 'sans-400i', url: italic, family: SANS, weight: '400', style: 'italic', ascent: 2189 / 2048 },
  { key: 'sans-600', url: semibold, family: SANS, weight: '500 600', style: 'normal', ascent: 2189 / 2048 },
  { key: 'sans-700', url: bold, family: SANS, weight: '700', style: 'normal', ascent: 2189 / 2048 },
  { key: 'sans-700i', url: boldItalic, family: SANS, weight: '700', style: 'italic', ascent: 2189 / 2048 },
  { key: 'mono', url: mono, family: MONO, weight: '400', style: 'normal', ascent: 0.984 },
]

const PT = 0.75                                     // points in a CSS pixel
const PAGE = { width: 595.28, height: 841.89 }      // A4, in points
const MARGIN = { left: 34.4, top: 34 }

function base64(buffer) {
  const bytes = new Uint8Array(buffer)
  let text = ''
  for (let i = 0; i < bytes.length; i += 0x8000) text += String.fromCharCode(...bytes.subarray(i, i + 0x8000))
  return btoa(text)
}

let loading = null
// The fonts, given to the browser (to lay out with) and kept for the PDFs. Fetched once.
export function loadFonts() {
  loading ||= Promise.all(FONTS.map(async f => {
    const res = await fetch(f.url)
    if (!res.ok) throw new Error('The PDF fonts could not be loaded')
    const data = await res.arrayBuffer()
    document.fonts.add(await new FontFace(f.family, data.slice(0), { weight: f.weight, style: f.style }).load())
    return { ...f, data: base64(data) }
  })).catch(e => { loading = null; throw e })
  return loading
}

// 'rgb(1, 2, 3)' or 'rgba(1, 2, 3, 0.5)' as [r, g, b], a part-see-through one as it looks on white; null if it can't be seen.
export function colour(css) {
  const [r, g, b, a = 1] = (css?.match(/[\d.]+/g) || []).map(Number)
  if (b === undefined || a === 0) return null
  return [r, g, b].map(v => Math.round(v * a + 255 * (1 - a)))
}

const fontFor = cs => {
  if (cs.fontFamily.includes(MONO)) return 'mono'
  const weight = Number(cs.fontWeight) || 400
  const slanted = cs.fontStyle === 'italic' || cs.fontStyle === 'oblique'
  return weight >= 700 || (slanted && weight >= 500) ? (slanted ? 'sans-700i' : 'sans-700') : weight >= 500 ? 'sans-600' : slanted ? 'sans-400i' : 'sans-400'
}

const WORDS = /\s+|[^\s-]+-*|-+/g

// A text node as it's set: one entry per line it runs over, [{text, left, right, top, bottom, from, to}].
function lines(node) {
  const range = document.createRange()
  const text = node.data
  const rectsOf = (from, to) => {
    range.setStart(node, from); range.setEnd(node, to)
    return [...range.getClientRects()].filter(r => r.width > 0)
  }
  const whole = rectsOf(0, text.length)
  if (!whole.length) return []
  const pieces = []
  const add = (from, to) => {
    const rects = rectsOf(from, to)
    if (rects.length > 1 && to - from > 1) {        // broken across lines within the word
      for (let i = from; i < to; i++) add(i, i + 1)
    } else if (rects.length) pieces.push({ from, to, r: rects[0] })
  }
  if (whole.length === 1) pieces.push({ from: text.search(/\S|$/), to: text.length, r: rectsOf(text.search(/\S|$/), text.length)[0] || whole[0] })
  else for (const m of text.matchAll(WORDS)) add(m.index, m.index + m[0].length)
  const out = []
  for (const { from, to, r } of pieces) {
    const last = out[out.length - 1]
    if (last && Math.abs(last.top - r.top) < 2 && r.left >= last.right - 1) { last.to = to; last.right = r.right }
    else if (/\S/.test(text.slice(from, to))) out.push({ from, to, left: r.left, right: r.right, top: r.top, bottom: r.bottom })
  }
  return out.map(l => ({ ...l, text: text.slice(l.from, l.to) }))
}

// The pieces of an SVG path (M, L, Q, C with absolute places), as jsPDF's lines, and where and which way it ends.
export function pathSteps(d) {
  const steps = []
  let at = [0, 0], before = [0, 0]
  for (const [, op, args] of d.matchAll(/([MLQC])([^MLQCZ]*)/g)) {
    const n = (args.match(/-?[\d.]+(?:e-?\d+)?/g) || []).map(Number)
    const end = n.slice(-2)
    if (op === 'M') steps.push({ op: 'm', c: end })
    else if (op === 'L') steps.push({ op: 'l', c: end })
    else {                                          // a Q's one handle, as a C's two
      const c = op === 'C' ? n.slice(0, 4) : [0, 1].map(i => at[i] + (n[i] - at[i]) * 2 / 3).concat([0, 1].map(i => end[i] + (n[i] - end[i]) * 2 / 3))
      steps.push({ op: 'c', c: [...c, ...end] })
    }
    if (end[0] !== at[0] || end[1] !== at[1]) before = op === 'L' || op === 'M' ? at : n.slice(-4, -2)
    at = end
  }
  return { steps, end: at, angle: Math.atan2(at[1] - before[1], at[0] - before[0]) }
}

// What's drawn of `root`, in order, each measured from its top left: [{kind, top, bottom, draw(to)}]. `to`: {pdf,
// x(px), y(px), s} (a place on the page, and how many points a pixel is).
export function record(root) {
  const base = root.getBoundingClientRect()
  const ops = []
  const push = (kind, top, bottom, draw) => ops.push({ kind, top: top - base.top, bottom: bottom - base.top, draw })
  const X = v => v - base.left, Y = v => v - base.top

  const textAt = (text, cs, left, top, width) => {
    const size = parseFloat(cs.fontSize), font = fontFor(cs), fill = colour(cs.color) || [0, 0, 0]
    const baseline = top + Math.round(FONTS.find(f => f.key === font).ascent * size)
    const spacing = parseFloat(cs.letterSpacing) || 0
    const shown = cs.textTransform === 'uppercase' ? text.toUpperCase() : text
    push('text', top, top + size * 1.36, to => to.text(shown, { font, size, fill, spacing, x: X(left), y: Y(baseline), width }))
  }

  const drawText = node => {
    const parent = node.parentElement, cs = getComputedStyle(parent)
    if (cs.visibility === 'hidden' || !node.data.trim()) return
    for (const l of lines(node)) {
      const keep = /pre|break-spaces/.test(cs.whiteSpace)
      textAt((keep ? l.text.replace(/[\n\t]/g, ' ') : l.text.replace(/\s+/g, ' ')).replace(/\s+$/, ''), cs, l.left, l.top, l.right - l.left)
      const link = parent.closest('a[href]'), struck = parent.closest('s, del')
      const size = parseFloat(cs.fontSize), y = l.top + Math.round(FONTS[0].ascent * size)
      const rule = (at, css) => push('line', at, at + 1, to => to.line(X(l.left), Y(at), X(l.right), Y(at), colour(css), 0.8))
      if (struck) rule(y - size * 0.3, cs.color)
      if (parent.closest('u') || (link && getComputedStyle(link).textDecorationLine.includes('underline'))) rule(y + size * 0.13, cs.color)
      if (link) push('link', l.top, l.bottom, to => to.link(X(l.left), Y(l.top), l.right - l.left, l.bottom - l.top, link.href))
    }
  }

  const drawBox = (el, cs) => {
    if (cs.visibility === 'hidden') return
    const fill = colour(cs.backgroundColor)
    const sides = ['Top', 'Right', 'Bottom', 'Left'].map(s => ({
      w: cs[`border${s}Style`] === 'none' ? 0 : parseFloat(cs[`border${s}Width`]) || 0,
      c: cs[`border${s}Color`], dashed: cs[`border${s}Style`] === 'dashed',
    }))
    if (!fill && !sides.some(s => s.w && colour(s.c))) return
    for (const r of cs.display === 'inline' ? el.getClientRects() : [el.getBoundingClientRect()]) {
      if (!r.width && !r.height) continue
      const round = Math.min(parseFloat(cs.borderTopLeftRadius) || 0, r.width / 2, r.height / 2)
      const [t, right, , left] = sides
      // All round alike (or but for a thicker left edge, as a requirement's box has): one outline, then that edge.
      const outline = sides.slice(0, 3).every(s => s.w && s.w === t.w && s.c === right.c && s.dashed === t.dashed)
      push('box', r.top, r.bottom, to => {
        const box = [X(r.left), Y(r.top), r.width, r.height]
        if (fill) to.rect(...box, round, { fill })
        if (outline && left.w) {
          const h = t.w / 2
          to.rect(box[0] + h, box[1] + h, box[2] - t.w, box[3] - t.w, round, { stroke: colour(t.c), width: t.w, dashed: t.dashed })
          if (left.w !== t.w || left.c !== t.c) {
            to.line(box[0] + left.w / 2, box[1] + round / 2, box[0] + left.w / 2, box[1] + box[3] - round / 2, colour(left.c), left.w, left.dashed)
          }
          return
        }
        const [x, y, w, h] = box
        const ends = [[x, y, x + w, y], [x + w, y, x + w, y + h], [x, y + h, x + w, y + h], [x, y, x, y + h]]
        sides.forEach((s, i) => { if (s.w && colour(s.c)) to.line(...ends[i], colour(s.c), s.w, s.dashed) })
      })
    }
  }

  const drawMarker = (li, cs) => {
    if (cs.listStyleType === 'none') return
    const at = li.getBoundingClientRect()
    const walker = document.createTreeWalker(li, NodeFilter.SHOW_TEXT)
    let first = null
    while (!first && walker.nextNode()) first = lines(walker.currentNode)[0]
    const size = parseFloat(cs.fontSize), top = first && first.top < at.top + size * 3 ? first.top : at.top
    if (cs.listStyleType === 'decimal') {
      const items = [...li.parentElement.children].filter(c => c.tagName === 'LI')
      const text = `${(li.parentElement.start || 1) + items.indexOf(li)}.`
      textAt(text, cs, at.left - size * 0.4 - text.length * size * 0.5, top)
    } else {
      const y = top + FONTS[0].ascent * size - size * 0.32
      push('text', top, top + size * 1.36, to => to.dot(X(at.left - size * 0.75), Y(y), size * 0.18, colour(cs.color)))
    }
  }

  const drawSvg = svg => {
    const at = svg.getBoundingClientRect()
    for (const path of svg.querySelectorAll('path')) {
      if (path.closest('defs')) continue
      const cs = getComputedStyle(path), stroke = colour(cs.stroke), r = path.getBoundingClientRect()
      if (!stroke) continue
      const { steps, end, angle } = pathSteps(path.getAttribute('d') || '')
      const width = parseFloat(cs.strokeWidth) || 1
      const dash = cs.strokeDasharray === 'none' ? null : cs.strokeDasharray.match(/[\d.]+/g)?.map(Number)
      const marker = /#([^)"']+)/.exec(path.getAttribute('marker-end') || '')?.[1]
      const head = marker && svg.querySelector(`[id="${marker}"] path`)
      const headFill = head && colour(getComputedStyle(head).fill)
      const size = 7 * width
      push('line', r.top - size, r.bottom + size, to => {
        to.path(steps, X(at.left), Y(at.top), stroke, width, dash)
        if (headFill) to.arrow(X(at.left) + end[0], Y(at.top) + end[1], angle, size, headFill)
      })
    }
  }

  const drawPicture = img => {
    const r = img.getBoundingClientRect()
    if (r.width && r.height) push('picture', r.top, r.bottom, to => to.picture(img, X(r.left), Y(r.top), r.width, r.height))
  }

  // In the browser's order: what isn't positioned, then what is, by its z-index.
  const paint = el => {
    const later = []
    const visit = (node, own) => {
      if (node.nodeType === Node.TEXT_NODE) { drawText(node); return }
      if (node.nodeType !== Node.ELEMENT_NODE || node.tagName === 'STYLE') return
      const cs = getComputedStyle(node)
      if (cs.display === 'none') return
      if (!own && cs.position !== 'static') { later.push({ node, z: Number(cs.zIndex) || 0 }); return }
      if (node.tagName.toLowerCase() === 'svg') { drawSvg(node); return }
      drawBox(node, cs)
      if (node.tagName === 'IMG') { drawPicture(node); return }
      if (node.classList.contains('doc-picture-missing')) {
        const r = node.getBoundingClientRect()
        textAt(`[Picture: ${node.dataset.error}]`, cs, r.left, r.top)
        return
      }
      if (node.tagName === 'LI') drawMarker(node, cs)
      node.childNodes.forEach(child => visit(child))
    }
    visit(el, true)
    later.sort((a, b) => a.z - b.z).forEach(l => paint(l.node))
  }
  paint(root)
  return ops
}

// A picture, as a JPEG on white: at most 2,000 pixels across, as it's printed no larger.
function jpeg(img) {
  const scale = Math.min(1, 2000 / (img.naturalWidth || 1))
  const canvas = document.createElement('canvas')
  canvas.width = Math.max(1, Math.round(img.naturalWidth * scale)); canvas.height = Math.max(1, Math.round(img.naturalHeight * scale))
  const ctx = canvas.getContext('2d')
  ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, canvas.width, canvas.height)
  ctx.drawImage(img, 0, 0, canvas.width, canvas.height)
  return canvas.toDataURL('image/jpeg', 0.92)
}

// A character the fonts don't have (an arrow, a tick), drawn as the browser shows it.
const glyphs = new Map()
function glyph(char, fill) {
  const key = `${char}${fill}`
  if (!glyphs.has(key)) {
    const canvas = document.createElement('canvas'), ctx = canvas.getContext('2d'), size = 96
    ctx.font = `${size}px system-ui, sans-serif`
    const width = Math.ceil(ctx.measureText(char).width) || size
    canvas.width = width; canvas.height = size * 1.5
    ctx.font = `${size}px system-ui, sans-serif`
    ctx.fillStyle = `rgb(${fill})`
    ctx.fillText(char, 0, size * 1.1)
    glyphs.set(key, { data: canvas.toDataURL('image/png'), width: width / size })
  }
  return glyphs.get(key)
}

// A new PDF: page(ops, from, to, scale) draws what's between two heights (px) on a page of its own; finish(label,
// title) puts the footer on every page and gives the file (a Blob).
export async function newPdf() {
  const [{ jsPDF }, fonts] = await Promise.all([import('jspdf'), loadFonts()])
  const pdf = new jsPDF({ unit: 'pt', format: 'a4', compress: true })
  fonts.forEach(f => { pdf.addFileToVFS(`${f.key}.ttf`, f.data); pdf.addFont(`${f.key}.ttf`, f.key, 'normal') })
  const covered = new Map(fonts.map(f => { pdf.setFont(f.key, 'normal'); return [f.key, pdf.getFont().metadata.cmap.unicode.codeMap] }))
  let pages = 0

  function onPage(originY, scale) {
    const s = PT * scale
    const x = v => MARGIN.left + v * s, y = v => MARGIN.top + (v - originY) * s
    const pen = (stroke, width, dash) => {
      pdf.setDrawColor(...stroke); pdf.setLineWidth(width * s); pdf.setLineDashPattern(dash ? dash.map(d => d * s) : [], 0)
    }
    const dashes = width => [Math.max(3, width * 2), Math.max(2, width * 1.5)]
    return {
      text(text, { font, size, fill, spacing, x: left, y: base }) {
        pdf.setFont(font, 'normal'); pdf.setFontSize(size * s); pdf.setTextColor(...fill)
        const has = covered.get(font)
        let at = x(left), run = ''
        const flush = () => {
          if (!run) return
          pdf.text(run, at, y(base), spacing ? { charSpace: spacing * s } : undefined)
          at += pdf.getStringUnitWidth(run) * size * s + spacing * s * run.length
          run = ''
        }
        for (const char of text) {
          if (has[char.codePointAt(0)] !== undefined) { run += char; continue }
          flush()
          const g = glyph(char, fill)
          pdf.addImage(g.data, 'PNG', at, y(base) - size * s * 1.1, g.width * size * s, size * s * 1.5, `${char.codePointAt(0)}-${fill}`)
          at += g.width * size * s
        }
        flush()
      },
      line(x1, y1, x2, y2, stroke, width, dashed) {
        if (!stroke) return
        pen(stroke, width, dashed && dashes(width)); pdf.line(x(x1), y(y1), x(x2), y(y2))
      },
      rect(left, top, w, h, round, { fill, stroke, width, dashed }) {
        if (fill) pdf.setFillColor(...fill)
        if (stroke) pen(stroke, width, dashed && dashes(width))
        if (fill || stroke) pdf.roundedRect(x(left), y(top), w * s, h * s, round * s, round * s, fill ? 'F' : 'S')
      },
      dot(cx, cy, r, fill) { pdf.setFillColor(...(fill || [0, 0, 0])); pdf.circle(x(cx), y(cy), r * s, 'F') },
      path(steps, left, top, stroke, width, dash) {
        pen(stroke, width, dash)
        pdf.path(steps.map(({ op, c }) => ({ op, c: c.map((v, i) => (i % 2 ? y(v + top) : x(v + left))) }))).stroke()
      },
      arrow(tipX, tipY, angle, size, fill) {
        const spot = (along, across) => [tipX + Math.cos(angle) * along - Math.sin(angle) * across, tipY + Math.sin(angle) * along + Math.cos(angle) * across]
        const corners = [spot(size * 0.1, 0), spot(-size * 0.9, size / 2), spot(-size * 0.9, -size / 2)].map(([a, b]) => [x(a), y(b)])
        pdf.setFillColor(...fill); pdf.triangle(...corners.flat(), 'F')
      },
      picture(img, left, top, w, h) { pdf.addImage(jpeg(img), 'JPEG', x(left), y(top), w * s, h * s, undefined, 'FAST') },
      link(left, top, w, h, url) { pdf.link(x(left), y(top), w * s, h * s, { url }) },
    }
  }

  return {
    page(ops, from, to, scale = 1) {
      if (pages++) pdf.addPage()
      const here = ops.filter(o => o.bottom > from + 0.5 && o.top < to - 0.5)
      // From the first thing on the page, where nothing carries over from the page before.
      const start = here.some(o => o.top < from - 0.5) || !here.length ? from : Math.max(from, Math.min(...here.map(o => o.top)) - 1)
      const target = onPage(start, scale)
      pdf.saveGraphicsState()
      pdf.rect(0, MARGIN.top - 1, PAGE.width, (to - start) * PT * scale + 2, null)
      pdf.clip(); pdf.discardPath()
      here.forEach(o => { if (o.kind !== 'link' || (o.top >= from && o.bottom <= to)) o.draw(target) })
      pdf.restoreGraphicsState()
    },
    finish(label, title) {
      pdf.setProperties({ title })
      for (let i = 1; i <= pages; i++) {
        pdf.setPage(i)
        pdf.setFont('sans-400', 'normal'); pdf.setFontSize(7.5); pdf.setTextColor(100, 116, 139)
        pdf.text(pdf.splitTextToSize(label, 420).slice(0, 2), MARGIN.left, PAGE.height - 24)
        pdf.text(`Page ${i} of ${pages}`, PAGE.width - MARGIN.left, PAGE.height - 24, { align: 'right' })
      }
      return pdf.output('blob')
    },
  }
}
