/** Motion & sound panel: zoom punches, sound effects, background music. */
import { useState } from 'react'
import { Check as CheckIcon, FolderOpen, Loader2, Music, Play, Plus, RotateCcw, X } from 'lucide-react'
import { Api, CaptionStyle, MotionMode, SfxName } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { Select } from '@/components/ui/field'
import { Check, Choice, Slider } from '@/components/editor/controls'
import { MOTION } from '@/lib/motion'
import { errorText } from '@/lib/utils'

const ZOOM_LABEL: Record<MotionMode, string> = { off: 'Off', subtle: 'Subtle', strong: 'Strong' }

const SFX_LABEL: Record<SfxName, string> = { off: 'None', whoosh: 'Whoosh', impact: 'Impact', pop: 'Pop' }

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
    } catch (e) { setErr(errorText(e)) } finally { setBusy(false) }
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
        {applying ? <Loader2 size={13} className="animate-spin" /> : <CheckIcon size={13} />} Use this style, motion and sound for all clips in the campaign
      </Button>
    </div>
  )
}
