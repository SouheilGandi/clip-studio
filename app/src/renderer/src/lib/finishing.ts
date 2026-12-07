/** Finishing touches for the editor and its preview: speed / volume of pieces, freeze frames,
 * colour. Same rules as the backend's finishing.py: keep them in sync. */
import type { CaptionStyle, ClipLayout } from '@/lib/types'

type Range = [number, number]
export type ColorFilter = 'none' | 'warm' | 'cool' | 'bw' | 'vivid' | 'vintage'
export const COLOR_FILTERS: { id: ColorFilter; label: string }[] = [
  { id: 'none', label: 'None' }, { id: 'warm', label: 'Warm' }, { id: 'cool', label: 'Cool' },
  { id: 'bw', label: 'Black & white' }, { id: 'vivid', label: 'Vivid' }, { id: 'vintage', label: 'Vintage' }
]
export const SPEEDS = [0.5, 0.75, 1, 1.25, 1.5, 2] as const
export interface TextBox { text: string; x: number; y: number; size: number; color: string; bg: string; font: string; s: number | null; e: number | null }
export const newText = (): TextBox => ({ text: 'Your text', x: 0.5, y: 0.3, size: 72, color: '#FFFFFF', bg: '#000000', font: '', s: null, e: null })

/** The pieces of [start, end] between split points (finishing.pieces). */
export function pieces(start: number, end: number, splits: number[] = []): Range[] {
  const pts = [start, ...splits.filter((t) => t > start + 0.05 && t < end - 0.05).sort((a, b) => a - b), end]
  return pts.slice(1).map((b, i) => [pts[i], b])
}

/** The value (speed / volume) of the piece holding source time t; 1 when none is set. */
export function valueAt(start: number, end: number, splits: number[] | undefined, items: { t: number; k: number }[] | undefined, t: number) {
  const p = pieces(start, end, splits).find(([a, b]) => t >= a && t <= b)
  if (!p) return 1
  return items?.find((x) => x.t >= p[0] && x.t <= p[1])?.k ?? 1
}

/** `items` with the piece `p` set to k (1 removes it). */
export function setPiece(items: { t: number; k: number }[] = [], p: Range, k: number) {
  const rest = items.filter((x) => !(x.t >= p[0] && x.t <= p[1]))
  return k === 1 ? rest : [...rest, { t: Math.round((p[0] + p[1]) / 2 * 1000) / 1000, k }].sort((a, b) => a.t - b.t)
}

/** Length of the export: kept pieces at their speeds, plus the freeze frames. */
export function outLength(keeps: Range[], layout: ClipLayout, start: number, end: number) {
  let n = 0
  for (const [a, b] of keeps) {
    const pts = [...new Set([a, b, start, end, ...(layout.splits ?? [])].filter((t) => t >= a && t <= b))].sort((x, y) => x - y)
    for (let i = 1; i < pts.length; i++) {
      const x = pts[i - 1], y = pts[i]
      const k = x >= start - 1e-6 && y <= end + 1e-6 ? valueAt(start, end, layout.splits, layout.speeds, (x + y) / 2) : 1
      n += (y - x) / k
    }
  }
  return n + (layout.freezes ?? []).filter((f) => f.t >= start && f.t <= end && keeps.some(([a, b]) => f.t >= a && f.t <= b)).reduce((s, f) => s + f.d, 0)
}

/** CSS filter close to the export's colour (finishing.color_filter). */
export function cssColor(style: Partial<CaptionStyle>): string {
  const b = style.brightness ?? 0, c = style.contrast ?? 0, s = style.saturation ?? 0
  const parts: string[] = []
  if (b) parts.push(`brightness(${(1 + b / 100 * 0.35).toFixed(3)})`)
  if (c) parts.push(`contrast(${(1 + c / 100 * 0.5).toFixed(3)})`)
  if (s) parts.push(`saturate(${(1 + s / 100).toFixed(3)})`)
  parts.push({ none: '', warm: 'sepia(0.22) saturate(1.1)', cool: 'hue-rotate(-12deg) saturate(0.95) brightness(1.02)',
    bw: 'grayscale(1)', vivid: 'saturate(1.35) contrast(1.08)', vintage: 'sepia(0.45) contrast(0.9) brightness(1.05)' }[style.color_filter ?? 'none'] ?? '')
  return parts.filter(Boolean).join(' ')
}
