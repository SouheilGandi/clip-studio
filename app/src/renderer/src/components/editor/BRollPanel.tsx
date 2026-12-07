import { useState } from 'react'
import { Clapperboard, Loader2, Trash2 } from 'lucide-react'
import type { Api, BRoll } from '@/lib/api'
import { cn, errorText } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/field'
import { Choice, Slider } from '@/components/editor/controls'

const VIDEO_EXT = /\.(mp4|mov|m4v|webm|mkv)$/i
const BROLL_EXT = /\.(mp4|mov|m4v|webm|mkv|png|jpe?g|webp)$/i
export const isVideoFile = (file: string) => VIDEO_EXT.test(file)
const MODE_LABEL = { full: 'Full screen', window: 'Small window' } as const

/** B-roll tab: videos or pictures over part of the clip, full screen or as a small window. */
export function BRollPanel({ api, items, selected, onSelect, onChange, clipLength, at }: {
  api: Api; items: BRoll[]; selected: number | null; onSelect: (i: number | null) => void
  onChange: (b: BRoll[]) => void; clipLength: number
  /** playhead, seconds from the clip start */
  at: () => number
}) {
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const set = (i: number, p: Partial<BRoll>) => onChange(items.map((x, j) => (j === i ? { ...x, ...p } : x)))
  const r1 = (v: number) => Math.round(v * 10) / 10

  const add = async (paths: string[]) => {
    if (!paths.length) return
    setErr(null); setBusy(true)
    try {
      const added: BRoll[] = []
      let s = r1(Math.min(Math.max(0, at()), Math.max(0, clipLength - 1)))
      for (const p of paths) {
        const { file } = await api.addAsset(p)
        const e = r1(Math.min(clipLength, s + 3))
        added.push({ file, s, e, mode: 'full', x: 0.5, y: 0.3, w: 0.45, from: 0 })
        s = Math.min(e, Math.max(0, clipLength - 1))
      }
      onChange([...items, ...added].slice(0, 12))
      onSelect(Math.min(11, items.length + added.length - 1))
    } catch (e) {
      setErr(errorText(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-3"
      onDragOver={(e) => e.preventDefault()}
      onDrop={(e) => {
        e.preventDefault()
        const paths = Array.from(e.dataTransfer.files).filter((f) => BROLL_EXT.test(f.name)).map((f) => window.desktop.pathForFile(f))
        if (paths.length) add(paths); else setErr('Drop MP4, MOV, WEBM or MKV videos, or PNG, JPG or WEBP pictures')
      }}>
      <div className="flex items-center gap-2">
        <Button size="sm" variant="primary" disabled={busy || items.length >= 12} onClick={async () => add(await window.desktop.pickFiles('broll'))}>
          {busy ? <Loader2 size={13} className="animate-spin" /> : <Clapperboard size={13} />} Add b-roll
        </Button>
        <span className="text-xs text-muted">or drop videos and pictures here. Each one starts at the playhead.</span>
      </div>
      {err && <p className="text-xs text-bad">{err}</p>}
      {items.map((b, i) => (
        <div key={`${b.file}-${i}`} onClick={() => onSelect(i)}
          className={cn('space-y-2 rounded-xl border p-2.5 cursor-pointer', selected === i ? 'border-accent bg-accent/[0.06]' : 'border-line')}>
          <div className="flex items-center gap-3">
            {isVideoFile(b.file)
              ? <video src={api.assetUrl(b.file)} muted preload="metadata" className="h-12 w-16 rounded bg-panel-2 object-cover" />
              : <img src={api.assetUrl(b.file)} alt="" className="h-12 w-16 rounded bg-panel-2 object-cover" />}
            <div className="flex-1 text-xs">
              <div className="font-medium">{isVideoFile(b.file) ? 'Video' : 'Picture'} · {r1(b.e - b.s)} s</div>
              <div className="text-muted tabular-nums">{r1(b.s)} s → {r1(b.e)} s</div>
            </div>
            <Button size="sm" variant="ghost" title="Remove" aria-label="Remove b-roll"
              onClick={(e) => { e.stopPropagation(); onChange(items.filter((_, j) => j !== i)); onSelect(null) }}><Trash2 size={14} /></Button>
          </div>
          {selected === i && <>
            <Choice value={b.mode} options={['full', 'window'] as const} labels={MODE_LABEL} onChange={(v) => set(i, { mode: v })} />
            {b.mode === 'window' && <>
              <Slider label="Size" value={Math.round(b.w * 100)} min={15} max={100} suffix="%" onChange={(v) => set(i, { w: v / 100 })} />
              <p className="text-[11px] text-muted">Drag the window on the preview to place it.</p>
            </>}
            <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted">
              <span>Show</span>
              <Input type="number" min={0} max={clipLength} step={0.1} value={b.s} className="h-7 w-20"
                onChange={(e) => { const s = Math.max(0, Number(e.target.value)); set(i, { s, e: Math.max(b.e, s + 0.5) }) }} />
              <span>to</span>
              <Input type="number" min={0} max={clipLength} step={0.1} value={b.e} className="h-7 w-20"
                onChange={(e) => set(i, { e: Math.max(b.s + 0.5, Number(e.target.value)) })} />
              <span>s</span>
              <button className="ml-auto underline cursor-pointer" title="Move the start to the playhead, keeping the length"
                onClick={(e) => { e.stopPropagation(); const s = r1(Math.max(0, at())); set(i, { s, e: r1(s + (b.e - b.s)) }) }}>start at playhead</button>
            </div>
            {isVideoFile(b.file) && (
              <div className="flex items-center gap-2 text-[11px] text-muted">
                <span>Play the video from</span>
                <Input type="number" min={0} step={0.5} value={b.from} className="h-7 w-20"
                  onChange={(e) => set(i, { from: Math.max(0, Number(e.target.value)) })} />
                <span>s (its own sound is not used)</span>
              </div>
            )}
          </>}
        </div>
      ))}
      {!items.length && <p className="text-xs text-muted">B-roll covers the speaker with other footage while the voice keeps playing. Use a video or a picture, full screen or as a small window. It takes the clip's colour, and captions stay on top.</p>}
    </div>
  )
}
