/**
 * Framing geometry for the live preview. Mirrors backend engine.layout_filter / reframe.py,
 * so what the preview shows is what the export renders. All boxes are fractions (0-1) of the
 * source frame unless said otherwise.
 */
import type { CamBox, ClipLayout, Frame, Framing } from './api'

export const OUT_W = 1080
export const OUT_H = 1920
export const FIT_ZOOM = 1.3

/** Source size and the picture area inside black bars. */
export interface Src { W: number; H: number; bars: CamBox }
export type Win = [number, number, number, number] // x, y, w, h

const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v))

/** Width and height of the 9:16 window (fractions) at a zoom level. */
export function cropSize(src: Src, zoom = 1): [number, number] {
  const { W, H, bars } = src
  const z = Math.max(1, zoom)
  let ch = (bars.h * H) / z
  let cw = (ch * 9) / 16
  if (cw > bars.w * W) {
    cw = z > 1 ? (bars.w * W) / z : bars.w * W
    ch = (cw * 16) / 9
  }
  return [cw / W, ch / H]
}

/** Window for center mode or a manual frame (centre-based). */
export function staticWindow(src: Src, frame: Frame | null | undefined): Win {
  const { bars } = src
  const zoom = clamp(frame?.zoom ?? 1, 1, 4)
  const [cw, ch] = cropSize(src, zoom)
  const cx = frame?.x ?? bars.x + bars.w / 2
  const cy = frame?.y ?? bars.y + bars.h / 2
  const x = clamp(cx - cw / 2, bars.x, bars.x + bars.w - cw)
  const y = clamp(cy - ch / 2, bars.y, bars.y + bars.h - ch)
  return [Math.max(0, x), Math.max(0, y), cw, ch]
}

/** Face-follow window at source time t, from the camera path (steps at snaps, like the render). */
export function pathWindow(src: Src, f: Framing, t: number): Win {
  const [cw, ch] = cropSize(src)
  const p = f.path
  let cx = 0.5, cy = 0.5
  if (p.length) {
    const i = clamp(Math.floor((t - f.a) * f.fps), 0, p.length - 1)
    const j = Math.min(i + 1, p.length - 1)
    let k = clamp((t - p[i][0]) * f.fps, 0, 1)
    if (p[j][3]) k = 0
    cx = p[i][1] + (p[j][1] - p[i][1]) * k
    cy = p[i][2] + (p[j][2] - p[i][2]) * k
  }
  const { bars } = src
  const x = clamp(cx - cw / 2, bars.x, bars.x + bars.w - cw)
  const y = clamp(cy - ch * 0.42, bars.y, bars.y + bars.h - ch)
  return [Math.max(0, x), Math.max(0, y), cw, ch]
}

/** The 9:16 window for face / center modes. */
export function fillWindow(src: Src, layout: ClipLayout, framing: Framing | null, t: number): Win {
  if (layout.mode === 'face' && !layout.frame && framing) return pathWindow(src, framing, t)
  return staticWindow(src, layout.frame)
}

/** Split screen gameplay window (bottom panel's shape), moved / zoomed by the frame. */
export function gameWindow(src: Src, split: number, frame: Frame | null | undefined): Win {
  const { W, H, bars } = src
  const camH = Math.floor((OUT_H * clamp(split, 0.2, 0.7)) / 2) * 2
  const ar = OUT_W / (OUT_H - camH)
  const bw = bars.w * W, bh = bars.h * H
  const gw = Math.min(bw, bh * ar) / clamp(frame?.zoom ?? 1, 1, 4)
  const gh = gw / ar
  const cx = frame?.x != null ? frame.x * W : bars.x * W + bw / 2
  const cy = frame?.y != null ? frame.y * H : bars.y * H + bh / 2
  const x = clamp(cx - gw / 2, bars.x * W, bars.x * W + bw - gw)
  const y = clamp(cy - gh / 2, bars.y * H, bars.y * H + bh - gh)
  return [x / W, y / H, gw / W, gh / H]
}

/** Fit (blur) mode: the video's size and place on the 1080x1920 screen, in output pixels.
 *  fw x fh = the whole (bar-free) video scaled; the visible part is vw x vh from (cx, cy), drawn at ((OUT_W-vw)/2, oy). */
export function fitGeometry(src: Src, frame: Frame | null | undefined) {
  const { W, H, bars } = src
  const zoom = clamp(frame?.zoom ?? FIT_ZOOM, 0.5, 3)
  const fw = OUT_W * zoom
  const fh = (fw * bars.h * H) / (bars.w * W)
  const vw = Math.min(fw, OUT_W), vh = Math.min(fh, OUT_H)
  const cx = (fw - vw) * clamp(frame?.x ?? 0.5, 0, 1)
  const cy = (fh - vh) / 2
  const oy = clamp(clamp(frame?.y ?? 0.5, 0, 1) * OUT_H - vh / 2, 0, OUT_H - vh)
  return { zoom, fw, fh, vw, vh, cx, cy, oy }
}

/** Faces tracked at time t (nearest sample within 0.15 s), as [x, y, w, h] fractions. */
export function facesAt(f: Framing | null, t: number): Win[] {
  if (!f) return []
  const out: Win[] = []
  for (const tr of f.tracks) {
    let best: (typeof tr.f)[number] | null = null
    for (const p of tr.f) {
      if (Math.abs(p[0] - t) <= 0.15 && (!best || Math.abs(p[0] - t) < Math.abs(best[0] - t))) best = p
    }
    if (best) out.push([best[1], best[2], best[3], best[4]])
  }
  return out
}
