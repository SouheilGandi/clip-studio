/** Caption and hook title style panel. */
import { useMemo } from 'react'
import { CaptionStyle, FontInfo, StylePreset } from '@/lib/api'
import { cn } from '@/lib/utils'
import { Label, Select } from '@/components/ui/field'
import { Check, Color, Slider } from '@/components/editor/controls'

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
