import { useEffect, useMemo, useRef, useState } from 'react'
import { Pause, Play, RotateCcw } from 'lucide-react'
import { Api, CaptionLine, CaptionStyle, ClipLook, FontInfo, StylePreset } from '@/lib/api'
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
export function LivePreview({ api, jobId, campaignId, logoVersion, start, end, title, look, style, captions, width = 270 }: {
  api: Api; jobId: number; campaignId: number | null; logoVersion?: number
  start: number; end: number; title: string; look: ClipLook; style: CaptionStyle; captions: CaptionLine[]; width?: number
}) {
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
        if (look.mode === 'blur') {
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
        setT(v.currentTime)
      }
      raf = requestAnimationFrame(draw)
    }
    raf = requestAnimationFrame(draw)
    return () => cancelAnimationFrame(raf)
  }, [look.mode, s0, s1])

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
  const words = line ? wordsOf(line) : []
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
        {!playing && (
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
