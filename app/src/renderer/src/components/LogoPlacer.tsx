import { useEffect, useRef, useState } from 'react'
import { Maximize2, X } from 'lucide-react'
import { Api, Campaign, CampaignRules, LogoPos } from '@/lib/api'
import { cn } from '@/lib/utils'

// Same numbers as the export (engine.LOGO_MARGIN, 1080x1920 frame, bottom logos 120 px higher)
const OUT_W = 1080, OUT_H = 1920, MARGIN = 48, BOTTOM_EXTRA = 120
const SNAP = 0.02
const MIN_SCALE = 0.03, MAX_SCALE = 0.6

/** Where TikTok / Reels / Shorts draw their own buttons and text over a video (fractions of the frame). */
const APP_ZONES = [
  { x: 0, y: 0, w: 1, h: 0.065, label: '' },                  // status bar, Following / For You tabs
  { x: 0.855, y: 0.36, w: 0.145, h: 0.5, label: 'buttons' },  // like / comment / share column
  { x: 0, y: 0.84, w: 1, h: 0.16, label: 'name & caption' }   // account name, caption, sound
]

export interface LogoSpot { cx: number; cy: number; hf: number }

/** Centre of the logo (0-1 of the frame) and its height as a share of the frame height. */
export function logoSpot(rules: CampaignRules, aspect: number): LogoSpot {
  const w = rules.logo_scale
  const hf = (w * OUT_W * aspect) / OUT_H
  if (rules.logo_x != null && rules.logo_y != null) return { cx: rules.logo_x, cy: rules.logo_y, hf }
  const pos: LogoPos = rules.logo_position
  const cx = pos.endsWith('l') ? MARGIN / OUT_W + w / 2 : 1 - MARGIN / OUT_W - w / 2
  const cy = pos.startsWith('t') ? MARGIN / OUT_H + hf / 2 : 1 - (MARGIN + BOTTOM_EXTRA) / OUT_H - hf / 2
  return { cx, cy, hf }
}

const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v))

/**
 * A 9:16 frame from the campaign's own video with the logo on it: drag the logo anywhere, pull a
 * corner to resize. It snaps to the corners, the centre and the safe margins; hold Alt to place
 * it freely. The shaded areas are where the apps draw their own buttons.
 */
export function LogoPlacer({ api, campaign, rules, setRules, height, onExpand }: {
  api: Api; campaign: Campaign; rules: CampaignRules; setRules: (r: CampaignRules) => void
  height: number; onExpand?: () => void
}) {
  const width = Math.round((height * 9) / 16)
  const box = useRef<HTMLDivElement>(null)
  const [aspect, setAspect] = useState(0.4) // logo height / width, from the image
  const [frameOk, setFrameOk] = useState(true)
  const [guides, setGuides] = useState<{ x?: number; y?: number } | null>(null)
  const live = useRef(rules)
  live.current = rules
  const { cx, cy, hf } = logoSpot(rules, aspect)
  const w = rules.logo_scale

  const snapPoints = (scale: number, h: number) => ({
    x: [MARGIN / OUT_W + scale / 2, 0.5, 1 - MARGIN / OUT_W - scale / 2],
    y: [MARGIN / OUT_H + h / 2, 0.5, 1 - (MARGIN + BOTTOM_EXTRA) / OUT_H - h / 2]
  })

  const move = (e: React.PointerEvent) => {
    if (e.button !== 0) return
    e.preventDefault(); e.stopPropagation()
    const r = box.current!.getBoundingClientRect()
    const dx0 = (e.clientX - r.left) / r.width - cx, dy0 = (e.clientY - r.top) / r.height - cy
    const onMove = (ev: PointerEvent) => {
      const cur = live.current
      const s = logoSpot(cur, aspect)
      let x = clamp((ev.clientX - r.left) / r.width - dx0, cur.logo_scale / 2, 1 - cur.logo_scale / 2)
      let y = clamp((ev.clientY - r.top) / r.height - dy0, s.hf / 2, 1 - s.hf / 2)
      const g: { x?: number; y?: number } = {}
      if (!ev.altKey) {
        const p = snapPoints(cur.logo_scale, s.hf)
        const sx = p.x.find((v) => Math.abs(v - x) < SNAP)
        const sy = p.y.find((v) => Math.abs(v - y) < SNAP * (9 / 16))
        if (sx != null) { x = sx; g.x = sx }
        if (sy != null) { y = sy; g.y = sy }
      }
      setGuides(g)
      setRules({ ...cur, logo_x: Math.round(x * 10000) / 10000, logo_y: Math.round(y * 10000) / 10000 })
    }
    const up = () => {
      setGuides(null)
      window.removeEventListener('pointermove', onMove); window.removeEventListener('pointerup', up)
    }
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', up)
  }

  const resize = (e: React.PointerEvent) => {
    if (e.button !== 0) return
    e.preventDefault(); e.stopPropagation()
    const r = box.current!.getBoundingClientRect()
    // keep the centre where it is; the corner sets the half-width
    const start = logoSpot(live.current, aspect)
    const onMove = (ev: PointerEvent) => {
      const cur = live.current
      const half = Math.abs((ev.clientX - r.left) / r.width - start.cx)
      let scale = clamp(half * 2, MIN_SCALE, MAX_SCALE)
      // never grow past the frame edges around the centre
      scale = Math.min(scale, 2 * Math.min(start.cx, 1 - start.cx) + 1e-6,
        ((2 * Math.min(start.cy, 1 - start.cy)) * OUT_H) / (OUT_W * aspect) + 1e-6)
      setRules({ ...cur, logo_scale: Math.max(MIN_SCALE, Math.round(scale * 1000) / 1000), logo_x: start.cx, logo_y: start.cy })
    }
    const up = () => { window.removeEventListener('pointermove', onMove); window.removeEventListener('pointerup', up) }
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', up)
  }

  const handle = 'absolute h-3 w-3 rounded-sm border border-white bg-accent shadow'
  return (
    <div ref={box} className="relative shrink-0 select-none overflow-hidden rounded-xl border border-line bg-gradient-to-b from-panel-2 to-black"
      style={{ width, height }}>
      {frameOk
        ? <img src={api.campaignFrameUrl(campaign.id)} alt="" draggable={false} onError={() => setFrameOk(false)}
          className="pointer-events-none absolute inset-0 h-full w-full object-cover" />
        : <>
          <div className="pointer-events-none absolute inset-x-[12%] top-[14%] rounded bg-white/90 py-0.5 text-center font-bold text-black" style={{ fontSize: Math.max(7, width / 18) }}>HOOK TITLE</div>
          <div className="pointer-events-none absolute inset-x-[10%] bottom-[30%] text-center font-black text-white" style={{ fontSize: Math.max(8, width / 15) }}>CAPTIONS HERE</div>
        </>}
      {APP_ZONES.map((z, i) => (
        <div key={i} className="pointer-events-none absolute bg-[repeating-linear-gradient(135deg,rgba(255,255,255,0.10)_0_4px,transparent_4px_9px)]"
          style={{ left: `${z.x * 100}%`, top: `${z.y * 100}%`, width: `${z.w * 100}%`, height: `${z.h * 100}%` }}>
          {z.label && height > 360 && <span className="absolute bottom-1 left-1 rounded bg-black/50 px-1 text-[10px] text-white/80">{z.label}</span>}
        </div>
      ))}
      {!!rules.watermark_text && (
        <div className="pointer-events-none absolute inset-x-0 flex -translate-y-1/2 justify-center font-bold text-white"
          style={{ top: rules.watermark_position === 'top' ? '4.5%' : '86%', opacity: rules.watermark_opacity ?? 0.35, fontSize: Math.max(6, (rules.watermark_size ?? 0.022) * height) }}>
          {rules.watermark_text}
        </div>
      )}
      {guides?.x != null && <div className="pointer-events-none absolute inset-y-0 w-px bg-accent" style={{ left: `${guides.x * 100}%` }} />}
      {guides?.y != null && <div className="pointer-events-none absolute inset-x-0 h-px bg-accent" style={{ top: `${guides.y * 100}%` }} />}
      {campaign.logo_path && (
        <div className="group absolute cursor-move outline outline-1 outline-transparent hover:outline-accent"
          onPointerDown={move} title="Drag to move · pull a corner to resize · hold Alt to place freely"
          style={{ left: `${(cx - w / 2) * 100}%`, top: `${(cy - hf / 2) * 100}%`, width: `${w * 100}%`, height: `${hf * 100}%` }}>
          <img src={api.logoUrl(campaign.id, campaign.updated_at)} alt="logo" draggable={false}
            onLoad={(e) => { const i = e.currentTarget; if (i.naturalWidth) setAspect(i.naturalHeight / i.naturalWidth) }}
            className="pointer-events-none block h-full w-full" style={{ opacity: rules.logo_opacity }} />
          {(['-left-1.5 -top-1.5 cursor-nwse-resize', '-right-1.5 -top-1.5 cursor-nesw-resize',
            '-left-1.5 -bottom-1.5 cursor-nesw-resize', '-right-1.5 -bottom-1.5 cursor-nwse-resize'] as const).map((c) => (
            <span key={c} onPointerDown={resize} className={cn(handle, c, 'opacity-0 group-hover:opacity-100')} />
          ))}
        </div>
      )}
      {onExpand && (
        <button onClick={onExpand} title="Open a large preview"
          className="absolute right-1.5 bottom-1.5 grid h-7 w-7 place-items-center rounded-full bg-black/60 text-white hover:bg-black/80 cursor-pointer">
          <Maximize2 size={13} />
        </button>
      )}
    </div>
  )
}

/** The placer as big as the screen allows, with the size and opacity controls beside it. */
export function LogoPlacerDialog({ api, campaign, rules, setRules, onClose }: {
  api: Api; campaign: Campaign; rules: CampaignRules; setRules: (r: CampaignRules) => void; onClose: () => void
}) {
  const [h, setH] = useState(() => Math.round(window.innerHeight * 0.86))
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    const onSize = () => setH(Math.round(window.innerHeight * 0.86))
    window.addEventListener('keydown', onKey); window.addEventListener('resize', onSize)
    return () => { window.removeEventListener('keydown', onKey); window.removeEventListener('resize', onSize) }
  }, [onClose])
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center gap-6 bg-black/80 p-4 backdrop-blur-sm" onClick={onClose}>
      <div onClick={(e) => e.stopPropagation()}>
        <LogoPlacer api={api} campaign={campaign} rules={rules} setRules={setRules} height={h} />
      </div>
      <div className="w-64 space-y-4 rounded-2xl border border-line bg-panel p-4 text-sm" onClick={(e) => e.stopPropagation()}>
        <div className="flex items-center justify-between font-semibold">Logo <button onClick={onClose} className="rounded-full p-1 text-muted hover:text-ink cursor-pointer" aria-label="Close"><X size={16} /></button></div>
        <p className="text-xs text-muted">Drag the logo, pull a corner to resize. It snaps to corners and the centre, hold Alt to place it freely. Keep it off the shaded areas, where the apps show their buttons.</p>
        <div>
          <div className="mb-1 text-xs text-muted">Size · {Math.round(rules.logo_scale * 100)}% of width</div>
          <input type="range" min={3} max={60} value={Math.round(rules.logo_scale * 100)} className="w-full accent-[var(--color-accent)]"
            onChange={(e) => setRules({ ...rules, logo_scale: Number(e.target.value) / 100 })} />
        </div>
        <div>
          <div className="mb-1 text-xs text-muted">Opacity · {Math.round(rules.logo_opacity * 100)}%</div>
          <input type="range" min={20} max={100} value={Math.round(rules.logo_opacity * 100)} className="w-full accent-[var(--color-accent)]"
            onChange={(e) => setRules({ ...rules, logo_opacity: Number(e.target.value) / 100 })} />
        </div>
        <p className="text-[11px] text-muted">The X 4:5 version puts the logo at the same spot. Changes save by themselves and apply to new clips and re-renders.</p>
      </div>
    </div>
  )
}
