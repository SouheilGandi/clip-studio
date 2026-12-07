import { Pause, Plus, Snowflake, Trash2, Type } from 'lucide-react'
import type { CaptionStyle, ClipLayout, FontInfo } from '@/lib/api'
import { cn, fmtTime } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/field'
import { Check, Choice, Color, Slider } from '@/components/editor/controls'
import { COLOR_FILTERS, ColorFilter, SPEEDS, TextBox, newText, setPiece, valueAt } from '@/lib/finishing'

type Range = [number, number]
const SPEED_LABEL = Object.fromEntries(SPEEDS.map((k) => [String(k), `${k}x`])) as Record<string, string>
const t1 = (t: number) => `${fmtTime(t)}.${Math.floor((t % 1) * 10)}`

/** Clip tab: speed and volume of the selected piece, freeze frames at the playhead. */
export function PiecePanel({ layout, start, end, piece, playhead, onLayout }: {
  layout: ClipLayout; start: number; end: number; piece: Range | null
  playhead: () => number
  onLayout: (p: Partial<ClipLayout>, key: string) => void
}) {
  const speed = piece ? valueAt(start, end, layout.splits, layout.speeds, (piece[0] + piece[1]) / 2) : 1
  const volume = piece ? valueAt(start, end, layout.splits, layout.volumes, (piece[0] + piece[1]) / 2) : 1
  const freezes = layout.freezes ?? []
  const addFreeze = () => {
    const t = Math.round(playhead() * 1000) / 1000
    if (t < start || t > end) return
    onLayout({ freezes: [...freezes.filter((f) => Math.abs(f.t - t) > 0.05), { t, d: 1 }].sort((a, b) => a.t - b.t) }, 'freeze')
  }
  return (
    <div className="space-y-3">
      <span className="text-xs font-semibold">Selected piece</span>
      {!piece ? (
        <p className="text-xs text-muted">Click a piece on the timeline to change its speed or volume. With no splits, the piece is the whole clip.</p>
      ) : (
        <>
          <p className="text-[11px] text-muted tabular-nums">{t1(piece[0])} → {t1(piece[1])} · {(piece[1] - piece[0]).toFixed(1)} s</p>
          <div>
            <div className="mb-1 text-[11px] text-muted">Speed</div>
            <Choice value={String(speed)} options={SPEEDS.map(String)} labels={SPEED_LABEL}
              onChange={(v) => onLayout({ speeds: setPiece(layout.speeds, piece, Number(v)) }, 'speed')} />
          </div>
          <Slider label="Volume" value={Math.round(volume * 100)} min={0} max={200} step={5} suffix="%"
            onChange={(v) => onLayout({ volumes: setPiece(layout.volumes, piece, v / 100) }, 'volume')} />
        </>
      )}
      <div className="space-y-1.5">
        <div className="flex items-center justify-between">
          <span className="text-[11px] text-muted">Freeze frames {freezes.length > 0 && `· ${freezes.length}`}</span>
          <Button size="sm" variant="ghost" onClick={addFreeze} title="Hold the picture still at the playhead for a moment"><Snowflake size={12} /> Freeze here</Button>
        </div>
        {freezes.map((f, i) => (
          <div key={f.t} className="flex items-center gap-2 text-xs">
            <Pause size={11} className="text-muted" />
            <span className="w-14 tabular-nums">{t1(f.t)}</span>
            <input type="range" min={0.2} max={5} step={0.1} value={f.d} aria-label="Freeze length" className="flex-1 accent-[var(--color-accent)]"
              onChange={(e) => onLayout({ freezes: freezes.map((x, j) => (j === i ? { ...x, d: Number(e.target.value) } : x)) }, 'freeze-d')} />
            <span className="w-9 tabular-nums text-muted">{f.d.toFixed(1)} s</span>
            <button onClick={() => onLayout({ freezes: freezes.filter((_, j) => j !== i) }, 'freeze')} title="Remove" aria-label="Remove freeze"
              className="text-muted hover:text-bad cursor-pointer"><Trash2 size={12} /></button>
          </div>
        ))}
      </div>
    </div>
  )
}

/** Style tab: colour of the picture. */
export function ColorPanel({ style, onChange }: { style: CaptionStyle; onChange: (s: CaptionStyle) => void }) {
  const set = <K extends keyof CaptionStyle>(k: K, v: CaptionStyle[K]) => onChange({ ...style, [k]: v })
  const filters = Object.fromEntries(COLOR_FILTERS.map((f) => [f.id, f.label])) as Record<ColorFilter, string>
  const touched = (style.brightness ?? 0) || (style.contrast ?? 0) || (style.saturation ?? 0) || (style.color_filter ?? 'none') !== 'none'
  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <span className="text-xs font-semibold">Colour</span>
        {!!touched && <button className="text-[11px] text-muted underline cursor-pointer"
          onClick={() => onChange({ ...style, brightness: 0, contrast: 0, saturation: 0, color_filter: 'none' })}>Reset</button>}
      </div>
      <div className="flex flex-wrap gap-1.5">
        {COLOR_FILTERS.map((f) => (
          <button key={f.id} onClick={() => set('color_filter', f.id)}
            className={cn('rounded-full border px-2.5 py-1 text-xs cursor-pointer',
              (style.color_filter ?? 'none') === f.id ? 'border-accent bg-accent/15' : 'border-line hover:bg-panel-2')}>{filters[f.id]}</button>
        ))}
      </div>
      <Slider label="Brightness" value={style.brightness ?? 0} min={-100} max={100} onChange={(v) => set('brightness', v)} />
      <Slider label="Contrast" value={style.contrast ?? 0} min={-100} max={100} onChange={(v) => set('contrast', v)} />
      <Slider label="Saturation" value={style.saturation ?? 0} min={-100} max={100} onChange={(v) => set('saturation', v)} />
    </div>
  )
}

/** Motion tab: the clip's original sound. */
export function SoundPanel({ style, layout, onStyle, onLayout }: {
  style: CaptionStyle; layout: ClipLayout; onStyle: (s: CaptionStyle) => void; onLayout: (p: Partial<ClipLayout>, key: string) => void
}) {
  return (
    <div className="space-y-2 border-t border-line pt-4">
      <span className="text-xs font-semibold">Original sound</span>
      <Check label="Clean up the voice (less hum and background noise, even level)" checked={!!style.voice_clean}
        onChange={(v) => onStyle({ ...style, voice_clean: v })} />
      <Check label="Mute the original sound in this clip (music and effects stay)" checked={!!layout.mute}
        onChange={(v) => onLayout({ mute: v }, 'mute')} />
      <p className="text-[11px] text-muted">Change the volume of one part from the Clip tab: click a piece on the timeline.</p>
    </div>
  )
}

/** Text tab: free text boxes at any moment. Drag them on the preview. */
export function TextPanel({ texts, selected, onSelect, onChange, fonts, clipLength, at }: {
  texts: TextBox[]; selected: number | null; onSelect: (i: number | null) => void
  onChange: (t: TextBox[]) => void; fonts: FontInfo[]; clipLength: number
  /** playhead, seconds from the clip start */
  at: () => number
}) {
  const set = (i: number, p: Partial<TextBox>) => onChange(texts.map((x, j) => (j === i ? { ...x, ...p } : x)))
  return (
    <div className="space-y-3">
      <Button size="sm" variant="primary" disabled={texts.length >= 12}
        onClick={() => { onChange([...texts, newText()]); onSelect(texts.length) }}><Plus size={13} /> Add text</Button>
      {texts.length === 0 && <p className="text-xs text-muted">Text boxes show on top of the video, separate from the captions and the hook title. Drag them on the preview to place them.</p>}
      {texts.map((t, i) => (
        <div key={i} onClick={() => onSelect(i)} className={cn('space-y-2 rounded-xl border p-2.5', selected === i ? 'border-accent bg-accent/[0.06]' : 'border-line')}>
          <div className="flex items-center gap-2">
            <Type size={13} className="text-muted" />
            <Input value={t.text} onChange={(e) => set(i, { text: e.target.value })} className="h-8 flex-1" />
            <button onClick={(e) => { e.stopPropagation(); onChange(texts.filter((_, j) => j !== i)); onSelect(null) }} title="Remove" aria-label="Remove text"
              className="text-muted hover:text-bad cursor-pointer"><Trash2 size={13} /></button>
          </div>
          {selected === i && <>
            <Slider label="Size" value={t.size} min={20} max={200} onChange={(v) => set(i, { size: v })} />
            <div className="flex flex-wrap items-center gap-3">
              <Color label="Text" value={t.color} onChange={(v) => set(i, { color: v })} />
              <Check label="Box behind" checked={!!t.bg} onChange={(v) => set(i, { bg: v ? '#000000' : '' })} />
              {t.bg && <Color label="Box" value={t.bg} onChange={(v) => set(i, { bg: v })} />}
            </div>
            <select value={t.font} onChange={(e) => set(i, { font: e.target.value })} aria-label="Font"
              className="h-8 w-full rounded-lg border border-line bg-panel-2 px-2 text-xs cursor-pointer">
              <option value="">Hook title font</option>
              {fonts.map((f) => <option key={f.name} value={f.name}>{f.name}</option>)}
            </select>
            <div className="flex items-center gap-2 text-[11px] text-muted">
              <span>Show</span>
              <Input type="number" min={0} max={clipLength} step={0.1} value={t.s ?? ''} placeholder="start" className="h-7 w-20"
                onChange={(e) => set(i, { s: e.target.value === '' ? null : Number(e.target.value) })} />
              <span>to</span>
              <Input type="number" min={0} max={clipLength} step={0.1} value={t.e ?? ''} placeholder="end" className="h-7 w-20"
                onChange={(e) => set(i, { e: e.target.value === '' ? null : Number(e.target.value) })} />
              <span>s</span>
              <button className="ml-auto underline cursor-pointer" title="Start at the playhead"
                onClick={() => set(i, { s: Math.max(0, Math.round(at() * 10) / 10) })}>from playhead</button>
            </div>
          </>}
        </div>
      ))}
    </div>
  )
}
