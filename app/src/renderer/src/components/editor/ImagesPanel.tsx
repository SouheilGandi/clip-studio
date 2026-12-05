/** Images panel: logos, pictures and emoji stickers on the clip. */
import { useState } from 'react'
import { ImagePlus, Loader2, Trash2 } from 'lucide-react'
import { Api, Overlay } from '@/lib/api'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/field'
import { Slider } from '@/components/editor/controls'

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
