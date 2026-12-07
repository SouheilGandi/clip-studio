/** Transitions on a clip's joins, for the editor and its live preview. Same rules as the
 * backend's transitions.py (plan, zoom_steps): keep the two in sync. */
import type { CSSProperties } from 'react'
import type { CaptionStyle, JoinTransition } from '@/lib/types'

type Range = [number, number]
export type JumpStyle = 'zoom' | 'cut' | 'fade'
export interface Join { a: number; b: number; tr: JoinTransition; d: number; auto: boolean; zoom: boolean; hand: boolean }

export const JOIN_TRANSITIONS: { id: JoinTransition; label: string }[] = [
  { id: 'cut', label: 'Cut' }, { id: 'fade', label: 'Fade' }, { id: 'dip', label: 'Dip to black' },
  { id: 'swipe', label: 'Swipe' }, { id: 'zoom', label: 'Zoom blur' }, { id: 'flash', label: 'Flash' },
  { id: 'whip', label: 'Whip pan' }, { id: 'glitch', label: 'Glitch' }, { id: 'blur', label: 'Blur' }
]
export const TR = { d: 0.3, min: 0.2, max: 0.6, minXfade: 0.1, jumpZoom: 0.08 }

/** One entry per join between kept pieces of [start, end] after `cuts` (transitions.plan). */
export function joinPlan(keeps: Range[], manual: Range[] = [], style: Partial<CaptionStyle>,
  hand: { t: number; tr: JoinTransition; d: number }[] = []): Join[] {
  const jump: JumpStyle = style.jump_style ?? 'zoom'
  const mine: JoinTransition = style.join_transition ?? 'cut'
  const out: Join[] = []
  let zoomed = false
  for (let i = 0; i < keeps.length - 1; i++) {
    const a = keeps[i][1], b = keeps[i + 1][0]
    const auto = !manual.some(([x, y]) => x < b - 0.01 && y > a + 0.01)
    const h = hand.find((j) => a - 0.05 <= j.t && j.t <= b + 0.05)
    let tr: JoinTransition, d: number
    if (h) { tr = h.tr; d = h.d } else if (auto) { tr = jump === 'fade' ? 'fade' : 'cut'; d = TR.d } else { tr = mine; d = TR.d }
    if (tr !== 'cut') { d = Math.min(d, b - a); if (d < TR.minXfade) tr = 'cut' }
    if (tr === 'cut' && auto && jump === 'zoom' && !h) zoomed = !zoomed
    out.push({ a, b, tr, d: Math.round(d * 1000) / 1000, auto, zoom: zoomed, hand: !!h })
  }
  return out
}

/** The kept pieces of [start, end] once `cuts` are taken out (styles.keep_ranges). */
export function keepRanges(start: number, end: number, cuts: Range[]): Range[] {
  const out: Range[] = []
  let cur = start
  for (const [a, b] of cuts) { if (a > cur) out.push([cur, a]); cur = Math.max(cur, b) }
  if (end > cur) out.push([cur, end])
  return out
}

/** Preview: how the picture looks at source time t near a join (a hint of the export's transition). */
export function joinLook(joins: Join[], keeps: Range[], t: number): { zoom: number; css: CSSProperties; veil: string | null; veilOpacity: number } {
  let zoom = 1
  for (let i = 1; i < keeps.length; i++) if (t >= keeps[i][0] && joins[i - 1]?.zoom) zoom = 1 + TR.jumpZoom
  for (let i = 1; i < keeps.length && i <= joins.length; i++) {
    const j = joins[i - 1]
    if (j.tr === 'cut') continue
    // the transition plays half before the join point (end of the left piece) and half after (start of the right)
    const before = keeps[i - 1][1] - t, after = t - keeps[i][0]
    const h = j.d / 2
    let x: number | null = null    // -1 .. 0 .. 1 through the transition
    if (before >= 0 && before < h) x = -before / h
    else if (after >= 0 && after < h) x = after / h
    if (x == null) continue
    const k = 1 - Math.abs(x)      // 1 at the join, 0 at its ends
    switch (j.tr) {
      case 'fade': return { zoom, css: {}, veil: '#000', veilOpacity: k * 0.5 }
      case 'dip': return { zoom, css: {}, veil: '#000', veilOpacity: k }
      case 'flash': return { zoom, css: {}, veil: '#fff', veilOpacity: k }
      case 'zoom': return { zoom: zoom * (1 + 0.25 * k), css: { filter: `blur(${4 * k}px)` }, veil: null, veilOpacity: 0 }
      case 'blur': return { zoom, css: { filter: `blur(${10 * k}px)` }, veil: null, veilOpacity: 0 }
      case 'glitch': return { zoom, css: { filter: `contrast(${1 + k}) hue-rotate(${Math.round(90 * k)}deg)` }, veil: null, veilOpacity: 0 }
      case 'swipe': case 'whip': {
        // the old picture slides out to the left, the new one comes in from the right
        const amount = j.tr === 'whip' ? 35 : 100
        const shift = x < 0 ? -(1 + x) * amount : (1 - x) * amount
        return { zoom, css: { translate: `${Math.round(shift)}% 0`, filter: j.tr === 'whip' ? `blur(${6 * k}px)` : undefined }, veil: null, veilOpacity: 0 }
      }
    }
  }
  return { zoom, css: {}, veil: null, veilOpacity: 0 }
}
