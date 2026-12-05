import { useEffect, useMemo, useRef, useState } from 'react'
import { Check as Check2, FolderOpen, ImagePlus, Loader2, Music, Pause, Play, Plus, RotateCcw, ScanFace, Trash2, X } from 'lucide-react'
import { Api, CamBox, Media, CaptionLine, CaptionStyle, ClipLayout, ClipLook, Frame, FontInfo, Framing, LayoutMode, MotionMode, Overlay, SfxName, ShotMode, StylePreset } from '@/lib/api'
import { facesAt, fillWindow, fitGeometry, FIT_ZOOM, gameWindow, OUT_H, OUT_W, Spec, specAt, Src, Win } from '@/lib/framing'
import { cn, fmtTime } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Input, Label, Select } from '@/components/ui/field'

const LOGO_MARGIN = 48

/** Loads every app font into the page once, so the preview uses the same fonts as the render. */
let fontsLoaded: Promise<FontInfo[]> | null = null
export function useFonts(api: Api) {
  const [fonts, setFonts] = useState<FontInfo[]>([])
  useEffect(() => {
    if (!fontsLoaded) {
      fontsLoaded = api.fonts().then(async (list) => {
        await Promise.all(list.map(async (f) => {
          try {
            const face = new FontFace(f.name, `url(${api.fontUrl(f.file)})`)
            document.fonts.add(await face.load())
          } catch { /* a broken font file: the preview falls back */ }
        }))
        return list
      }).catch(() => { fontsLoaded = null; return [] })
    }
    fontsLoaded.then(setFonts)
  }, [api])
  return fonts
}

export function usePresets(api: Api) {
  const [presets, setPresets] = useState<StylePreset[]>([])
  useEffect(() => { api.styles().then((s) => setPresets(s.presets)).catch(() => {}) }, [api])
  return presets
}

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

function wordsOf(line: CaptionLine) {
  if (line.words?.length && line.words.map((w) => w.w).join(' ') === line.text) return line.words
  const parts = line.text.split(/\s+/).filter(Boolean)
  const step = Math.max(0.05, (line.e - line.s) / Math.max(1, parts.length))
  return parts.map((w, i) => ({ w, s: line.s + i * step, e: line.s + (i + 1) * step }))
}

const clampN = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v))

/** Source size + bars for the geometry helpers: from the framing analysis, else the video itself. */
function srcOf(v: HTMLVideoElement, framing: Framing | null): Src {
  return framing ? { W: framing.W, H: framing.H, bars: framing.bars } : { W: v.videoWidth, H: v.videoHeight, bars: { x: 0, y: 0, w: 1, h: 1 } }
}

let blurBuf: HTMLCanvasElement | null = null
function blurCanvas(w: number, h: number) {
  if (!blurBuf) blurBuf = document.createElement('canvas')
  if (blurBuf.width !== w) blurBuf.width = w
  if (blurBuf.height !== h) blurBuf.height = h
  return blurBuf
}

/** Draws one frame of the layout onto the canvas, exactly like the export (engine.layout_filter). */
function drawLayout(ctx: CanvasRenderingContext2D, v: HTMLVideoElement, layout: ClipLayout, framing: Framing | null, t: number) {
  const vw = v.videoWidth, vh = v.videoHeight
  const W = ctx.canvas.width, H = ctx.canvas.height
  const src = srcOf(v, framing)
  const b = src.bars
  const spec = specAt(layout, framing, t)
  ctx.filter = 'none'
  if (spec.mode === 'split' && layout.cam) {
    const cam = layout.cam
    const camH = Math.round(H * layout.split)
    const bw = cam.w * vw, bh = cam.h * vh
    const sc = Math.max(W / bw, camH / bh)
    const sw = W / sc, sh = camH / sc
    ctx.drawImage(v, cam.x * vw + (bw - sw) / 2, cam.y * vh + (bh - sh) / 2, sw, sh, 0, 0, W, camH)
    const [gx, gy, gw, gh] = gameWindow(src, layout.split, spec.frame)
    ctx.drawImage(v, gx * vw, gy * vh, gw * vw, gh * vh, 0, camH, W, H - camH)
  } else if (spec.mode === 'duo' && spec.shot?.duo) {
    spec.shot.duo.forEach(([x, y, w, h], i) => ctx.drawImage(v, x * vw, y * vh, w * vw, h * vh, 0, (i * H) / 2, W, H / 2))
  } else if (spec.mode === 'blur') {
    const g = fitGeometry(src, spec.frame)
    const k = W / OUT_W
    const bg = layout.bg ?? 'blur'
    if (bg === 'blur') {
      // blur by drawing tiny and scaling up: a canvas blur filter on every frame was the
      // slowest part of the preview
      const sc = Math.max(W / (b.w * vw), H / (b.h * vh))
      const dw = b.w * vw * sc, dh = b.h * vh * sc
      const small = blurCanvas(Math.max(8, Math.round(W / 24)), Math.max(8, Math.round(H / 24)))
      const sctx = small.getContext('2d')!
      sctx.imageSmoothingEnabled = true
      sctx.drawImage(v, b.x * vw, b.y * vh, b.w * vw, b.h * vh, 0, 0, small.width, small.height)
      ctx.imageSmoothingEnabled = true
      ctx.drawImage(small, (W - dw) / 2 - 20, (H - dh) / 2 - 20, dw + 40, dh + 40)
      ctx.fillStyle = 'rgba(0,0,0,0.12)'
      ctx.fillRect(0, 0, W, H)
    } else {
      ctx.fillStyle = bg === 'color' ? (layout.bg_color ?? '#101014') : '#000'
      ctx.fillRect(0, 0, W, H)
    }
    const sx = b.x * vw + (g.cx / g.fw) * b.w * vw
    const sy = b.y * vh + (g.cy / g.fh) * b.h * vh
    const sw = (g.vw / g.fw) * b.w * vw
    const sh = (g.vh / g.fh) * b.h * vh
    ctx.drawImage(v, sx, sy, sw, sh, ((OUT_W - g.vw) / 2) * k, g.oy * k, g.vw * k, g.vh * k)
  } else {
    const [x, y, w, h] = fillWindow(src, spec, framing, t)
    ctx.drawImage(v, x * vw, y * vh, w * vw, h * vh, 0, 0, W, H)
    if (spec.mode === 'pip' && layout.cam) {
      // webcam bubble, same size / corner / shape as the render (engine.seg_chain pip)
      const pp = { shape: 'rounded', pos: 'tr', size: 0.38, ...(layout.pip ?? {}) }
      const k = W / OUT_W
      let { x: cx, y: cy, w: cw, h: ch } = layout.cam
      const bw = Math.round(OUT_W * clampN(pp.size, 0.2, 0.6) / 2) * 2
      let bh = bw
      if (pp.shape === 'circle') {
        const side = Math.min(cw * vw, ch * vh)
        cx = cx + (cw - side / vw) / 2; cy = cy + (ch - side / vh) / 2; cw = side / vw; ch = side / vh
      } else bh = Math.round((bw * ch * vh) / (cw * vw) / 2) * 2
      const ox = (pp.pos === 'tl' || pp.pos === 'bl' ? 44 : OUT_W - bw - 44) * k
      const oy = (pp.pos === 'tl' || pp.pos === 'tr' ? 200 : OUT_H - bh - 420) * k
      ctx.save()
      ctx.beginPath()
      if (pp.shape === 'circle') ctx.arc(ox + (bw * k) / 2, oy + (bh * k) / 2, (bw * k) / 2, 0, Math.PI * 2)
      else ctx.roundRect(ox, oy, bw * k, bh * k, bw * 0.08 * k)
      ctx.clip()
      ctx.drawImage(v, cx * vw, cy * vh, cw * vw, ch * vh, ox, oy, bw * k, bh * k)
      ctx.restore()
    }
  }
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

export function LivePreview({ api, media, campaignId, logoVersion, start, end, title, look, style, captions, width = 270,
  layout, overlays, onOverlays, selectedOverlay, onSelectOverlay, cuts = [], framing = null, onLayout, pickFace = false, onTime, motion, seekRef }: {
  api: Api; media: Media; campaignId: number | null; logoVersion?: number
  start: number; end: number; title: string; look: ClipLook; style: CaptionStyle; captions: CaptionLine[]; width?: number
  layout: ClipLayout; overlays: Overlay[]; onOverlays?: (o: Overlay[]) => void
  selectedOverlay?: number | null; onSelectOverlay?: (i: number | null) => void
  cuts?: [number, number][]
  framing?: Framing | null
  onLayout?: (l: ClipLayout) => void
  pickFace?: boolean
  onTime?: (t: number) => void
  /** zoom punches, sound effects and music, played live */
  motion?: MotionPreview
  /** set to a function that moves the playhead (source seconds), e.g. for caption clicks */
  seekRef?: React.MutableRefObject<((t: number) => void) | null>
}) {
  const cutsRef = useRef(cuts)
  cutsRef.current = cuts
  const live = useRef({ layout, framing, pickFace })
  live.current = { layout, framing, pickFace }
  const video = useRef<HTMLVideoElement>(null)
  const canvas = useRef<HTMLCanvasElement>(null)
  const [t, setT] = useState(start)
  const [playing, setPlaying] = useState(false)
  const k = width / OUT_W
  const height = Math.round(width * OUT_H / OUT_W)
  const [s0, s1] = paddedRange(start, end, look.pad)
  // sharp canvas: as many pixels as the screen shows (not a fixed 360x640)
  const dpr = typeof window !== 'undefined' ? Math.min(2, window.devicePixelRatio || 1) : 1
  const cw = Math.round(width * dpr), ch = Math.round(height * dpr)
  const onTimeRef = useRef(onTime)
  onTimeRef.current = onTime
  const lastTime = useRef(0)

  // The editor plays a light 720p copy of the clip's range (+ padding), not the original
  // download (often 4K and hours long): decoding that 60 times a second made the screen lag and
  // the sound drift. Times in the copy start at `from`, so every read/seek goes through base.
  const jobId = media.key // which video is playing (a project's source, or an edit's own video)
  const [proxy, setProxy] = useState<{ job: string; url: string; from: number; to: number } | null>(null)
  const prox = proxy && proxy.job === jobId ? proxy : null
  const base = useRef(0)
  base.current = prox ? prox.from : 0
  const now = () => (video.current ? video.current.currentTime + base.current : s0)
  const seek = (time: number) => {
    const v = video.current
    if (v) v.currentTime = Math.max(0, time - base.current)
  }
  const resume = useRef<{ t: number; play: boolean } | null>(null)
  // the original is only played if the copy can't be made (or takes over 15 s the first time)
  const [fallbackJob, setFallbackJob] = useState<string | null>(null)
  const useOriginal = !prox && fallbackJob === jobId
  useEffect(() => {
    if (prox) return
    const id = setTimeout(() => setFallbackJob(jobId), 15000)
    return () => clearTimeout(id)
  }, [jobId, !!prox]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (prox && prox.from <= Math.max(0, s0 - 0.5) && prox.to >= s1 - 0.05) return
    let gone = false
    const id = setTimeout(() => {
      media.preview(s0, s1).then((p) => {
        if (gone) return
        const v = video.current
        resume.current = { t: now(), play: !!v && !v.paused }
        setProxy({ job: jobId, ...p })
      }).catch(() => setFallbackJob(jobId))
    }, prox ? 700 : 0) // while trimming, wait until the handle rests
    return () => { gone = true; clearTimeout(id) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jobId, s0, s1, prox?.url])
  const onLoaded = () => {
    const r = resume.current
    resume.current = null
    const at = r ? Math.min(Math.max(r.t, s0), s1) : s0
    seek(at); setT(at)
    if (r?.play) video.current?.play().catch(() => {})
  }

  useMotionSound(api, video, base, motion, s0, s1, cuts, look.words ?? [])

  // keep the video inside the clip range
  useEffect(() => {
    if (!video.current) return
    seek(s0)
    setT(s0)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [s0, jobId])

  // redraw only when the frame or the look changed (it redrew the same paused frame 60x a second)
  const drawn = useRef(-1)
  const dirty = useRef(true)
  // only a change of what is drawn (or a resized, hence cleared, canvas) forces a redraw: the
  // 20-a-second caption updates re-render this component and must not redraw the frame each time
  useEffect(() => { dirty.current = true }, [layout, framing, pickFace, width])
  const shownT = useRef(-1)

  useEffect(() => {
    let raf = 0
    const draw = () => {
      const v = video.current
      const c = canvas.current
      if (v && c && v.readyState >= 2) {
        let tt = v.currentTime + base.current
        if (tt >= s1) { seek(s0); tt = s0 }
        // skip what the export will cut (pauses, filler words)
        const cut = cutsRef.current.find(([a, b]) => tt >= a && tt < b - 0.02)
        if (cut) { seek(cut[1]); tt = cut[1] }
        if (tt !== drawn.current || dirty.current) {
          drawn.current = tt
          dirty.current = false
          const ctx = c.getContext('2d')!
          ctx.imageSmoothingQuality = 'high'
          const { layout: lay, framing: fr, pickFace: pick } = live.current
          drawLayout(ctx, v, lay, fr, tt)
          const spec = specAt(lay, fr, tt)
          if (pick && ['face', 'center', 'action'].includes(spec.mode)) {
            // outline every face in view, so one can be clicked
            const [x, y, w, h] = fillWindow(srcOf(v, fr), spec, fr, tt)
            ctx.lineWidth = Math.max(2, c.width / 180)
            ctx.strokeStyle = '#FFE500'
            for (const [fx, fy, fw, fh] of facesAt(fr, tt)) {
              ctx.strokeRect(((fx - x) / w) * c.width, ((fy - y) / h) * c.height, (fw / w) * c.width, (fh / h) * c.height)
            }
          }
        }
        // captions, title and progress follow at 20 updates a second, enough for word highlights
        if (Math.abs(tt - shownT.current) >= 0.05 || (v.paused && tt !== shownT.current)) {
          shownT.current = tt
          setT(tt)
        }
        if (onTimeRef.current && Math.abs(tt - lastTime.current) > 0.25) {
          lastTime.current = tt
          onTimeRef.current(tt)
        }
      }
      raf = requestAnimationFrame(draw)
    }
    raf = requestAnimationFrame(draw)
    return () => cancelAnimationFrame(raf)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [s0, s1])

  // ------------------------------------------------------------ reframing with the mouse
  const dragged = useRef(false)
  const panelAt = (clientY: number, spec: Spec) => {
    const r = canvas.current!.getBoundingClientRect()
    return spec.mode === 'split' && (clientY - r.top) / r.height < live.current.layout.split ? 'cam' : 'main'
  }
  const specNow = (): Spec | null => {
    const v = video.current
    if (!v || !v.videoWidth) return null
    return specAt(live.current.layout, live.current.framing, now())
  }
  const fillNow = (): Win | null => {
    const v = video.current
    const spec = specNow()
    if (!v || !spec) return null
    return fillWindow(srcOf(v, live.current.framing), spec, live.current.framing, now())
  }
  /** Store a framing: per shot when the shot is followed / Auto, else for the whole clip. */
  const withFrame = (lay: ClipLayout, spec: Spec, frame: Frame): ClipLayout => {
    if (spec.perShot && spec.shot) {
      const id = spec.shot.id
      return { ...lay, subject: lay.subject, shots: { ...(lay.shots ?? {}), [id]: { ...(lay.shots?.[id] ?? {}), frame } } }
    }
    return { ...lay, frame }
  }

  const onPointerDown = (e: React.PointerEvent) => {
    dragged.current = false
    if (!onLayout || e.button !== 0) return
    const v = video.current
    const spec0 = specNow()
    if (!v || !spec0) return
    const r = canvas.current!.getBoundingClientRect()
    const x0 = e.clientX, y0 = e.clientY
    const lay0 = live.current.layout
    const src = srcOf(v, live.current.framing)
    const panel = panelAt(e.clientY, spec0)
    const win0 = fillNow()
    const move = (ev: PointerEvent) => {
      const dx = (ev.clientX - x0) / r.width, dy = (ev.clientY - y0) / r.height
      if (!dragged.current && Math.hypot(ev.clientX - x0, ev.clientY - y0) < 4) return
      dragged.current = true
      if (spec0.mode === 'duo') return
      if (spec0.mode === 'split' && lay0.cam && panel === 'cam') {
        const c = lay0.cam
        onLayout({ ...lay0, cam: { ...c, x: clampN(c.x - dx * c.w, 0, 1 - c.w), y: clampN(c.y - (dy / lay0.split) * c.h, 0, 1 - c.h) } })
      } else if (spec0.mode === 'split') {
        const [gx, gy, gw, gh] = gameWindow(src, lay0.split, spec0.frame)
        onLayout(withFrame(lay0, spec0, { x: gx + gw / 2 - dx * gw, y: gy + gh / 2 - (dy / (1 - lay0.split)) * gh, zoom: spec0.frame?.zoom ?? 1 }))
      } else if (spec0.mode === 'blur') {
        const g = fitGeometry(src, spec0.frame)
        const fx = g.fw > g.vw ? clampN((spec0.frame?.x ?? 0.5) - (dx * OUT_W) / (g.fw - g.vw), 0, 1) : 0.5
        onLayout(withFrame(lay0, spec0, { x: fx, y: clampN((spec0.frame?.y ?? 0.5) + dy, 0, 1), zoom: g.zoom }))
      } else if (win0) {
        const [x, y, w, h] = win0
        onLayout(withFrame(lay0, spec0, { x: x + w / 2 - dx * w, y: y + h / 2 - dy * h, zoom: spec0.frame?.zoom ?? 1 }))
      }
    }
    const up = () => { window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up) }
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', up)
  }

  // scroll to zoom (native listener: React's wheel listener is passive and can't stop the page scrolling)
  useEffect(() => {
    const c = canvas.current
    if (!c || !onLayout) return
    const onWheel = (e: WheelEvent) => {
      const v = video.current
      const spec = specNow()
      if (!v || !spec || spec.mode === 'duo') return
      e.preventDefault()
      const f = e.deltaY < 0 ? 1.08 : 1 / 1.08
      const lay = live.current.layout
      const src = srcOf(v, live.current.framing)
      if (spec.mode === 'split' && lay.cam && panelAt(e.clientY, spec) === 'cam') {
        const c0 = lay.cam
        const w = clampN(c0.w / f, 0.05, 1), h = clampN(c0.h / f, 0.05, 1)
        onLayout({ ...lay, cam: { x: clampN(c0.x + (c0.w - w) / 2, 0, 1 - w), y: clampN(c0.y + (c0.h - h) / 2, 0, 1 - h), w, h } })
      } else if (spec.mode === 'split') {
        const [gx, gy, gw, gh] = gameWindow(src, lay.split, spec.frame)
        onLayout(withFrame(lay, spec, { x: gx + gw / 2, y: gy + gh / 2, zoom: clampN((spec.frame?.zoom ?? 1) * f, 1, 4) }))
      } else if (spec.mode === 'blur') {
        onLayout(withFrame(lay, spec, { x: spec.frame?.x ?? 0.5, y: spec.frame?.y ?? 0.5, zoom: clampN((spec.frame?.zoom ?? FIT_ZOOM) * f, 0.6, 3) }))
      } else {
        // a followed shot keeps following, just closer; a fixed one zooms around its centre
        const follows = (spec.mode === 'face' || spec.mode === 'action') && spec.frame?.x == null
        const win = fillNow()
        if (!win) return
        const zoom = clampN((spec.frame?.zoom ?? 1) * f, 1, 4)
        onLayout(withFrame(lay, spec, follows ? { x: null, y: null, zoom } : { x: win[0] + win[2] / 2, y: win[1] + win[3] / 2, zoom }))
      }
    }
    c.addEventListener('wheel', onWheel, { passive: false })
    return () => c.removeEventListener('wheel', onWheel)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [!!onLayout, onLayout])

  const onCanvasClick = (e: React.MouseEvent) => {
    if (dragged.current) { dragged.current = false; return }
    const v = video.current
    const spec = specNow()
    if (pickFace && onLayout && v && spec && ['face', 'center', 'action'].includes(spec.mode)) {
      const win = fillNow()
      if (!win) return
      const r = canvas.current!.getBoundingClientRect()
      const x = win[0] + ((e.clientX - r.left) / r.width) * win[2]
      const y = win[1] + ((e.clientY - r.top) / r.height) * win[3]
      const lay = live.current.layout
      // follow that person: their shot goes back to following (drops a locked framing)
      const shots = { ...(lay.shots ?? {}) }
      if (spec.shot && shots[spec.shot.id]) shots[spec.shot.id] = { ...shots[spec.shot.id], frame: undefined, mode: spec.mode === 'face' ? undefined : 'face' }
      else if (spec.shot && spec.mode !== 'face') shots[spec.shot.id] = { mode: 'face' }
      onLayout({ ...lay, mode: lay.mode === 'auto' ? 'auto' : 'face', frame: null, shots, subject: { t: now(), x, y } })
      return
    }
    toggle()
  }

  const toggle = () => {
    const v = video.current
    if (!v) return
    if (v.paused) {
      const at = now()
      if (at < s0 || at >= s1) seek(s0)
      v.play().catch(() => {}); setPlaying(true)
    } else {
      v.pause(); setPlaying(false)
    }
  }

  // Space plays / pauses, arrows jump 2 s (not while typing); captions can move the playhead
  const keys = useRef({ toggle, seek, s0, s1 })
  keys.current = { toggle, seek, s0, s1 }
  useEffect(() => {
    const jump = (x: number) => {
      const k = keys.current
      const at = Math.min(Math.max(x, k.s0), k.s1 - 0.05)
      k.seek(at); setT(at)
    }
    if (seekRef) seekRef.current = jump
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement | null
      if (e.ctrlKey || e.metaKey || e.altKey || e.shiftKey || !el) return
      if (el.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT', 'BUTTON'].includes(el.tagName)) return
      const v = video.current
      if (!v) return
      if (e.code === 'Space') { e.preventDefault(); keys.current.toggle() }
      else if (e.key === 'ArrowLeft') { e.preventDefault(); jump(v.currentTime + base.current - 2) }
      else if (e.key === 'ArrowRight') { e.preventDefault(); jump(v.currentTime + base.current + 2) }
    }
    window.addEventListener('keydown', onKey)
    return () => { window.removeEventListener('keydown', onKey); if (seekRef) seekRef.current = null }
  }, [seekRef])

  const line = look.show_captions ? captions.find((c) => t >= c.s && t < c.e + 0.15) : undefined
  const words = line ? wordsOf(line).filter((w) => !(style.cut_fillers && isFiller(w.w))) : []
  const active = words.findIndex((w, i) => t >= w.s && t < (words[i + 1]?.s ?? w.e + 0.15))
  const showTitle = look.show_title && title && t - s0 < style.title_duration
  const card = (look.cards ?? []).find((c) => t >= c.t && t < c.t + 1.2)
  const hook = splitHook(title)
  const logo = look.logo && campaignId != null ? look.logo : null
  const [logoAspect, setLogoAspect] = useState(0) // logo height / width, known once the image loads

  // captions on the seam in two-panel layouts, like the export
  // (one position for the whole clip, when most of it has two panels, as engine.render_clip decides)
  const seamPos = useMemo(() => {
    if (layout.seam === false || s1 <= s0) return null
    const n = 60
    let two = 0, duo = 0
    for (let i = 0; i < n; i++) {
      const m = specAt(layout, framing, s0 + ((i + 0.5) * (s1 - s0)) / n).mode
      if (m === 'split' || m === 'duo') two++
      if (m === 'duo') duo++
    }
    if (two <= n / 2) return null
    return duo > two / 2 ? 50 : Math.round(Math.min(0.7, Math.max(0.2, layout.split)) * 1000) / 10
  }, [layout, framing, s0, s1])
  const capPos = seamPos ?? style.position
  const capStyle: React.CSSProperties = {
    fontFamily: `"${style.font}", sans-serif`,
    fontSize: style.size * k,
    color: style.color,
    textTransform: style.uppercase ? 'uppercase' : 'none',
    WebkitTextStroke: !style.box && style.outline ? `${style.outline * 2 * k}px ${style.outline_color}` : undefined,
    paintOrder: 'stroke fill',
    textShadow: style.shadow ? `${style.shadow * k}px ${style.shadow * k}px 0 rgba(0,0,0,0.5)` : undefined,
    background: style.box ? `${style.outline_color}9F` : undefined,
    padding: style.box ? `${style.outline * k}px ${style.outline * 1.4 * k}px` : undefined,
    borderRadius: style.box ? 6 * k : undefined,
    lineHeight: 1.15,
    top: (capPos / 100) * height,
    left: 60 * k,
    right: 60 * k
  }

  return (
    <div style={{ width }} className="select-none">
      <div className="relative overflow-hidden rounded-xl border border-line bg-black" style={{ width, height }}>
        {/* kept in the page (not display:none) so the browser keeps decoding frames in step with the sound */}
        <video ref={video} src={prox ? api.fileUrl(prox.url) : useOriginal ? media.source : undefined} preload="auto" muted={false}
          className="pointer-events-none absolute left-0 top-0 h-px w-px opacity-0" playsInline onLoadedMetadata={onLoaded}
          onPause={() => setPlaying(false)} onPlay={() => setPlaying(true)} />
        <canvas ref={canvas} width={cw} height={ch} onClick={onCanvasClick} onPointerDown={onPointerDown}
          style={motion && motion.mode !== 'off' ? { transform: `scale(${zoomAt(motion.mode, motion.punches, t)})`, transformOrigin: `50% ${MOTION.zoomY * 100}%` } : undefined}
          className={cn('absolute inset-0 h-full w-full', pickFace ? 'cursor-crosshair' : onLayout ? 'cursor-grab active:cursor-grabbing' : '')} />
        {line && (
          <div className="pointer-events-none absolute flex -translate-y-1/2 justify-center text-center" style={{ top: capStyle.top, left: capStyle.left, right: capStyle.right }}>
            <span style={{ ...capStyle, top: undefined, left: undefined, right: undefined, position: 'relative' }}>
              {words.map((w, i) => (
                <span key={`${line.s}-${i}-${i === active}`}>
                  <span className={cn(i === active && style.animation === 'pop' && style.highlight_mode === 'color' && 'cs-pop')}
                    style={i === active && style.highlight_mode === 'color' ? { color: style.highlight, display: 'inline-block' } : undefined}>
                    {w.w}
                  </span>
                  {i < words.length - 1 ? ' ' : ''}
                </span>
              ))}
            </span>
          </div>
        )}
        {showTitle && hook.words && (
          <div className="pointer-events-none absolute inset-x-0 flex justify-center" style={{ top: (style.title_position / 100) * height }}>
            <span style={{
              fontFamily: `"${style.title_font}", sans-serif`, fontSize: style.title_size * k, color: style.title_color,
              background: style.title_bg, padding: `${10 * k}px ${18 * k}px`, maxWidth: (OUT_W - 160) * k, textAlign: 'center', lineHeight: 1.15
            }}>{hook.words}</span>
          </div>
        )}
        {showTitle && hook.emojis && (
          // the export draws the hook's emojis as a row just above the hook box
          <div className="pointer-events-none absolute inset-x-0 flex justify-center" style={{
            top: (hook.words ? Math.max(24, (style.title_position / 100) * OUT_H - style.title_size * 1.35 - 18) : (style.title_position / 100) * OUT_H) * k,
            fontSize: style.title_size * 1.1 * k, lineHeight: `${style.title_size * 1.35 * k}px`, letterSpacing: style.title_size * 0.15 * k
          }}>{hook.emojis}</div>
        )}
        {logo && (
          <img src={api.logoUrl(campaignId!, logoVersion)} alt="" className="pointer-events-none absolute"
            onLoad={(e) => { const im = e.currentTarget; if (im.naturalWidth) setLogoAspect(im.naturalHeight / im.naturalWidth) }}
            style={logo.x != null && logo.y != null ? (() => {
              // placed by hand in the campaign: centre on that spot, never past the frame edges (like the export)
              const lw = OUT_W * logo.scale * k, lh = lw * logoAspect
              const clampTo = (v: number, hi: number) => Math.max(0, Math.min(hi, v))
              return {
                width: lw, opacity: logo.opacity,
                left: clampTo(logo.x * width - lw / 2, width - lw), top: clampTo(logo.y * height - lh / 2, height - lh)
              }
            })() : {
              width: OUT_W * logo.scale * k, opacity: logo.opacity,
              ...(logo.pos.startsWith('t') ? { top: LOGO_MARGIN * k } : { bottom: (LOGO_MARGIN + 120) * k }),
              ...(logo.pos.endsWith('l') ? { left: LOGO_MARGIN * k } : { right: LOGO_MARGIN * k })
            }} />
        )}
        {look.watermark && (
          <div className="pointer-events-none absolute inset-x-0 flex -translate-y-1/2 justify-center"
            style={{ top: (look.watermark.pos === 'top' ? 0.045 : 0.86) * height }}>
            <span style={{
              fontFamily: `"${style.font}", sans-serif`, fontSize: Math.max(14, OUT_H * look.watermark.size) * k,
              color: '#fff', opacity: look.watermark.opacity, letterSpacing: 1 * k, lineHeight: 1,
              WebkitTextStroke: `${Math.max(1, (OUT_H * look.watermark.size) / 14) * k}px #000`, paintOrder: 'stroke fill'
            }}>{look.watermark.text}</span>
          </div>
        )}
        {overlays.map((o, i) => {
          const rel = t - start
          const visible = (o.s == null || rel >= o.s) && (o.e == null || rel <= o.e)
          if (!visible && !onOverlays) return null
          return (
            <OverlayImg key={`${o.file}-${i}`} src={api.assetUrl(o.file)} o={o} width={width} height={height}
              dim={!visible} selected={selectedOverlay === i} editable={!!onOverlays}
              onSelect={() => onSelectOverlay?.(i)}
              onChange={(n) => onOverlays?.(overlays.map((x, j) => (j === i ? n : x)))} />
          )
        })}
        {card && (
          <div className="pointer-events-none absolute inset-x-0 flex -translate-y-1/2 justify-center" style={{ top: 0.36 * height }}>
            <span key={card.t} className="animate-[cs-card_240ms_ease-out]" style={{
              fontFamily: `"${style.title_font}", sans-serif`, fontWeight: 900, fontSize: 0.085 * OUT_H * k, color: '#fff',
              WebkitTextStroke: `${Math.max(2, 10 * k)}px #000`, paintOrder: 'stroke fill', lineHeight: 1
            }}>{card.text}</span>
          </div>
        )}
        {style.progress && style.progress !== 'none' && (
          <div className="pointer-events-none absolute left-0" style={{
            [style.progress === 'top' ? 'top' : 'bottom']: 0, height: Math.max(2, style.progress_height * k),
            width: `${Math.min(100, Math.max(0, ((t - s0) / (s1 - s0)) * 100))}%`, background: style.progress_color
          }} />
        )}
        {!prox && !useOriginal && (
          <div className="pointer-events-none absolute inset-x-0 bottom-3 flex justify-center">
            <span className="flex items-center gap-1.5 rounded-full bg-black/60 px-2.5 py-1 text-[11px] text-white">
              <Loader2 size={11} className="animate-spin" /> Preparing a smooth preview…
            </span>
          </div>
        )}
        {!playing && !onOverlays && !pickFace && (
          <button onClick={toggle} className={cn('absolute inset-0 grid place-items-center bg-black/10 cursor-pointer', onLayout && 'pointer-events-none')}>
            <span className="grid h-11 w-11 place-items-center rounded-full bg-black/60"><Play size={18} className="text-white" /></span>
          </button>
        )}
      </div>
      <div className="mt-1.5 flex items-center gap-2 text-[11px] text-muted">
        <button onClick={toggle} className="cursor-pointer hover:text-ink" title="Play / pause (Space)">{playing ? <Pause size={13} /> : <Play size={13} />}</button>
        <Scrubber value={t} min={s0} max={s1} onSeek={(x) => { seek(x); setT(x) }} />
        <span className="tabular-nums">{fmtTime(Math.max(0, t - s0))} / {fmtTime(s1 - s0)}</span>
      </div>
    </div>
  )
}

/** Click or drag anywhere on the bar to move the playhead. */
function Scrubber({ value, min, max, onSeek }: { value: number; min: number; max: number; onSeek: (t: number) => void }) {
  const bar = useRef<HTMLDivElement>(null)
  const [hover, setHover] = useState<number | null>(null)
  const span = Math.max(0.01, max - min)
  const at = (clientX: number) => {
    const r = bar.current!.getBoundingClientRect()
    return min + Math.min(1, Math.max(0, (clientX - r.left) / r.width)) * span
  }
  const down = (e: React.PointerEvent) => {
    if (e.button !== 0) return
    e.preventDefault()
    onSeek(at(e.clientX))
    const move = (ev: PointerEvent) => onSeek(at(ev.clientX))
    const up = () => { window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up) }
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', up)
  }
  const pct = Math.min(100, Math.max(0, ((value - min) / span) * 100))
  return (
    <div ref={bar} onPointerDown={down} onPointerMove={(e) => setHover(at(e.clientX))} onPointerLeave={() => setHover(null)}
      className="group relative h-5 flex-1 cursor-pointer touch-none" title="Click or drag to jump · ← → jump 2 s">
      <div className="absolute inset-x-0 top-1/2 h-1 -translate-y-1/2 rounded-full bg-panel-2 transition-[height] group-hover:h-1.5" />
      <div className="absolute left-0 top-1/2 h-1 -translate-y-1/2 rounded-full bg-accent transition-[height] group-hover:h-1.5" style={{ width: `${pct}%` }} />
      <div className="absolute top-1/2 h-3 w-3 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-white bg-accent shadow" style={{ left: `${pct}%` }} />
      {hover != null && (
        <div className="pointer-events-none absolute -top-5 -translate-x-1/2 rounded bg-black/80 px-1 py-0.5 text-[10px] tabular-nums text-white"
          style={{ left: `${((hover - min) / span) * 100}%` }}>{fmtTime(hover - min)}</div>
      )}
    </div>
  )
}

function Color({ label, value, onChange }: { label: string; value: string; onChange: (v: string) => void }) {
  return (
    <label className="flex items-center gap-2 text-xs">
      <input type="color" value={value} onChange={(e) => onChange(e.target.value.toUpperCase())}
        className="h-7 w-9 cursor-pointer rounded border border-line bg-transparent p-0.5" />
      {label}
    </label>
  )
}

function Slider({ label, value, min, max, step = 1, onChange, suffix = '' }: {
  label: string; value: number; min: number; max: number; step?: number; onChange: (v: number) => void; suffix?: string
}) {
  return (
    <div>
      <Label>{label} · {value}{suffix}</Label>
      <input type="range" min={min} max={max} step={step} value={value} onChange={(e) => onChange(Number(e.target.value))}
        className="w-full accent-[var(--color-accent)]" />
    </div>
  )
}

function Check({ label, checked, onChange }: { label: string; checked: boolean; onChange: (v: boolean) => void }) {
  return (
    <label className="flex items-center gap-2 text-xs cursor-pointer">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} className="accent-[var(--color-accent)]" />
      {label}
    </label>
  )
}

export function StylePanel({ style, onChange, presets, fonts }: {
  style: CaptionStyle; onChange: (s: CaptionStyle) => void; presets: StylePreset[]; fonts: FontInfo[]
}) {
  const set = <K extends keyof CaptionStyle>(key: K, v: CaptionStyle[K]) => onChange({ ...style, [key]: v, preset: key === 'preset' ? (v as string) : 'custom' })
  const fontNames = useMemo(() => {
    const names = fonts.map((f) => f.name)
    for (const n of [style.font, style.title_font]) if (n && !names.includes(n)) names.push(n)
    return names
  }, [fonts, style.font, style.title_font])

  return (
    <div className="space-y-5">
      <div>
        <Label>Presets</Label>
        <div className="grid grid-cols-3 gap-1.5">
          {presets.map((p) => (
            <button key={p.id} onClick={() => onChange({ ...p.style })}
              className={cn('rounded-lg border px-2 py-2 text-sm cursor-pointer truncate',
                style.preset === p.id ? 'border-accent bg-accent/15' : 'border-line hover:bg-panel-2')}
              style={{ fontFamily: `"${p.style.font}", sans-serif`, color: p.style.highlight_mode === 'color' ? p.style.highlight : p.style.color, textTransform: p.style.uppercase ? 'uppercase' : 'none' }}>
              {p.label}
            </button>
          ))}
        </div>
      </div>

      <div className="space-y-3 rounded-lg border border-line p-3">
        <div className="text-xs font-semibold">Captions</div>
        <div className="grid grid-cols-2 gap-3">
          <div>
            <Label>Font</Label>
            <Select className="h-8 text-xs" value={style.font} onChange={(e) => set('font', e.target.value)}>
              {fontNames.map((n) => <option key={n} value={n} style={{ fontFamily: `"${n}"` }}>{n}</option>)}
            </Select>
          </div>
          <Slider label="Size" value={style.size} min={30} max={180} onChange={(v) => set('size', v)} />
          <Slider label="Words per line" value={style.words} min={1} max={8} onChange={(v) => set('words', v)} />
          <Slider label="Height" value={style.position} min={10} max={92} onChange={(v) => set('position', v)} suffix="%" />
          <Slider label="Outline" value={style.outline} min={0} max={20} onChange={(v) => set('outline', v)} />
          <Slider label="Shadow" value={style.shadow} min={0} max={12} onChange={(v) => set('shadow', v)} />
        </div>
        <div className="flex flex-wrap gap-4">
          <Color label="Text" value={style.color} onChange={(v) => set('color', v)} />
          <Color label="Spoken word" value={style.highlight} onChange={(v) => set('highlight', v)} />
          <Color label={style.box ? 'Box' : 'Outline'} value={style.outline_color} onChange={(v) => set('outline_color', v)} />
        </div>
        <div className="flex flex-wrap gap-4">
          <Check label="Highlight spoken word" checked={style.highlight_mode === 'color'} onChange={(v) => set('highlight_mode', v ? 'color' : 'none')} />
          <Check label="Pop animation" checked={style.animation === 'pop'} onChange={(v) => set('animation', v ? 'pop' : 'none')} />
          <Check label="UPPERCASE" checked={style.uppercase} onChange={(v) => set('uppercase', v)} />
          <Check label="Box behind text" checked={style.box} onChange={(v) => set('box', v)} />
        </div>
      </div>

      <div className="space-y-3 rounded-lg border border-line p-3">
        <div className="text-xs font-semibold">Hook title</div>
        <div className="grid grid-cols-2 gap-3">
          <div>
            <Label>Font</Label>
            <Select className="h-8 text-xs" value={style.title_font} onChange={(e) => set('title_font', e.target.value)}>
              {fontNames.map((n) => <option key={n} value={n}>{n}</option>)}
            </Select>
          </div>
          <Slider label="Size" value={style.title_size} min={30} max={150} onChange={(v) => set('title_size', v)} />
          <Slider label="Height" value={style.title_position} min={3} max={50} onChange={(v) => set('title_position', v)} suffix="%" />
          <Slider label="Shown for" value={style.title_duration} min={1} max={15} step={0.5} onChange={(v) => set('title_duration', v)} suffix="s" />
        </div>
        <div className="flex flex-wrap gap-4">
          <Color label="Text" value={style.title_color} onChange={(v) => set('title_color', v)} />
          <Color label="Background" value={style.title_bg} onChange={(v) => set('title_bg', v)} />
        </div>
      </div>

      <div className="space-y-3 rounded-lg border border-line p-3">
        <div className="text-xs font-semibold">Progress bar</div>
        <div className="flex gap-1.5">
          {(['none', 'top', 'bottom'] as const).map((p) => (
            <button key={p} onClick={() => set('progress', p)}
              className={cn('flex-1 rounded-md border px-2 py-1.5 text-xs capitalize cursor-pointer',
                (style.progress ?? 'none') === p ? 'border-accent bg-accent/15 text-ink' : 'border-line text-muted hover:text-ink')}>
              {p === 'none' ? 'Off' : p}
            </button>
          ))}
        </div>
        {style.progress && style.progress !== 'none' && (
          <div className="grid grid-cols-2 items-end gap-3">
            <Slider label="Thickness" value={style.progress_height} min={4} max={40} onChange={(v) => set('progress_height', v)} suffix="px" />
            <Color label="Colour" value={style.progress_color} onChange={(v) => set('progress_color', v)} />
          </div>
        )}
      </div>
    </div>
  )
}

export function CaptionsPanel({ lines, onChange, onReset, edited, onSeek }: {
  lines: CaptionLine[]; onChange: (lines: CaptionLine[]) => void; onReset: () => void; edited: boolean; onSeek?: (t: number) => void
}) {
  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between">
        <span className="text-xs text-muted">Fix any word the transcription got wrong. Each line shows on screen at its time.</span>
        {edited && <Button size="sm" variant="ghost" onClick={onReset}><RotateCcw size={13} /> Automatic captions</Button>}
      </div>
      <div className="max-h-[420px] space-y-1.5 overflow-y-auto pr-1">
        {lines.map((l, i) => (
          <div key={`${l.s}-${i}`} className="flex items-center gap-2">
            <button onClick={() => onSeek?.(l.s)} className="w-12 shrink-0 text-left text-[11px] tabular-nums text-muted hover:text-ink cursor-pointer">{fmtTime(l.s)}</button>
            <Input className="h-8 text-sm" value={l.text}
              onChange={(e) => onChange(lines.map((x, j) => (j === i ? { ...x, text: e.target.value, words: undefined } : x)))} />
          </div>
        ))}
        {!lines.length && <p className="text-xs text-muted">No speech in this clip.</p>}
      </div>
    </div>
  )
}

/** An overlay image on the preview; drag to move, drag the corner to resize. */
function OverlayImg({ src, o, width, height, selected, editable, dim, onSelect, onChange }: {
  src: string; o: Overlay; width: number; height: number; selected: boolean; editable: boolean; dim: boolean
  onSelect: () => void; onChange: (o: Overlay) => void
}) {
  const drag = (e: React.PointerEvent, mode: 'move' | 'size') => {
    if (!editable) return
    e.preventDefault(); e.stopPropagation()
    onSelect()
    const x0 = e.clientX, y0 = e.clientY, start = { ...o }
    const move = (ev: PointerEvent) => {
      const dx = (ev.clientX - x0) / width, dy = (ev.clientY - y0) / height
      if (mode === 'move') onChange({ ...start, x: Math.min(1, Math.max(0, start.x + dx)), y: Math.min(1, Math.max(0, start.y + dy)) })
      else onChange({ ...start, w: Math.min(1, Math.max(0.03, start.w + dx * 2)) })
    }
    const up = () => { window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up) }
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', up)
  }
  return (
    <div className={cn('absolute', editable ? 'cursor-move' : 'pointer-events-none', selected && 'outline outline-2 outline-accent')}
      style={{ left: o.x * width, top: o.y * height, width: o.w * width, transform: 'translate(-50%, -50%)', opacity: dim ? 0.35 : o.opacity }}
      onPointerDown={(e) => drag(e, 'move')}>
      <img src={src} alt="" draggable={false} className="block w-full" />
      {editable && selected && (
        <span onPointerDown={(e) => drag(e, 'size')}
          className="absolute -bottom-1.5 -right-1.5 h-3 w-3 cursor-nwse-resize rounded-sm border border-white bg-accent" />
      )}
    </div>
  )
}

const MODES: { id: LayoutMode; label: string; hint: string }[] = [
  { id: 'auto', label: 'Auto', hint: 'Picks the best layout for every shot' },
  { id: 'face', label: 'Fill · follow speaker', hint: 'Follows whoever is talking, steady-cam style' },
  { id: 'center', label: 'Fill · fixed', hint: 'One framing you choose' },
  { id: 'blur', label: 'Fit', hint: 'Whole picture on blur, colour or black' },
  { id: 'split', label: 'Split screen', hint: 'Webcam on top, gameplay below' },
  { id: 'pip', label: 'Picture in picture', hint: 'Gameplay with a webcam bubble' },
  { id: 'duo', label: 'Two speakers', hint: 'One person on top, one below' },
  { id: 'action', label: 'Gameplay focus', hint: 'Follows the action, no webcam' }
]
const modeName = (m: string) => MODES.find((x) => x.id === m)?.label ?? m

/** Source frame with a box you drag/resize to mark the streamer's webcam. */
function CamPicker({ source, at, cam, onChange }: {
  source: string; at: number; cam: CamBox; onChange: (c: CamBox) => void
}) {
  const box = useRef<HTMLDivElement>(null)
  // one video element for good: changing its src while the clip plays reloaded it several
  // times a second (black flashes, the panel jumping). Seek it instead, at most every second.
  const vid = useRef<HTMLVideoElement>(null)
  const [ratio, setRatio] = useState(16 / 9)
  const shown = useRef(-10)
  useEffect(() => {
    const v = vid.current
    if (!v || Math.abs(at - shown.current) < 1) return
    shown.current = at
    if (v.readyState >= 1) v.currentTime = at
  }, [at])
  const drag = (e: React.PointerEvent, mode: 'move' | 'size') => {
    e.preventDefault(); e.stopPropagation()
    const r = box.current!.getBoundingClientRect()
    const x0 = e.clientX, y0 = e.clientY, start = { ...cam }
    const move = (ev: PointerEvent) => {
      const dx = (ev.clientX - x0) / r.width, dy = (ev.clientY - y0) / r.height
      if (mode === 'move') onChange({ ...start, x: Math.min(1 - start.w, Math.max(0, start.x + dx)), y: Math.min(1 - start.h, Math.max(0, start.y + dy)) })
      else onChange({ ...start, w: Math.min(1 - start.x, Math.max(0.05, start.w + dx)), h: Math.min(1 - start.y, Math.max(0.05, start.h + dy)) })
    }
    const up = () => { window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up) }
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', up)
  }
  return (
    <div ref={box} className="relative overflow-hidden rounded-lg border border-line bg-black" style={{ aspectRatio: ratio }}>
      <video ref={vid} src={source} muted preload="auto" className="block h-full w-full"
        onLoadedMetadata={(e) => {
          const v = e.currentTarget
          if (v.videoWidth && v.videoHeight) setRatio(v.videoWidth / v.videoHeight)
          v.currentTime = shown.current = at
        }} />
      <div className="absolute inset-0 bg-black/40" style={{ clipPath: `polygon(0 0,100% 0,100% 100%,0 100%,0 ${cam.y * 100}%,${cam.x * 100}% ${cam.y * 100}%,${cam.x * 100}% ${(cam.y + cam.h) * 100}%,${(cam.x + cam.w) * 100}% ${(cam.y + cam.h) * 100}%,${(cam.x + cam.w) * 100}% ${cam.y * 100}%,0 ${cam.y * 100}%)` }} />
      <div className="absolute cursor-move border-2 border-accent"
        style={{ left: `${cam.x * 100}%`, top: `${cam.y * 100}%`, width: `${cam.w * 100}%`, height: `${cam.h * 100}%` }}
        onPointerDown={(e) => drag(e, 'move')}>
        <span className="absolute left-1 top-1 rounded bg-accent px-1 text-[10px] text-accent-ink">webcam</span>
        <span onPointerDown={(e) => drag(e, 'size')} className="absolute -bottom-1.5 -right-1.5 h-3.5 w-3.5 cursor-nwse-resize rounded-sm border border-white bg-accent" />
      </div>
    </div>
  )
}

export function LayoutPanel({ api, source, clipId, at, layout, channel, onChange, framing, framingBusy, pickFace, onPickFace, onApplyAll, applying, sourceHeight, range }: {
  api: Api; source: string; clipId: number; at: number; layout: ClipLayout; channel: string | null; onChange: (l: ClipLayout) => void
  framing: Framing | null; framingBusy: boolean; pickFace: boolean; onPickFace: (on: boolean) => void
  onApplyAll: () => void; applying: boolean; sourceHeight: number; range: [number, number]
}) {
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState<string | null>(null)
  // the layout as it is when detection answers (a mode picked meanwhile must not be undone)
  const latest = useRef(layout)
  latest.current = layout

  async function detect() {
    setBusy(true); setNote(null)
    try {
      const r = await api.detectCam(clipId)
      if (r.cam) onChange({ ...latest.current, cam: r.cam, split: r.split })
      setNote({
        saved: 'Using the webcam box you saved for this channel.',
        moved: 'The webcam is somewhere else in this clip, so the box moved there.',
        auto: 'Found the webcam. Adjust the box if needed.',
        clip: 'Using this clip\'s box.',
        fullcam: 'This video is all camera, no gameplay. Fill · follow speaker fits it better.',
        none: 'No webcam found. Drag the box over it.'
      }[r.source])
    } catch (e) {
      setNote(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  const pick = (mode: LayoutMode) => {
    onPickFace(false)
    onChange({ ...layout, mode, frame: null })
    if ((mode === 'split' || mode === 'pip') && !layout.cam) detect()
  }
  const spec = specAt(layout, framing, at)
  const usesCam = spec.mode === 'split' || spec.mode === 'pip' || layout.mode === 'split' || layout.mode === 'pip'
  const setFrame = (frame: Frame | null) => {
    if (spec.perShot && spec.shot) {
      const id = spec.shot.id
      const own = { ...(layout.shots?.[id] ?? {}) }
      if (frame) own.frame = frame; else delete own.frame
      onChange({ ...layout, shots: { ...(layout.shots ?? {}), [id]: own } })
    } else onChange({ ...layout, frame })
  }
  const zoom = spec.frame?.zoom ?? (spec.mode === 'blur' ? FIT_ZOOM : 1)
  const setZoom = (z: number) => setFrame({ x: spec.frame?.x ?? null, y: spec.frame?.y ?? null, zoom: z })
  const setShotMode = (id: string, mode: ShotMode | '') => {
    const own = { ...(layout.shots?.[id] ?? {}) }
    if (mode) own.mode = mode; else delete own.mode
    delete own.frame
    onChange({ ...layout, shots: { ...(layout.shots ?? {}), [id]: own } })
  }
  const shots = (framing?.shots ?? []).filter((s) => s.b > range[0] && s.a < range[1])
  const people = framing ? framing.tracks.length : 0
  const pp = { shape: 'rounded' as const, pos: 'tr' as const, size: 0.38, ...(layout.pip ?? {}) }

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-2">
        {MODES.map((m) => (
          <button key={m.id} onClick={() => pick(m.id)}
            className={cn('rounded-lg border px-3 py-2 text-left cursor-pointer', layout.mode === m.id ? 'border-accent bg-accent/15' : 'border-line hover:bg-panel-2')}>
            <div className="text-sm">{m.label}</div>
            <div className="text-[11px] text-muted">{m.hint}</div>
          </button>
        ))}
      </div>
      <p className="text-[11px] text-muted">
        Drag the picture in the preview to reframe it, scroll on it to zoom.
        {spec.perShot ? ' Changes apply to the shot on screen.' : ''}{spec.mode === 'split' ? ' Top half moves the webcam, bottom half the gameplay.' : ''}
      </p>

      {/* analysis + the shots of this clip */}
      <div className="rounded-lg border border-line p-3 text-xs space-y-2">
        <div className="flex items-center gap-2 text-muted">
          {framingBusy ? <><Loader2 size={13} className="animate-spin" /> Finding faces, speakers and shots…</>
            : framing ? <><ScanFace size={13} /> {people ? `${people} face track${people === 1 ? '' : 's'}` : 'No faces'} · {shots.length} shot{shots.length === 1 ? '' : 's'}{framing.bars.h < 0.99 || framing.bars.w < 0.99 ? ' · black bars removed' : ''}</>
            : 'Framing not analysed yet.'}
        </div>
        {shots.length > 0 && (
          <div className="max-h-48 space-y-1 overflow-y-auto">
            {shots.map((sh, i) => {
              const sp = specAt(layout, framing, Math.max(sh.a, range[0]) + 0.01)
              const own = layout.shots?.[sh.id]
              return (
                <div key={sh.id} className={cn('flex items-center gap-2 rounded-md px-2 py-1', spec.shot?.id === sh.id ? 'bg-accent/15' : 'bg-panel-2')}>
                  <span className="w-14 tabular-nums text-muted">Shot {i + 1}</span>
                  <span className="w-20 tabular-nums text-muted">{fmtTime(Math.max(0, sh.a - range[0]))}–{fmtTime(Math.min(sh.b, range[1]) - range[0])}</span>
                  <Select className="h-7 flex-1 text-xs" value={own?.mode ?? ''} onChange={(e) => setShotMode(sh.id, e.target.value as ShotMode | '')}>
                    <option value="">{layout.mode === 'auto' ? `Auto · ${modeName(sh.auto)}` : `Clip layout · ${modeName(layout.mode)}`}</option>
                    {MODES.filter((m) => m.id !== 'auto').map((m) => <option key={m.id} value={m.id}>{m.label}</option>)}
                  </Select>
                  {own?.frame && <button className="text-muted hover:text-ink cursor-pointer" title="Back to auto framing" onClick={() => setShotMode(sh.id, own.mode ?? '')}><RotateCcw size={12} /></button>}
                  {sp.mode !== (own?.mode ?? sp.mode) && <span className="text-[10px] text-muted">falls back to {modeName(sp.mode)}</span>}
                </div>
              )
            })}
          </div>
        )}
      </div>

      {(spec.mode === 'face' || spec.mode === 'center' || spec.mode === 'action' || spec.mode === 'pip') && (
        <div className="space-y-3">
          {spec.mode === 'face' && (spec.frame?.x != null ? (
            <div className="flex items-center gap-2 text-xs">
              <span>You locked the framing{spec.perShot ? ' of this shot' : ''}.</span>
              <Button size="sm" onClick={() => setFrame(null)}><RotateCcw size={13} /> Back to auto</Button>
            </div>
          ) : (
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <Button size="sm" variant={pickFace ? 'primary' : undefined} disabled={!people} onClick={() => onPickFace(!pickFace)}>
                <ScanFace size={13} /> {pickFace ? 'Click a face in the preview' : 'Pick who to follow'}
              </Button>
              {layout.subject && <Button size="sm" variant="ghost" onClick={() => onChange({ ...layout, subject: null })}>Follow whoever talks</Button>}
              <span className="text-muted">{layout.subject ? 'Following the person you picked.' : 'Following whoever is talking.'}</span>
            </div>
          ))}
          <Slider label={spec.mode === 'pip' ? 'Gameplay zoom' : 'Zoom'} value={Math.round(zoom * 100)} min={100} max={400} step={5} suffix="%" onChange={(v) => setZoom(v / 100)} />
          {spec.mode !== 'face' && spec.frame && <Button size="sm" variant="ghost" onClick={() => setFrame(null)}><RotateCcw size={13} /> Reset framing</Button>}
        </div>
      )}

      {spec.mode === 'duo' && <p className="text-xs text-muted">Each person gets half of the screen, framed on their face. Captions sit on the line between them.</p>}

      {spec.mode === 'blur' && (
        <div className="space-y-3">
          <div>
            <Label>Background</Label>
            <div className="flex gap-1.5">
              {(['blur', 'color', 'black'] as const).map((b) => (
                <button key={b} onClick={() => onChange({ ...layout, bg: b })}
                  className={cn('rounded-md border px-3 py-1 text-xs capitalize cursor-pointer', (layout.bg ?? 'blur') === b ? 'border-accent bg-accent/15' : 'border-line hover:bg-panel-2')}>
                  {b === 'color' ? 'Colour' : b}
                </button>
              ))}
              {layout.bg === 'color' && <Color label="" value={layout.bg_color ?? '#101014'} onChange={(c) => onChange({ ...layout, bg_color: c })} />}
            </div>
          </div>
          <Slider label="Video size" value={Math.round(zoom * 100)} min={60} max={300} step={5} suffix="%" onChange={(v) => setZoom(v / 100)} />
          <Slider label="Height on screen" value={Math.round((spec.frame?.y ?? 0.5) * 100)} min={0} max={100} suffix="%"
            onChange={(v) => setFrame({ x: spec.frame?.x ?? 0.5, y: v / 100, zoom })} />
          {spec.frame && <Button size="sm" variant="ghost" onClick={() => setFrame(null)}><RotateCcw size={13} /> Reset</Button>}
        </div>
      )}

      {spec.mode === 'pip' && (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-1.5">
            <Label>Webcam</Label>
            {(['rounded', 'circle'] as const).map((sh) => (
              <button key={sh} onClick={() => onChange({ ...layout, pip: { ...pp, shape: sh } })}
                className={cn('rounded-md border px-3 py-1 text-xs capitalize cursor-pointer', pp.shape === sh ? 'border-accent bg-accent/15' : 'border-line hover:bg-panel-2')}>{sh}</button>
            ))}
            {(['tl', 'tr', 'bl', 'br'] as const).map((ps) => (
              <button key={ps} onClick={() => onChange({ ...layout, pip: { ...pp, pos: ps } })}
                className={cn('rounded-md border px-2 py-1 text-xs cursor-pointer', pp.pos === ps ? 'border-accent bg-accent/15' : 'border-line hover:bg-panel-2')}>
                {{ tl: '↖', tr: '↗', bl: '↙', br: '↘' }[ps]}
              </button>
            ))}
          </div>
          <Slider label="Webcam size" value={Math.round(pp.size * 100)} min={20} max={60} suffix="% of width" onChange={(v) => onChange({ ...layout, pip: { ...pp, size: v / 100 } })} />
        </div>
      )}

      {usesCam && (
        <div className="space-y-3">
          <div className="flex items-center gap-2">
            <Button size="sm" disabled={busy} onClick={detect}>
              {busy ? <Loader2 size={13} className="animate-spin" /> : <ScanFace size={13} />} Find webcam
            </Button>
            <span className="text-xs text-muted">{note ?? 'Drag the box over the streamer\'s webcam, drag its corner to resize.'}</span>
          </div>
          <CamPicker source={source} at={at} cam={layout.cam ?? { x: 0.65, y: 0.02, w: 0.33, h: 0.33 }}
            onChange={(cam) => onChange({ ...layout, cam })} />
          {spec.mode === 'split' && <>
            <Slider label="Webcam height" value={Math.round(layout.split * 100)} min={20} max={70} suffix="%"
              onChange={(v) => onChange({ ...layout, split: v / 100 })} />
            <Slider label="Gameplay zoom" value={Math.round((spec.frame?.zoom ?? 1) * 100)} min={100} max={400} step={5} suffix="%" onChange={(v) => setZoom(v / 100)} />
          </>}
          <p className="text-[11px] text-muted">
            The webcam box is saved {channel ? <>for <b>{channel}</b></> : 'for this campaign'}, so their next videos start with it.
            Each clip is checked again in case the webcam moved.
          </p>
        </div>
      )}
      {(layout.mode === 'split' || layout.mode === 'duo' || layout.mode === 'auto') && (
        <Check label="Captions on the line between the two panels (split screen, two speakers)" checked={layout.seam ?? true} onChange={(v) => onChange({ ...layout, seam: v })} />
      )}

      {sourceHeight > 0 && sourceHeight < 1100 && (
        <UpscaleBox api={api} clipId={clipId} at={at} on={!!layout.upscale} sourceHeight={sourceHeight}
          win={(() => {
            if (!framing) return [0, 0, 1, 1] as [number, number, number, number]
            const src = { W: framing.W, H: framing.H, bars: framing.bars }
            if (['face', 'center', 'action', 'pip'].includes(spec.mode)) return fillWindow(src, spec, framing, at)
            return [framing.bars.x, framing.bars.y, framing.bars.w, framing.bars.h] as [number, number, number, number]
          })()}
          onChange={(v) => onChange({ ...layout, upscale: v })} />
      )}

      <div className="border-t border-line pt-3">
        <Button size="sm" disabled={applying} onClick={onApplyAll}
          title="Every clip of the campaign (and future ones) gets this layout. Webcam boxes stay remembered per channel.">
          {applying ? <Loader2 size={13} className="animate-spin" /> : null} Use this layout for every clip in the campaign
        </Button>
      </div>
    </div>
  )
}

/** AI upscale switch, with a before / after of the current moment so the effect can be seen
 *  (the live preview always shows the normal video; the upscale happens on export). */
function UpscaleBox({ api, clipId, at, on, sourceHeight, win, onChange }: {
  api: Api; clipId: number; at: number; on: boolean; sourceHeight: number; win: Win; onChange: (v: boolean) => void
}) {
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [pics, setPics] = useState<{ v: number } | null>(null)
  async function compare() {
    setBusy(true); setErr(null)
    try {
      const r = await api.upscalePreview(clipId, at, win)
      setPics({ v: r.v })
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="rounded-lg border border-line p-3 text-xs space-y-2">
      <Check label="AI upscale on export (sharper, slow: a minute or more per clip)" checked={on} onChange={onChange} />
      <p className="text-[11px] text-muted">
        This video is only {sourceHeight}p, so the crop gets stretched. AI upscale (Real-ESRGAN, free) doubles its
        resolution on your GPU when the clip is exported. The preview above always shows the normal video, so use the
        comparison to see the difference.
      </p>
      <Button size="sm" disabled={busy} onClick={compare}>
        {busy ? <Loader2 size={13} className="animate-spin" /> : <ScanFace size={13} />} {busy ? 'Upscaling this moment…' : 'Compare before / after'}
      </Button>
      {busy && <p className="text-[11px] text-muted">The first time downloads Real-ESRGAN (~45 MB), then takes a few seconds.</p>}
      {err && <p className="text-bad">{err}</p>}
      {pics && (
        <div className="grid grid-cols-2 gap-2">
          {(['before', 'after'] as const).map((n) => (
            <a key={n} href={api.upscalePreviewUrl(clipId, `${n}.png`, pics.v)} target="_blank" rel="noreferrer" className="block">
              <div className="mb-1 text-[11px] text-muted">{n === 'before' ? 'Now' : 'With AI upscale'}</div>
              <img src={api.upscalePreviewUrl(clipId, `${n}.png`, pics.v)} alt={n}
                className="w-full rounded border border-line bg-black object-contain" style={{ imageRendering: 'auto', aspectRatio: `${win[2] * 16} / ${win[3] * 9}` }} />
            </a>
          ))}
          <p className="col-span-2 text-[11px] text-muted">Both shown at the same size. Click one to open it full size.</p>
        </div>
      )}
    </div>
  )
}

const IMAGE_EXT = /\.(png|jpe?g|webp)$/i

const EMOJIS = ['🔥', '😂', '🤯', '😱', '💀', '😭', '👀', '💯', '🚀', '💰', '💸', '🤑', '❤️', '👏', '🙌', '👍',
  '😎', '🤔', '😳', '🥶', '⚡', '✅', '❌', '⚠️', '🎯', '🏆', '📈', '📉', '🧠', '💪', '🎉', '⏰', '👉', '👇', '⭐', '💥']

/** Draws an emoji with the system's colour emoji font into a PNG, so the render can burn it in like any image. */
function emojiPng(emoji: string): string {
  const c = document.createElement('canvas')
  c.width = c.height = 256
  const ctx = c.getContext('2d')!
  ctx.textAlign = 'center'
  ctx.textBaseline = 'middle'
  ctx.font = '210px "Segoe UI Emoji", "Apple Color Emoji", "Noto Color Emoji", sans-serif'
  ctx.fillText(emoji, 128, 140)
  return c.toDataURL('image/png')
}

function EmojiPicker({ onPick }: { onPick: (emoji: string) => void }) {
  return (
    <div className="space-y-1.5">
      <div className="text-xs font-semibold">Emoji stickers</div>
      <div className="grid grid-cols-9 gap-1">
        {EMOJIS.map((e) => (
          <button key={e} onClick={() => onPick(e)} title="Add to the clip"
            className="grid aspect-square place-items-center rounded-md text-xl hover:bg-panel-2 cursor-pointer">{e}</button>
        ))}
      </div>
    </div>
  )
}

export function ImagesPanel({ api, overlays, onChange, selected, onSelect, clipLength }: {
  api: Api; overlays: Overlay[]; onChange: (o: Overlay[]) => void; selected: number | null; onSelect: (i: number | null) => void; clipLength: number
}) {
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function add(paths: string[]) {
    setErr(null); setBusy(true)
    try {
      const added: Overlay[] = []
      for (const p of paths) {
        const { file } = await api.addAsset(p)
        added.push({ file, x: 0.5, y: 0.45, w: 0.35, opacity: 1, s: null, e: null })
      }
      onChange([...overlays, ...added])
      onSelect(overlays.length + added.length - 1)
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  const set = (i: number, patch: Partial<Overlay>) => onChange(overlays.map((o, j) => (j === i ? { ...o, ...patch } : o)))
  const num = (v: string) => (v === '' ? null : Math.max(0, Number(v)))

  return (
    <div className="space-y-3"
      onDragOver={(e) => e.preventDefault()}
      onDrop={(e) => {
        e.preventDefault()
        const paths = Array.from(e.dataTransfer.files).filter((f) => IMAGE_EXT.test(f.name)).map((f) => window.desktop.pathForFile(f))
        if (paths.length) add(paths); else setErr('Drop PNG, JPG or WEBP images')
      }}>
      <EmojiPicker onPick={async (emoji) => {
        setErr(null); setBusy(true)
        try {
          const { file } = await api.addAssetData(emojiPng(emoji))
          onChange([...overlays, { file, x: 0.5, y: 0.4, w: 0.18, opacity: 1, s: null, e: null }])
          onSelect(overlays.length)
        } catch (e) { setErr(e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
      }} />
      <div className="flex items-center gap-2">
        <Button size="sm" disabled={busy} onClick={async () => add(await window.desktop.pickFiles('image'))}>
          {busy ? <Loader2 size={13} className="animate-spin" /> : <ImagePlus size={13} />} Add image
        </Button>
        <span className="text-xs text-muted">or drop images here. Drag them on the preview to place them, drag the corner to resize.</span>
      </div>
      {err && <p className="text-xs text-bad">{err}</p>}
      {overlays.map((o, i) => (
        <div key={`${o.file}-${i}`} onClick={() => onSelect(i)}
          className={cn('grid grid-cols-[48px_1fr_auto] items-center gap-3 rounded-lg border p-2 cursor-pointer', selected === i ? 'border-accent' : 'border-line')}>
          <img src={api.assetUrl(o.file)} alt="" className="h-12 w-12 rounded bg-panel-2 object-contain" />
          <div className="grid grid-cols-2 gap-x-3 gap-y-1">
            <Slider label="Size" value={Math.round(o.w * 100)} min={3} max={100} suffix="%" onChange={(v) => set(i, { w: v / 100 })} />
            <Slider label="Opacity" value={Math.round(o.opacity * 100)} min={10} max={100} suffix="%" onChange={(v) => set(i, { opacity: v / 100 })} />
            <div className="col-span-2 flex items-center gap-2 text-xs text-muted">
              Show from
              <Input type="number" min={0} step={0.5} className="h-7 w-20 text-xs" placeholder="start" value={o.s ?? ''} onChange={(e) => set(i, { s: num(e.target.value) })} />
              to
              <Input type="number" min={0} step={0.5} className="h-7 w-20 text-xs" placeholder={`${Math.round(clipLength)}s`} value={o.e ?? ''} onChange={(e) => set(i, { e: num(e.target.value) })} />
              seconds
            </div>
          </div>
          <Button size="sm" variant="ghost" title="Remove" onClick={(e) => { e.stopPropagation(); onChange(overlays.filter((_, j) => j !== i)); onSelect(null) }}><Trash2 size={14} /></Button>
        </div>
      ))}
      {!overlays.length && <p className="text-xs text-muted">No images on this clip yet. The campaign logo is added automatically.</p>}
    </div>
  )
}

// ------------------------------------------------------------------ motion & sound
/** Same numbers as the backend (motion.py), so the preview zooms and sounds like the export. */
export const MOTION = {
  zoom: {
    subtle: { amount: 0.08, hold: 0.9, in: 0.12, out: 0.3 },
    strong: { amount: 0.16, hold: 1.1, in: 0.05, out: 0.25 }
  } as Record<string, { amount: number; hold: number; in: number; out: number }>,
  sfxLead: { whoosh: 0.27, impact: 0, pop: 0 } as Record<string, number>,
  duck: 0.35, musicGain: 0.6, sfxGain: 0.8, zoomY: 0.45
}

/** How far the picture is zoomed in at source time t (1 = not zoomed). */
export function zoomAt(mode: MotionMode, punches: number[], t: number) {
  const z = MOTION.zoom[mode]
  if (!z) return 1
  let env = 0
  for (const p of punches) {
    const b = p + z.in + z.hold + z.out
    env += Math.max(0, Math.min(1, (t - p) / z.in, (b - t) / z.out))
  }
  return 1 + z.amount * env
}

/** The music file a style's choice means for this clip (same pick as the backend). */
export function pickMusic(choice: string, files: string[], clipId: number) {
  if (!choice || !files.length) return null
  if (choice === 'random') return files[Math.abs(clipId) % files.length]
  return files.includes(choice) ? choice : null
}

export interface MotionPreview {
  mode: MotionMode; punches: number[]
  sfx: SfxName; sfxVolume: number
  music: string | null; musicVolume: number; duck: boolean
}

/** Plays the sound effects and the music along with the preview video. */
function useMotionSound(api: Api, video: React.RefObject<HTMLVideoElement | null>, base: React.RefObject<number>, m: MotionPreview | undefined,
  s0: number, s1: number, cuts: [number, number][], words: { s: number; e: number }[]) {
  const music = useRef<HTMLAudioElement | null>(null)
  const live = useRef({ m, cuts, words })
  live.current = { m, cuts, words }
  const musicSrc = m?.music ? api.musicUrl(m.music) : null
  useEffect(() => {
    if (!musicSrc) { music.current = null; return }
    const a = new Audio(musicSrc)
    a.loop = true; a.volume = 0
    music.current = a
    return () => { a.pause(); a.src = '' }
  }, [musicSrc])
  const fx = useMemo(() => (m && m.sfx !== 'off' ? new Audio(api.sfxUrl(m.sfx)) : null), [api, m?.sfx]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    let raf = 0, last = -1, gain = 1, prevNow = performance.now()
    const tick = () => {
      const v = video.current
      const { m: mm, cuts: cc, words: ww } = live.current
      const now = performance.now(), dt = (now - prevNow) / 1000
      prevNow = now
      if (v && mm) {
        const t = v.currentTime + (base.current ?? 0)
        const playing = !v.paused
        // a sound effect for each punch the playhead just passed (not on a jump)
        if (playing && fx && mm.sfx !== 'off' && mm.mode !== 'off' && last >= 0 && t > last && t - last < 0.5) {
          const lead = MOTION.sfxLead[mm.sfx] ?? 0
          for (const p of mm.punches) {
            if (last < p - lead && p - lead <= t) {
              const a = fx.cloneNode() as HTMLAudioElement
              a.volume = Math.min(1, (mm.sfxVolume / 100) * MOTION.sfxGain)
              a.play().catch(() => {})
            }
          }
        }
        last = t
        const a = music.current
        if (a) {
          if (!playing) { if (!a.paused) a.pause() } else {
            // where the export's music is at this moment: clip time without the cut parts
            const out = t - s0 - cc.reduce((n, [x, y]) => n + (y <= t ? y - x : 0), 0)
            const want = a.duration ? out % a.duration : out
            if (Math.abs(a.currentTime - want) > 0.35) a.currentTime = want
            if (a.paused) a.play().catch(() => {})
            const talking = mm.duck && ww.some((w) => t >= w.s - 0.2 && t <= w.e + 0.2)
            const target = talking ? MOTION.duck : 1
            gain += (target - gain) * (1 - Math.exp(-dt / (target < gain ? 0.08 : 0.4)))
            const fade = Math.min(1, out / 0.4, Math.max(0, (s1 - t) / 1.0))
            a.volume = Math.max(0, Math.min(1, (mm.musicVolume / 100) * MOTION.musicGain * gain * fade))
          }
        }
      }
      raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => { cancelAnimationFrame(raf); music.current?.pause() }
  }, [video, base, fx, s0, s1])
}

const ZOOM_LABEL: Record<MotionMode, string> = { off: 'Off', subtle: 'Subtle', strong: 'Strong' }
const SFX_LABEL: Record<SfxName, string> = { off: 'None', whoosh: 'Whoosh', impact: 'Impact', pop: 'Pop' }

function Choice<T extends string>({ value, options, labels, onChange, disabled }: {
  value: T; options: readonly T[]; labels: Record<T, string>; onChange: (v: T) => void; disabled?: boolean
}) {
  return (
    <div className="flex gap-1.5">
      {options.map((o) => (
        <button key={o} disabled={disabled} onClick={() => onChange(o)}
          className={cn('flex-1 rounded-md border px-2 py-1.5 text-xs cursor-pointer disabled:cursor-not-allowed disabled:opacity-50',
            value === o ? 'border-accent bg-accent/15 text-ink' : 'border-line text-muted hover:text-ink')}>
          {labels[o]}
        </button>
      ))}
    </div>
  )
}

export function MotionPanel({ api, style, onChange, punches, auto, onPunches, at, start, musicFiles, onMusicFiles,
  musicFile, onApplyAll, applying }: {
  api: Api; style: CaptionStyle; onChange: (s: CaptionStyle) => void
  punches: number[]; auto: boolean; onPunches: (p: number[] | null) => void
  at: number; start: number
  musicFiles: { folder: string; files: string[] }; onMusicFiles: () => void; musicFile: string | null
  onApplyAll: () => void; applying: boolean
}) {
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const set = <K extends keyof CaptionStyle>(k: K, v: CaptionStyle[K]) => onChange({ ...style, [k]: v, preset: style.preset })
  const mode = style.motion ?? 'off'
  const sfx = style.sfx ?? 'whoosh'
  const hear = (url: string, vol: number) => { const a = new Audio(url); a.volume = Math.min(1, vol); a.play().catch(() => {}) }

  async function addMusic(paths: string[]) {
    setErr(null); setBusy(true)
    try {
      let last = ''
      for (const p of paths) last = (await api.addMusic(p)).file
      onMusicFiles()
      if (last && !style.music) set('music', paths.length > 1 ? 'random' : last)
    } catch (e) { setErr(e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }

  return (
    <div className="space-y-4"
      onDragOver={(e) => e.preventDefault()}
      onDrop={(e) => {
        e.preventDefault()
        const paths = Array.from(e.dataTransfer.files).filter((f) => /\.(mp3|wav|m4a|aac|ogg|flac)$/i.test(f.name)).map((f) => window.desktop.pathForFile(f))
        if (paths.length) addMusic(paths)
      }}>
      <div className="space-y-3 rounded-lg border border-line p-3">
        <div className="text-xs font-semibold">Zoom punches</div>
        <p className="text-xs text-muted">Quick zoom-ins on the big moments (shouts, laughs, punchlines). Captions and images stay put.</p>
        <Choice value={mode} options={['off', 'subtle', 'strong'] as const} labels={ZOOM_LABEL} onChange={(v) => set('motion', v)} />
        {mode !== 'off' && (
          <>
            <div className="flex flex-wrap items-center gap-1.5">
              {punches.map((p) => (
                <span key={p} className="inline-flex items-center gap-1 rounded-full border border-line bg-panel-2 px-2 py-0.5 text-[11px] tabular-nums">
                  {Math.max(0, p - start).toFixed(1)}s
                  <button title="Remove this zoom" className="cursor-pointer text-muted hover:text-bad"
                    onClick={() => onPunches(punches.filter((x) => x !== p))}><X size={11} /></button>
                </span>
              ))}
              {!punches.length && <span className="text-xs text-muted">No zooms in this clip yet.</span>}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Button size="sm" onClick={() => onPunches([...punches.filter((p) => Math.abs(p - at) > 0.3), Math.round(at * 100) / 100].sort((a, b) => a - b))}>
                <Plus size={13} /> Add a zoom at {Math.max(0, at - start).toFixed(1)}s
              </Button>
              {!auto && <Button size="sm" variant="ghost" onClick={() => onPunches(null)}><RotateCcw size={13} /> Back to automatic</Button>}
              <span className="text-[11px] text-muted">{auto ? 'Picked automatically' : 'Set by hand'}</span>
            </div>
          </>
        )}
      </div>

      <div className="space-y-3 rounded-lg border border-line p-3">
        <div className="text-xs font-semibold">Sound on each zoom</div>
        <div className="flex items-center gap-1.5">
          <div className="flex-1"><Choice value={sfx} options={['off', 'whoosh', 'impact', 'pop'] as const} labels={SFX_LABEL}
            onChange={(v) => { set('sfx', v); if (v !== 'off') hear(api.sfxUrl(v), (style.sfx_volume / 100) * MOTION.sfxGain) }} disabled={mode === 'off'} /></div>
        </div>
        {mode === 'off' && <p className="text-xs text-muted">Turn on zoom punches to add a sound to each one.</p>}
        {mode !== 'off' && sfx !== 'off' && (
          <Slider label="Volume" value={style.sfx_volume ?? 60} min={0} max={100} suffix="%" onChange={(v) => set('sfx_volume', v)} />
        )}
      </div>

      <div className="space-y-3 rounded-lg border border-line p-3">
        <div className="flex items-center gap-2 text-xs font-semibold"><Music size={13} /> Background music</div>
        <Select value={style.music ?? ''} onChange={(e) => set('music', e.target.value)} className="h-8 text-xs">
          <option value="">No music</option>
          <option value="random" disabled={!musicFiles.files.length}>A different track per clip (from my music)</option>
          {musicFiles.files.map((f) => <option key={f} value={f}>{f}</option>)}
        </Select>
        {style.music === 'random' && musicFile && <p className="text-[11px] text-muted">This clip gets: {musicFile}</p>}
        <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" disabled={busy} onClick={async () => { const p = await window.desktop.pickFiles('audio'); if (p.length) addMusic(p) }}>
            {busy ? <Loader2 size={13} className="animate-spin" /> : <Plus size={13} />} Add music
          </Button>
          {musicFiles.folder && <Button size="sm" variant="ghost" onClick={() => window.desktop.openPath(musicFiles.folder)}><FolderOpen size={13} /> Open music folder</Button>}
          {musicFile && <Button size="sm" variant="ghost" onClick={() => hear(api.musicUrl(musicFile), (style.music_volume / 100) * MOTION.musicGain)}><Play size={13} /> Listen</Button>}
        </div>
        {err && <p className="text-xs text-bad">{err}</p>}
        {style.music ? (
          <div className="space-y-2">
            <Slider label="Volume" value={style.music_volume ?? 25} min={0} max={100} suffix="%" onChange={(v) => set('music_volume', v)} />
            <Check label="Quieter while someone talks" checked={style.music_duck !== false} onChange={(v) => set('music_duck', v)} />
          </div>
        ) : (
          <p className="text-xs text-muted">
            {musicFiles.files.length ? 'Pick a track, or one per clip.' : 'Add MP3s you are allowed to use (drop them here), for example from the YouTube Audio Library or Pixabay Music, both free.'}
            {' '}Some campaigns only accept the original audio, so check the rules.
          </p>
        )}
      </div>

      <Button size="sm" variant="ghost" disabled={applying} onClick={onApplyAll}>
        {applying ? <Loader2 size={13} className="animate-spin" /> : <Check2 size={13} />} Use this style, motion and sound for all clips in the campaign
      </Button>
    </div>
  )
}
