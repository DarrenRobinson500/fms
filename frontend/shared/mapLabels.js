// How far the labels on a map reach, so its drawing can be made big enough to show them whole (SVG cuts off
// what is outside its viewBox). labels: [{ text, x, y, size }], where x, y is the start of the text's baseline
// in metres with y up, and size is the font size in metres. The width is an estimate: text cannot be measured
// before it is drawn, so each character is allowed a little more than it usually takes.
const CHAR_WIDTH = 0.65

export function labelBounds(labels) {
  return {
    maxX: Math.max(-Infinity, ...labels.map(l => l.x + String(l.text).length * l.size * CHAR_WIDTH)),
    maxY: Math.max(-Infinity, ...labels.map(l => l.y + l.size)),
    minY: Math.min(Infinity, ...labels.map(l => l.y - l.size * 0.3)),
  }
}
