/** Caption text logic shared by the editor's preview and panels: clean-up cuts (same rules as the backend's styles.cut_ranges), regrouping lines, hook emojis. */
import { CaptionLine } from '@/lib/api'

const FILLERS = new Set(['um', 'umm', 'uh', 'uhh', 'uhm', 'erm', 'er', 'hmm', 'hm', 'mm', 'mhm', 'euh', 'heu', 'ehh'])

const SILENCE_GAP = 0.6

const CUT_MARGIN = 0.12

export const isFiller = (w: string) => FILLERS.has(w.toLowerCase().replace(/[^\p{L}\p{N}_]/gu, ''))

/** The stretch of source the export renders for a clip: its range plus the lead-in/out pad,
 * never before the start of the video (as the backend's max(0, start - pad)). */
export function paddedRange(start: number, end: number, pad: number): [number, number] {
  return [Math.max(0, start - pad), end + pad]
}

/** Parts of [start, end] the export cuts out: filler words and/or long pauses.
 * Same rules as styles.cut_ranges in the backend, so the preview skips exactly what the export removes. */
export function cutRanges(words: { w: string; s: number; e: number }[], start: number, end: number,
  silence: boolean, fillers: boolean): [number, number][] {
  if (!silence && !fillers) return []
  let ws = words.filter((w) => w.e > start && w.s < end).sort((a, b) => a.s - b.s)
  const cuts: [number, number][] = []
  if (fillers) {
    ws.filter((w) => isFiller(w.w)).forEach((w) => cuts.push([w.s, w.e]))
    ws = ws.filter((w) => !isFiller(w.w))
  }
  if (silence) {
    let prev = start
    for (const w of [...ws, { w: '', s: end, e: end }]) {
      const lead = prev === start ? 0 : CUT_MARGIN
      const trail = w.s === end ? 0 : CUT_MARGIN
      if (w.s - prev > SILENCE_GAP) cuts.push([prev + lead, w.s - trail])
      prev = Math.max(prev, w.e)
    }
  }
  const sorted = cuts.map(([a, b]) => [Math.max(start, a), Math.min(end, b)] as [number, number])
    .filter(([a, b]) => b - a >= 0.08).sort((x, y) => x[0] - y[0])
  const merged: [number, number][] = []
  for (const [a, b] of sorted) {
    const last = merged[merged.length - 1]
    if (last && a <= last[1] + 0.05) last[1] = Math.max(last[1], b)
    else merged.push([a, b])
  }
  if (merged.reduce((n, [a, b]) => n + b - a, 0) > end - start - 1) return []
  return merged
}

/** Regroup caption lines to `n` words per line, the same way the backend makes automatic lines:
 * a line also ends at punctuation or a pause longer than 0.6 s. Word timings are kept. */
export function rechunk(lines: CaptionLine[], n: number): CaptionLine[] {
  const words = lines.flatMap(wordsOf)
  const out: CaptionLine[] = []
  let cur: typeof words = []
  words.forEach((w, i) => {
    cur.push(w)
    const gap = i + 1 < words.length ? words[i + 1].s - w.e : 9
    if (cur.length >= n || /[.?!,;:]$/.test(w.w) || gap > 0.6) { out.push(toLine(cur)); cur = [] }
  })
  if (cur.length) out.push(toLine(cur))
  return out
}

function toLine(ws: { w: string; s: number; e: number }[]): CaptionLine {
  return { s: Math.round(ws[0].s * 100) / 100, e: Math.round(ws[ws.length - 1].e * 100) / 100,
    text: ws.map((x) => x.w).join(' '), words: ws }
}

export function wordsOf(line: CaptionLine) {
  if (line.words?.length && line.words.map((w) => w.w).join(' ') === line.text) return line.words
  const parts = line.text.split(/\s+/).filter(Boolean)
  const step = Math.max(0.05, (line.e - line.s) / Math.max(1, parts.length))
  return parts.map((w, i) => ({ w, s: line.s + i * step, e: line.s + (i + 1) * step }))
}

/**
 * Live 9:16 preview: the source video drawn on a canvas with the layout (face-follow uses the
 * real camera path from the framing analysis), and the captions, hook title and logo drawn on
 * top with HTML, at the same sizes and positions as the render.
 * With onLayout: drag the picture to reframe it, scroll to zoom; in split screen the top drags
 * the webcam and the bottom the gameplay. With pickFace: click a face to follow that person.
 */
const EMOJI = /(?:\p{Regional_Indicator}{2}|\p{Extended_Pictographic}(?:\uFE0F|\u20E3|[\u{1F3FB}-\u{1F3FF}]|\u200D\p{Extended_Pictographic}\uFE0F?)*)/gu

/** The hook title's emojis and words (the export shows the emojis as a row above the words). */
export function splitHook(title: string) {
  const emojis = (title.match(EMOJI) ?? []).join('')
  return { emojis, words: title.replace(EMOJI, '').replace(/\s+/g, ' ').trim() }
}
