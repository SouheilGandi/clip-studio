import { useEffect, useMemo, useRef, useState } from 'react'
import { ImagePlus, Loader2, Pause, Play, RotateCcw, ScanFace, Trash2 } from 'lucide-react'
import { Api, CamBox, CaptionLine, CaptionStyle, ClipLayout, ClipLook, FontInfo, LayoutMode, Overlay, StylePreset } from '@/lib/api'
import { cn, fmtTime } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Input, Label, Select } from '@/components/ui/field'

const OUT_W = 1080
const OUT_H = 1920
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

/**
 * Live 9:16 preview: the source video drawn on a canvas with the crop mode, and the captions,
 * hook title and logo drawn on top with HTML, at the same sizes and positions as the render.
 * Face-follow is previewed as a centre crop (the face tracking only happens on render).
 */
export function LivePreview({ api, jobId, campaignId, logoVersion, start, end, title, look, style, captions, width = 270,
  layout, overlays, onOverlays, selectedOverlay, onSelectOverlay, cuts = [] }: {
  api: Api; jobId: number; campaignId: number | null; logoVersion?: number
  start: number; end: number; title: string; look: ClipLook; style: CaptionStyle; captions: CaptionLine[]; width?: number
  layout: ClipLayout; overlays: Overlay[]; onOverlays?: (o: Overlay[]) => void
  selectedOverlay?: number | null; onSelectOverlay?: (i: number | null) => void
  cuts?: [number, number][]
}) {
  const cutsRef = useRef(cuts)
  cutsRef.current = cuts
  const video = useRef<HTMLVideoElement>(null)
  const canvas = useRef<HTMLCanvasElement>(null)
  const [t, setT] = useState(start)
  const [playing, setPlaying] = useState(false)
  const k = width / OUT_W
  const height = Math.round(width * OUT_H / OUT_W)
  const s0 = start - look.pad
  const s1 = end + look.pad

  // keep the video inside the clip range
  useEffect(() => {
    const v = video.current
    if (!v) return
    v.currentTime = s0
    setT(s0)
  }, [s0, jobId])

  useEffect(() => {
    let raf = 0
    const draw = () => {
      const v = video.current
      const c = canvas.current
      if (v && c && v.readyState >= 2) {
        const ctx = c.getContext('2d')!
        const vw = v.videoWidth
        const vh = v.videoHeight
        const W = c.width
        const H = c.height
        ctx.filter = 'none'
        if (layout.mode === 'split') {
          const cam = layout.cam ?? { x: 0, y: 0, w: 0.3, h: 0.3 }
          const camH = Math.round(H * layout.split)
          // webcam: cover-fit the box into the top band
          const bw = cam.w * vw, bh = cam.h * vh
          const sc = Math.max(W / bw, camH / bh)
          const sw = W / sc, sh = camH / sc
          ctx.drawImage(v, cam.x * vw + (bw - sw) / 2, cam.y * vh + (bh - sh) / 2, sw, sh, 0, 0, W, camH)
          // gameplay: centre crop to the bottom band's shape
          const gh = H - camH
          const ar = W / gh
          const cw = Math.min(vw, vh * ar)
          const ch = cw / ar
          ctx.drawImage(v, (vw - cw) / 2, (vh - ch) / 2, cw, ch, 0, camH, W, gh)
        } else if (layout.mode === 'blur') {
          const sc = Math.max(W / vw, H / vh)
          ctx.filter = 'blur(12px) brightness(0.92)'
          ctx.drawImage(v, (W - vw * sc) / 2, (H - vh * sc) / 2, vw * sc, vh * sc)
          ctx.filter = 'none'
          const fh = vh * (W / vw)
          ctx.drawImage(v, 0, (H - fh) / 2, W, fh)
        } else {
          const cw = vh * 9 / 16
          ctx.drawImage(v, (vw - cw) / 2, 0, cw, vh, 0, 0, W, H)
        }
        if (v.currentTime >= s1) {
          v.currentTime = s0
        }
        // skip what the export will cut (pauses, filler words)
        const cut = cutsRef.current.find(([a, b]) => v.currentTime >= a && v.currentTime < b - 0.02)
        if (cut) v.currentTime = cut[1]
        setT(v.currentTime)
      }
      raf = requestAnimationFrame(draw)
    }
    raf = requestAnimationFrame(draw)
    return () => cancelAnimationFrame(raf)
  }, [layout.mode, layout.cam, layout.split, s0, s1])

  const toggle = () => {
    const v = video.current
    if (!v) return
    if (v.paused) {
      if (v.currentTime < s0 || v.currentTime >= s1) v.currentTime = s0
      v.play(); setPlaying(true)
    } else {
      v.pause(); setPlaying(false)
    }
  }

  const line = look.show_captions ? captions.find((c) => t >= c.s && t < c.e + 0.15) : undefined
  const words = line ? wordsOf(line).filter((w) => !(style.cut_fillers && isFiller(w.w))) : []
  const active = words.findIndex((w, i) => t >= w.s && t < (words[i + 1]?.s ?? w.e + 0.15))
  const showTitle = look.show_title && title && t - s0 < style.title_duration
  const logo = look.logo && campaignId != null ? look.logo : null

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
    top: (style.position / 100) * height,
    left: 60 * k,
    right: 60 * k
  }

  return (
    <div style={{ width }} className="select-none">
      <div className="relative overflow-hidden rounded-xl border border-line bg-black" style={{ width, height }}>
        <video ref={video} src={api.sourceUrl(jobId)} className="hidden" preload="auto" muted={false}
          onPause={() => setPlaying(false)} onPlay={() => setPlaying(true)} />
        <canvas ref={canvas} width={360} height={640} className="absolute inset-0 h-full w-full" onClick={toggle} />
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
        {showTitle && (
          <div className="pointer-events-none absolute inset-x-0 flex justify-center" style={{ top: (style.title_position / 100) * height }}>
            <span style={{
              fontFamily: `"${style.title_font}", sans-serif`, fontSize: style.title_size * k, color: style.title_color,
              background: style.title_bg, padding: `${10 * k}px ${18 * k}px`, maxWidth: (OUT_W - 160) * k, textAlign: 'center', lineHeight: 1.15
            }}>{title}</span>
          </div>
        )}
        {logo && (
          <img src={api.logoUrl(campaignId!, logoVersion)} alt="" className="pointer-events-none absolute"
            style={{
              width: OUT_W * logo.scale * k, opacity: logo.opacity,
              ...(logo.pos.startsWith('t') ? { top: LOGO_MARGIN * k } : { bottom: (LOGO_MARGIN + 120) * k }),
              ...(logo.pos.endsWith('l') ? { left: LOGO_MARGIN * k } : { right: LOGO_MARGIN * k })
            }} />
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
        {style.progress && style.progress !== 'none' && (
          <div className="pointer-events-none absolute left-0" style={{
            [style.progress === 'top' ? 'top' : 'bottom']: 0, height: Math.max(2, style.progress_height * k),
            width: `${Math.min(100, Math.max(0, ((t - s0) / (s1 - s0)) * 100))}%`, background: style.progress_color
          }} />
        )}
        {!playing && !onOverlays && (
          <button onClick={toggle} className="absolute inset-0 grid place-items-center bg-black/10 cursor-pointer">
            <span className="grid h-11 w-11 place-items-center rounded-full bg-black/60"><Play size={18} className="text-white" /></span>
          </button>
        )}
      </div>
      <div className="mt-1.5 flex items-center gap-2 text-[11px] text-muted">
        <button onClick={toggle} className="cursor-pointer hover:text-ink">{playing ? <Pause size={13} /> : <Play size={13} />}</button>
        <div className="h-1 flex-1 overflow-hidden rounded-full bg-panel-2">
          <div className="h-full bg-accent" style={{ width: `${Math.min(100, Math.max(0, ((t - s0) / (s1 - s0)) * 100))}%` }} />
        </div>
        <span className="tabular-nums">{fmtTime(Math.max(0, t - s0))}</span>
      </div>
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
  { id: 'face', label: 'Face follow', hint: 'Crop follows the speaker' },
  { id: 'blur', label: 'Blur background', hint: 'Whole frame over a blurred copy' },
  { id: 'center', label: 'Center crop', hint: 'Fixed middle of the frame' },
  { id: 'split', label: 'Split screen', hint: 'Streamer cam on top, gameplay below' }
]

/** Source frame with a box you drag/resize to mark the streamer's webcam. */
function CamPicker({ api, jobId, at, cam, onChange }: {
  api: Api; jobId: number; at: number; cam: CamBox; onChange: (c: CamBox) => void
}) {
  const box = useRef<HTMLDivElement>(null)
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
    <div ref={box} className="relative overflow-hidden rounded-lg border border-line bg-black">
      <video src={`${api.sourceUrl(jobId)}#t=${at.toFixed(2)}`} muted preload="auto" className="block w-full" />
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

export function LayoutPanel({ api, jobId, clipId, at, layout, channel, onChange }: {
  api: Api; jobId: number; clipId: number; at: number; layout: ClipLayout; channel: string | null; onChange: (l: ClipLayout) => void
}) {
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState<string | null>(null)

  async function detect() {
    setBusy(true); setNote(null)
    try {
      const r = await api.detectCam(clipId)
      if (r.cam) onChange({ ...layout, mode: 'split', cam: r.cam, split: r.split })
      setNote(r.source === 'saved' ? 'Using the webcam box you saved before.' : r.source === 'auto' ? 'Found a face. Adjust the box if needed.' : 'No face found. Drag the box over the webcam.')
    } catch (e) {
      setNote(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  const pick = (mode: LayoutMode) => {
    onChange({ ...layout, mode })
    if (mode === 'split' && !layout.cam) detect()
  }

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
      {layout.mode === 'split' && (
        <div className="space-y-3">
          <div className="flex items-center gap-2">
            <Button size="sm" disabled={busy} onClick={detect}>
              {busy ? <Loader2 size={13} className="animate-spin" /> : <ScanFace size={13} />} Find webcam
            </Button>
            <span className="text-xs text-muted">{note ?? 'Drag the box over the streamer\'s webcam, drag its corner to resize.'}</span>
          </div>
          <CamPicker api={api} jobId={jobId} at={at} cam={layout.cam ?? { x: 0.65, y: 0.02, w: 0.33, h: 0.33 }}
            onChange={(cam) => onChange({ ...layout, cam })} />
          <Slider label="Webcam height" value={Math.round(layout.split * 100)} min={20} max={70} suffix="%"
            onChange={(v) => onChange({ ...layout, split: v / 100 })} />
          <p className="text-[11px] text-muted">
            Saved {channel ? <>for <b>{channel}</b></> : 'for this campaign'} when you save, so their next videos start with this box.
          </p>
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
