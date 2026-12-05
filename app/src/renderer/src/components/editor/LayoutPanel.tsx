/** Layout panel: how the clip fills the 9:16 frame (follow, split screen, PiP...), webcam box, AI upscale. */
import { useEffect, useRef, useState } from 'react'
import { Loader2, RotateCcw, ScanFace } from 'lucide-react'
import { Api, CamBox, ClipLayout, Frame, Framing, LayoutMode, ShotMode } from '@/lib/api'
import { fillWindow, FIT_ZOOM, specAt, Win } from '@/lib/framing'
import { cn, fmtTime } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Label, Select } from '@/components/ui/field'
import { Check, Color, Slider } from '@/components/editor/controls'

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
