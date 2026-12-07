/** The live 9:16 preview: draws the layout on a canvas and the captions, title, logo and overlays on top, like the export. */
import { useEffect, useMemo, useRef, useState } from 'react'
import { Loader2, Pause, Play } from 'lucide-react'
import { Api, BRoll, Media, CaptionLine, CaptionStyle, ClipLayout, ClipLook, Frame, Framing, Overlay } from '@/lib/api'
import { facesAt, fillWindow, fitGeometry, FIT_ZOOM, gameWindow, OUT_H, OUT_W, Spec, specAt, Src, Win } from '@/lib/framing'
import { cn, fmtTime } from '@/lib/utils'
import { followPointer } from '@/lib/drag'
import { isFiller, paddedRange, splitHook, wordsOf } from '@/lib/captions'
import { MOTION, MotionPreview, zoomAt } from '@/lib/motion'
import { Join, joinLook } from '@/lib/transitions'
import { cssColor, TextBox, valueAt } from '@/lib/finishing'
import { useFonts } from '@/components/editor/hooks'

const LOGO_MARGIN = 48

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
      const pipStyle = { shape: 'rounded', pos: 'tr', size: 0.38, ...(layout.pip ?? {}) }
      const k = W / OUT_W
      let { x: cx, y: cy, w: cw, h: ch } = layout.cam
      const bw = Math.round(OUT_W * clampN(pipStyle.size, 0.2, 0.6) / 2) * 2
      let bh = bw
      if (pipStyle.shape === 'circle') {
        const side = Math.min(cw * vw, ch * vh)
        cx = cx + (cw - side / vw) / 2; cy = cy + (ch - side / vh) / 2; cw = side / vw; ch = side / vh
      } else bh = Math.round((bw * ch * vh) / (cw * vw) / 2) * 2
      const ox = (pipStyle.pos === 'tl' || pipStyle.pos === 'bl' ? 44 : OUT_W - bw - 44) * k
      const oy = (pipStyle.pos === 'tl' || pipStyle.pos === 'tr' ? 200 : OUT_H - bh - 420) * k
      ctx.save()
      ctx.beginPath()
      if (pipStyle.shape === 'circle') ctx.arc(ox + (bw * k) / 2, oy + (bh * k) / 2, (bw * k) / 2, 0, Math.PI * 2)
      else ctx.roundRect(ox, oy, bw * k, bh * k, bw * 0.08 * k)
      ctx.clip()
      ctx.drawImage(v, cx * vw, cy * vh, cw * vw, ch * vh, ox, oy, bw * k, bh * k)
      ctx.restore()
    }
  }
}

export function LivePreview({ api, media, campaignId, logoVersion, start, end, title, look, style, captions, width = 270,
  layout, overlays, onOverlays, selectedOverlay, onSelectOverlay, cuts = [], framing = null, onLayout, pickFace = false, onTime, motion, seekRef, playheadRef, joins,
  onTexts, selectedText = null, onSelectText, onBroll, selectedBroll = null, onSelectBroll }: {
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
  /** kept at the playhead (source seconds) every frame, without re-rendering anyone (the clip timeline reads it) */
  playheadRef?: React.MutableRefObject<number>
  /** the clip's joins and kept pieces: a hint of each transition and the jump-cut zoom */
  joins?: { joins: Join[]; keeps: [number, number][] }
  /** set to move the text boxes (layout.texts) with the mouse */
  onTexts?: (t: TextBox[]) => void
  selectedText?: number | null; onSelectText?: (i: number | null) => void
  /** set to move b-roll windows (layout.broll) with the mouse */
  onBroll?: (b: BRoll[]) => void
  selectedBroll?: number | null; onSelectBroll?: (i: number | null) => void
}) {
  const playhead = useRef(playheadRef)
  playhead.current = playheadRef
  // the export's text (libass) is smaller than a CSS font of the same size: scale each font like it
  const fontList = useFonts(api)
  const fz = (name: string) => fontList.find((f) => f.name === name)?.scale ?? 1
  const cutsRef = useRef(cuts)
  cutsRef.current = cuts
  const live = useRef({ layout, framing, pickFace, start, end })
  live.current = { layout, framing, pickFace, start, end }
  // a freeze frame being held: the video waits, paused, until `until` (performance.now ms)
  const hold = useRef<{ until: number; t: number } | null>(null)
  const prevTT = useRef(-1)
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
  const jobProxy = proxy && proxy.job === jobId ? proxy : null
  const base = useRef(0)
  base.current = jobProxy ? jobProxy.from : 0
  const now = () => (video.current ? video.current.currentTime + base.current : s0)
  const seek = (time: number) => {
    const v = video.current
    if (v) v.currentTime = Math.max(0, time - base.current)
  }
  const resume = useRef<{ t: number; play: boolean } | null>(null)
  // the original is only played if the copy can't be made (or takes over 15 s the first time)
  const [fallbackJob, setFallbackJob] = useState<string | null>(null)
  const useOriginal = !jobProxy && fallbackJob === jobId
  useEffect(() => {
    if (jobProxy) return
    const id = setTimeout(() => setFallbackJob(jobId), 15000)
    return () => clearTimeout(id)
  }, [jobId, !!jobProxy]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (jobProxy && jobProxy.from <= Math.max(0, s0 - 0.5) && jobProxy.to >= s1 - 0.05) return
    let gone = false
    const id = setTimeout(() => {
      media.preview(s0, s1).then((p) => {
        if (gone) return
        const v = video.current
        resume.current = { t: now(), play: !!v && !v.paused }
        setProxy({ job: jobId, ...p })
      }).catch(() => setFallbackJob(jobId))
    }, jobProxy ? 700 : 0) // while trimming, wait until the handle rests
    return () => { gone = true; clearTimeout(id) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jobId, s0, s1, jobProxy?.url])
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
        // speed and volume of the piece under the playhead, freeze frames (finishing.retime)
        const { layout: L, start: cs, end: ce } = live.current
        const inside = tt >= cs && tt <= ce
        const rate = inside ? valueAt(cs, ce, L.splits, L.speeds, tt) : 1
        if (Math.abs(v.playbackRate - rate) > 1e-3) v.playbackRate = rate
        const vol = L.mute ? 0 : Math.min(1, inside ? valueAt(cs, ce, L.splits, L.volumes, tt) : 1)
        if (Math.abs(v.volume - vol) > 1e-3) v.volume = vol
        const h = hold.current
        if (h) {
          if (performance.now() >= h.until) { hold.current = null; v.play().catch(() => {}) }
        } else if (!v.paused && prevTT.current >= 0 && tt > prevTT.current && tt - prevTT.current < 0.5) {
          const f = (L.freezes ?? []).find((x) => x.t > prevTT.current && x.t <= tt)
          if (f) { hold.current = { until: performance.now() + f.d * 1000, t: f.t }; v.pause() }
        }
        prevTT.current = tt
        if (playhead.current) playhead.current.current = tt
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
    followPointer(move)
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
    if (hold.current) { hold.current = null; setPlaying(false); return }
    if (v.paused) {
      const at = now()
      if (at < s0 || at >= s1) seek(s0)
      v.play().catch(() => {}); setPlaying(true)
    } else {
      v.pause(); setPlaying(false)
    }
  }

  // Space / K play or pause, arrows jump 2 s, J L 1 s, comma / full stop 0.1 s (not while
  // typing); captions and the clip timeline can move the playhead
  const keys = useRef({ toggle, seek, s0, s1 })
  keys.current = { toggle, seek, s0, s1 }
  useEffect(() => {
    const jump = (x: number, back = false) => {
      const k = keys.current
      let at = Math.min(Math.max(x, k.s0), k.s1 - 0.05)
      // stepping back into a cut part lands before it (playing would skip forward over it again)
      const cut = back && cutsRef.current.find(([a, b]) => at >= a && at < b - 0.02)
      if (cut) at = Math.max(k.s0, cut[0] - 0.05)
      k.seek(at); setT(at)
      if (playhead.current) playhead.current.current = at
    }
    if (seekRef) seekRef.current = jump
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement | null
      if (e.ctrlKey || e.metaKey || e.altKey || e.shiftKey || !el) return
      if (el.isContentEditable || ['TEXTAREA', 'SELECT', 'BUTTON'].includes(el.tagName)) return
      if (el.tagName === 'INPUT' && !['checkbox', 'radio', 'range', 'color'].includes((el as HTMLInputElement).type)) return
      const v = video.current
      if (!v) return
      const at = v.currentTime + base.current
      const step: Record<string, number> = { ArrowLeft: -2, ArrowRight: 2, j: -1, l: 1, ',': -0.1, '.': 0.1 }
      const key = e.key.length === 1 ? e.key.toLowerCase() : e.key
      if (e.code === 'Space' || key === 'k') { e.preventDefault(); keys.current.toggle() }
      else if (key in step) { e.preventDefault(); jump(at + step[key], step[key] < 0) }
    }
    window.addEventListener('keydown', onKey)
    return () => { window.removeEventListener('keydown', onKey); if (seekRef) seekRef.current = null }
  }, [seekRef])

  const jl = joins ? joinLook(joins.joins, joins.keeps, t) : { zoom: 1, css: {}, veil: null, veilOpacity: 0 }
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
    fontSize: style.size * k * fz(style.font),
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
        <video ref={video} src={jobProxy ? api.fileUrl(jobProxy.url) : useOriginal ? media.source : undefined} preload="auto" muted={false}
          className="pointer-events-none absolute left-0 top-0 h-px w-px opacity-0" playsInline onLoadedMetadata={onLoaded}
          onPause={() => { if (!hold.current) setPlaying(false) }} onPlay={() => setPlaying(true)} />
        <canvas ref={canvas} width={cw} height={ch} onClick={onCanvasClick} onPointerDown={onPointerDown}
          style={{ ...jl.css, filter: [cssColor(style), jl.css.filter].filter(Boolean).join(' ') || undefined, transform: `scale(${(motion && motion.mode !== 'off' ? zoomAt(motion.mode, motion.punches, t) : 1) * jl.zoom})`, transformOrigin: `50% ${MOTION.zoomY * 100}%` }}
          className={cn('absolute inset-0 h-full w-full', pickFace ? 'cursor-crosshair' : onLayout ? 'cursor-grab active:cursor-grabbing' : '')} />
        {(layout.broll ?? []).map((b, i) => {
          const rel = t - start
          const visible = rel >= b.s && rel < b.e
          // a window being placed stays visible (dimmed); full-screen b-roll only shows in its time
          if (!visible && !(onBroll && b.mode === 'window' && selectedBroll === i)) return null
          return <BRollView key={`${b.file}-${i}`} api={api} b={b} rel={rel} playing={playing && visible} dim={!visible}
            rate={rel + start >= start && rel + start <= end ? valueAt(start, end, layout.splits, layout.speeds, t) : 1}
            filter={cssColor(style)} width={width} height={height} selected={selectedBroll === i} editable={!!onBroll}
            onSelect={() => onSelectBroll?.(i)} onChange={(n) => onBroll?.((layout.broll ?? []).map((x, j) => (j === i ? n : x)))} />
        })}
        {jl.veil && jl.veilOpacity > 0.01 && <div className="pointer-events-none absolute inset-0" style={{ background: jl.veil, opacity: jl.veilOpacity }} />}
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
              fontFamily: `"${style.title_font}", sans-serif`, fontSize: style.title_size * k * fz(style.title_font), color: style.title_color,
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
              fontFamily: `"${style.font}", sans-serif`, fontSize: Math.max(14, OUT_H * look.watermark.size) * k * fz(style.font),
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
        {(layout.texts ?? []).map((tb, i) => {
          const rel = t - start
          const visible = (tb.s == null || rel >= tb.s) && (tb.e == null || rel <= tb.e)
          if (!visible && !onTexts) return null
          return <TextBoxView key={i} tb={tb} k={k} scale={fz(tb.font || style.title_font)} width={width} height={height} dim={!visible} font={tb.font || style.title_font}
            selected={selectedText === i} editable={!!onTexts} onSelect={() => onSelectText?.(i)}
            onChange={(n) => onTexts?.((layout.texts ?? []).map((x, j) => (j === i ? n : x)))} />
        })}
        {card && (
          <div className="pointer-events-none absolute inset-x-0 flex -translate-y-1/2 justify-center" style={{ top: 0.36 * height }}>
            <span key={card.t} className="animate-[cs-card_240ms_ease-out]" style={{
              fontFamily: `"${style.title_font}", sans-serif`, fontWeight: 900, fontSize: 0.085 * OUT_H * k * fz(style.title_font), color: '#fff',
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
        {!jobProxy && !useOriginal && (
          <div className="pointer-events-none absolute inset-x-0 bottom-3 flex justify-center">
            <span className="flex items-center gap-1.5 rounded-full bg-black/60 px-2.5 py-1 text-[11px] text-white">
              <Loader2 size={11} className="animate-spin" /> Preparing a smooth preview…
            </span>
          </div>
        )}
        {!playing && !onOverlays && !onTexts && !onBroll && !pickFace && (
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
    followPointer(move)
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
    followPointer(move)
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

/** One b-roll (layout.broll) over the preview, kept in step with the clip like the export. */
function BRollView({ api, b, rel, playing, rate, filter, width, height, selected, editable, dim, onSelect, onChange }: {
  api: Api; b: BRoll; rel: number; playing: boolean; rate: number; filter: string; width: number; height: number
  selected: boolean; editable: boolean; dim: boolean; onSelect: () => void; onChange: (b: BRoll) => void
}) {
  const v = useRef<HTMLVideoElement>(null)
  const video = /\.(mp4|mov|m4v|webm|mkv)$/i.test(b.file)
  useEffect(() => {
    const el = v.current
    if (!el) return
    // where the export is in the b-roll: from `from`, then looping the whole file (ffmpeg -stream_loop)
    const into = Math.max(0, rel - b.s)
    const d = el.duration
    let want = b.from + into
    if (d && isFinite(d) && want >= d) want = d - b.from > 0.05 ? (into - (d - b.from)) % d : 0
    if (Math.abs(el.currentTime - want) > 0.3) el.currentTime = want
    if (Math.abs(el.playbackRate - rate) > 1e-3) el.playbackRate = rate
    if (playing && el.paused) el.play().catch(() => {})
    else if (!playing && !el.paused) el.pause()
  })
  const win = b.mode === 'window'
  const drag = (e: React.PointerEvent) => {
    if (!editable) return
    e.preventDefault(); e.stopPropagation()
    onSelect()
    if (!win) return
    const x0 = e.clientX, y0 = e.clientY, st = { ...b }
    const clamp = (n: number) => Math.round(Math.min(1, Math.max(0, n)) * 1000) / 1000
    followPointer((ev) => onChange({ ...st, x: clamp(st.x + (ev.clientX - x0) / width), y: clamp(st.y + (ev.clientY - y0) / height) }))
  }
  const style: React.CSSProperties = win
    ? { left: b.x * width, top: b.y * height, width: b.w * width, transform: 'translate(-50%, -50%)' }
    : { left: 0, top: 0, width, height }
  const media = win ? 'block h-auto w-full' : 'block h-full w-full object-cover'
  return (
    <div onPointerDown={drag} className={cn('absolute', editable ? (win ? 'cursor-move' : 'cursor-pointer') : 'pointer-events-none',
      selected && editable && 'outline outline-2 outline-accent')} style={{ ...style, opacity: dim ? 0.4 : 1, filter: filter || undefined }}>
      {video
        ? <video ref={v} src={api.assetUrl(b.file)} muted playsInline preload="auto" className={media} />
        : <img src={api.assetUrl(b.file)} alt="" draggable={false} className={media} />}
    </div>
  )
}

/** A free text box (layout.texts), drawn like the export's .ass box; drag to move it. */
function TextBoxView({ tb, k, scale, width, height, font, selected, editable, dim, onSelect, onChange }: {
  tb: TextBox; k: number; scale: number; width: number; height: number; font: string; selected: boolean; editable: boolean; dim: boolean
  onSelect: () => void; onChange: (t: TextBox) => void
}) {
  const drag = (e: React.PointerEvent) => {
    if (!editable) return
    e.preventDefault(); e.stopPropagation()
    onSelect()
    const x0 = e.clientX, y0 = e.clientY, st = { ...tb }
    const clamp = (v: number) => Math.round(Math.min(0.97, Math.max(0.03, v)) * 1000) / 1000
    followPointer((ev) => onChange({ ...st, x: clamp(st.x + (ev.clientX - x0) / width), y: clamp(st.y + (ev.clientY - y0) / height) }))
  }
  return (
    <div onPointerDown={drag} className={cn('absolute whitespace-pre text-center', editable ? 'cursor-move' : 'pointer-events-none',
      selected && editable && 'outline outline-2 outline-offset-2 outline-accent')}
      style={{
        left: tb.x * width, top: tb.y * height, transform: 'translate(-50%, -50%)', opacity: dim ? 0.35 : 1,
        fontFamily: `"${font}", sans-serif`, fontSize: tb.size * k * scale, color: tb.color, lineHeight: 1.15,
        background: tb.bg || undefined, padding: tb.bg ? `${4 * k}px ${14 * k}px` : undefined, borderRadius: tb.bg ? 4 * k : undefined,
        WebkitTextStroke: tb.bg ? undefined : `${4 * k}px #000`, paintOrder: 'stroke fill',
        textShadow: tb.bg ? undefined : `${2 * k}px ${2 * k}px 0 rgba(0,0,0,0.5)`
      }}>{tb.text}</div>
  )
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
