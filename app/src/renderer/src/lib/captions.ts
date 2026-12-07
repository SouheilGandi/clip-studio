/** Caption text logic shared by the editor's preview and panels: clean-up cuts (same rules as the backend's styles.cut_ranges), regrouping lines, hook emojis. */
import { CaptionLine, CaptionStyle, Loudness, SilenceStrength } from '@/lib/api'

const FILLERS = new Set(['um', 'umm', 'uh', 'uhh', 'uhm', 'erm', 'er', 'hmm', 'hm', 'mm', 'mhm', 'euh', 'heu', 'ehh'])

/** silence_strength -> [a pause longer than this is cut, breathing room kept on each side]. Same as styles.SILENCE. */
export const SILENCE: Record<SilenceStrength, [number, number]> = { gentle: [1.0, 0.25], normal: [0.6, 0.2], tight: [0.4, 0.15] }
const HOP = 0.05

export const isFiller = (w: string) => FILLERS.has(w.toLowerCase().replace(/[^\p{L}\p{N}_]/gu, ''))

/** The stretch of source the export renders for a clip: its range plus the lead-in/out pad,
 * never before the start of the video (as the backend's max(0, start - pad)). */
export function paddedRange(start: number, end: number, pad: number): [number, number] {
  return [Math.max(0, start - pad), end + pad]
}

type Word = { w: string; s: number; e: number }
type Range = [number, number]

const r6 = (x: number) => Math.round(x * 1e6) / 1e6
const frameRange = (l: Loudness, a: number, b: number): [number, number] =>
  [Math.max(0, Math.ceil(r6((a - l.t0) / l.hop))), Math.min(l.db.length, Math.floor(r6((b - l.t0) / l.hop)))]

/** numpy's default (linear) percentile, as styles.percentile. */
function percentile(v: number[], p: number) {
  const xs = [...v].sort((x, y) => x - y)
  const k = (xs.length - 1) * p / 100
  const f = Math.floor(k), c = Math.min(f + 1, xs.length - 1)
  return xs[f] + (xs[c] - xs[f]) * (k - f)
}

/** Loudness under which [start, end] counts as a pause (styles.quiet_level); null = the audio can't tell. */
export function quietLevel(l: Loudness | null | undefined, start: number, end: number): number | null {
  if (!l || !l.db.length) return null
  const [i0, i1] = frameRange(l, start, end)
  const frames = l.db.slice(i0, i1)
  if (frames.length < 10) return null
  const lo = percentile(frames, 10), hi = percentile(frames, 95)
  return hi - lo < 12 ? null : lo + 0.35 * (hi - lo)
}

/** Really quiet stretches of [a, b] (styles.quiet_runs): blips of 0.1 s or less don't break them. */
function quietRuns(l: Loudness, a: number, b: number, thr: number): Range[] {
  const [i0, i1] = frameRange(l, a, b)
  if (i1 <= i0) return []
  const quiet = l.db.slice(i0, i1).map((x) => x < thr)
  const n = quiet.length
  for (let i = 0; i < n;) {
    if (quiet[i]) { i++; continue }
    let j = i
    while (j < n && !quiet[j]) j++
    if (i > 0 && j < n && j - i <= 2) for (let k = i; k < j; k++) quiet[k] = true
    i = j
  }
  const runs: Range[] = []
  for (let i = 0; i < n;) {
    if (!quiet[i]) { i++; continue }
    let j = i
    while (j < n && quiet[j]) j++
    runs.push([l.t0 + (i0 + i) * l.hop, l.t0 + (i0 + j) * l.hop])
    i = j
  }
  return runs
}

function merge(cuts: Range[]): Range[] {
  const out: Range[] = []
  for (const [a, b] of [...cuts].sort((x, y) => x[0] - y[0] || x[1] - y[1])) {
    const last = out[out.length - 1]
    if (last && a <= last[1] + 0.05) last[1] = Math.max(last[1], b)
    else out.push([a, b])
  }
  return out
}

const total = (r: Range[]) => r.reduce((n, [a, b]) => n + b - a, 0)
const round3 = (r: Range[]): Range[] => r.map(([a, b]) => [Math.round(a * 1000) / 1000, Math.round(b * 1000) / 1000])

/** Parts of [start, end] the export cuts out: filler words and/or long pauses (only where the
 * audio is really quiet, when its loudness is known). Same rules as styles.cut_ranges in the
 * backend, so the preview skips exactly what the export removes. */
export function cutRanges(words: Word[], start: number, end: number, silence: boolean, fillers: boolean,
  strength: SilenceStrength = 'gentle', loud: Loudness | null = null): Range[] {
  if (!silence && !fillers) return []
  let ws = words.filter((w) => w.e > start && w.s < end).sort((a, b) => a.s - b.s)
  const cuts: Range[] = []
  if (fillers) {
    ws.filter((w) => isFiller(w.w)).forEach((w) => cuts.push([w.s, w.e]))
    ws = ws.filter((w) => !isFiller(w.w))
  }
  if (silence) {
    const [gap, margin] = SILENCE[strength] ?? SILENCE.gentle
    const thr = quietLevel(loud, start, end)
    let prev = start
    for (const w of [...ws, { w: '', s: end, e: end }]) {
      const gs = prev, ge = w.s
      if (ge - gs > gap) {
        const runs = thr != null && loud ? quietRuns(loud, gs, ge, thr) : [[gs, ge] as Range]
        for (const [a, b] of runs) {
          if (b - a <= gap) continue
          const lead = gs === start && a <= start + HOP ? 0 : margin
          const trail = ge === end && b >= end - HOP ? 0 : margin
          cuts.push([a + lead, b - trail])
        }
      }
      prev = Math.max(prev, w.e)
    }
  }
  const merged = merge(cuts.map(([a, b]) => [Math.max(start, a), Math.min(end, b)] as Range).filter(([a, b]) => b - a >= 0.08))
  return total(merged) > end - start - 1 ? [] : round3(merged)
}

/** The automatic clean-up cuts of [start, end] for a clip's style (the ones you restored included). */
export function autoCuts(words: Word[], start: number, end: number, style: CaptionStyle, loud: Loudness | null): Range[] {
  return cutRanges(words, start, end, !!style.cut_silence, !!style.cut_fillers, style.silence_strength ?? 'gentle', loud)
}

/** Is this automatic cut one you restored (styles.clip_cuts' `keep`)? */
export const isRestored = ([a, b]: Range, keep: number[] = []) => keep.some((t) => a - 0.05 <= t && t <= b + 0.05)

/** Everything the export cuts out of [start, end]: automatic cuts not restored + parts deleted by hand (styles.clip_cuts). */
export function clipCuts(auto: Range[], start: number, end: number, manual: Range[] = [], keep: number[] = []): Range[] {
  const a = auto.filter((c) => !isRestored(c, keep))
  const man = manual.map(([x, y]) => [Math.max(start, x), Math.min(end, y)] as Range).filter(([x, y]) => y - x >= 0.05)
  let merged = merge([...a, ...man])
  if (total(merged) > end - start - 1) {
    merged = merge(man)
    if (total(merged) > end - start - 1) return []
  }
  return round3(merged)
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
