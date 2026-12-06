import { ArrowDown, ArrowUp, Layers, Loader2, Minus, Plus, RotateCcw, Trash2 } from 'lucide-react'
import { ClipEdit, EDIT_LIMITS, EditKind, EditPart, TRANSITIONS, Transition, editTotal } from '@/lib/api'
import { cn, fmtTime } from '@/lib/utils'
import { Button } from '@/components/ui/button'

const round = (v: number) => Math.round(v * 100) / 100

/** Why a set of moments can't be an edit (null = fine). Same limits as the backend (edits.py). */
export function editProblem(parts: { s: number; e: number }[]): string | null {
  const L = EDIT_LIMITS
  if (parts.length < L.minParts) return `An edit needs at least ${L.minParts} moments.`
  if (parts.length > L.maxParts) return `An edit can have at most ${L.maxParts} moments.`
  if (parts.some((p) => p.e - p.s < L.minPart - 1e-6)) return `Each moment must be at least ${L.minPart} s long.`
  if (parts.some((p) => p.e - p.s > L.maxPart + 1e-6)) return `Each moment can be at most ${L.maxPart} s long.`
  const t = editTotal(parts)
  if (t > L.maxTotal + 0.05) return `This edit would be ${Math.round(t)} s, the most is ${L.maxTotal} s.`
  if (t < L.minTotal - 0.05) return `This edit is only ${Math.round(t)} s, it needs at least ${L.minTotal} s.`
  return null
}

/** A moment dragged on the source timeline, kept within the limits. */
/** A moment from a drag on the timeline: at least minPart long (a short drag is stretched), at most maxPart. */
export function newPart(s: number, e: number, duration: number, tr: Transition = 'fade'): EditPart {
  const end = duration || Infinity
  const a = Math.max(0, Math.min(s, end - EDIT_LIMITS.minPart))
  const b = Math.min(end, Math.max(e, a + EDIT_LIMITS.minPart), a + EDIT_LIMITS.maxPart)
  return { s: round(a), e: round(b), tr }
}

export function KindToggle({ kind, onChange }: { kind: EditKind; onChange: (k: EditKind) => void }) {
  return (
    <div className="flex rounded-full bg-panel-2 p-0.5 text-[12px]">
      {(['compilation', 'story'] as EditKind[]).map((k) => (
        <button key={k} onClick={() => onChange(k)}
          className={cn('rounded-full px-3 py-1 cursor-pointer', kind === k ? 'bg-ink font-semibold text-bg' : 'text-muted hover:text-ink')}
          title={k === 'compilation' ? 'Moments on one theme in a row, with number cards (#3, #2, #1)' : 'Moments that tell one story, no number cards'}>
          {k === 'compilation' ? 'Compilation' : 'Story recut'}
        </button>
      ))}
    </div>
  )
}

function LengthMeter({ parts }: { parts: { s: number; e: number }[] }) {
  const t = editTotal(parts)
  const ok = t >= EDIT_LIMITS.minTotal - 0.05 && t <= EDIT_LIMITS.maxTotal + 0.05
  return (
    <span className={cn('text-[12px] tabular-nums', ok ? 'text-muted' : 'text-bad')}>
      {parts.length} moment{parts.length === 1 ? '' : 's'} · {Math.round(t)} s <span className="text-dim">(15-60 s)</span>
    </span>
  )
}

/**
 * An edit's moments, in play order: reorder, nudge each start and end, pick the transition into
 * each, remove, or add one from the original video. Changes are applied together (the edit's
 * video is stitched again, a few seconds).
 */
export function MomentStrip({ draft, saved, duration, busy, adding, onChange, onApply, onReset, onAdd, onSeek, names = {}, ownJob }: {
  draft: ClipEdit; saved: ClipEdit; duration: number; busy: boolean; adding: boolean
  onChange: (d: ClipEdit) => void; onApply: () => void; onReset: () => void; onAdd: () => void
  /** show this second of the moment's video in the original video panel */
  onSeek?: (t: number, job?: number) => void
  /** video titles by project id, for moments from other videos */
  names?: Record<number, string>
  ownJob?: number
}) {
  const parts = draft.parts
  const changed = JSON.stringify({ k: draft.kind, p: parts }) !== JSON.stringify({ k: saved.kind, p: saved.parts })
  const problem = editProblem(parts)
  const set = (i: number, p: Partial<EditPart>) => onChange({ ...draft, parts: parts.map((x, j) => (j === i ? { ...x, ...p } : x)) })
  const move = (i: number, d: number) => {
    const n = [...parts]
    const [x] = n.splice(i, 1)
    n.splice(i + d, 0, x)
    onChange({ ...draft, parts: n })
  }
  const nudge = (i: number, key: 's' | 'e', d: number) => {
    const p = parts[i]
    const v = round(Math.min(p.job != null && p.job !== ownJob ? 1e9 : duration || 1e9, Math.max(0, p[key] + d)))
    if (key === 's' && v < p.e - 0.5) set(i, { s: v })
    if (key === 'e' && v > p.s + 0.5) set(i, { e: v })
  }
  const n = parts.length

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between gap-2">
        <span className="flex items-center gap-1.5 text-xs font-semibold"><Layers size={13} /> Moments</span>
        <KindToggle kind={draft.kind} onChange={(kind) => onChange({ ...draft, kind })} />
      </div>
      <ol className="space-y-1.5">
        {parts.map((p, i) => (
          <li key={i}>
            {i > 0 && (
              <div className="flex items-center gap-2 py-1 pl-3">
                <span className="h-4 w-px bg-line" />
                <select value={p.tr} onChange={(e) => set(i, { tr: e.target.value as Transition })} aria-label={`Transition into moment ${i + 1}`}
                  className="h-7 rounded-full border border-line bg-panel-2 px-2 text-[11px] text-muted cursor-pointer">
                  {TRANSITIONS.map((t) => <option key={t.id} value={t.id}>{t.label}</option>)}
                </select>
              </div>
            )}
            <div className="rounded-2xl border border-line bg-panel-2 p-2.5">
              <div className="flex items-center gap-2">
                <span className="grid h-6 w-6 shrink-0 place-items-center rounded-full bg-ink text-[11px] font-bold text-bg">
                  {draft.kind === 'compilation' ? `#${n - i}` : i + 1}
                </span>
                <button className="min-w-0 flex-1 truncate text-left text-[12px] tabular-nums cursor-pointer hover:text-accent"
                  onClick={() => onSeek?.(p.s, p.job)} title={`Show in the original video${p.job != null && p.job !== ownJob ? ` (${names[p.job] ?? 'another video'})` : ''}`}>
                  {fmtTime(p.s)} – {fmtTime(p.e)} <span className="text-dim">· {(p.e - p.s).toFixed(1)} s</span>
                  {p.job != null && p.job !== ownJob && <span className="block truncate text-[10px] text-accent">{names[p.job] ?? 'another video'}</span>}
                </button>
                <button disabled={i === 0} onClick={() => move(i, -1)} aria-label="Move up" className="rounded p-1 text-muted hover:text-ink disabled:opacity-30 cursor-pointer"><ArrowUp size={13} /></button>
                <button disabled={i === n - 1} onClick={() => move(i, 1)} aria-label="Move down" className="rounded p-1 text-muted hover:text-ink disabled:opacity-30 cursor-pointer"><ArrowDown size={13} /></button>
                <button onClick={() => onChange({ ...draft, parts: parts.filter((_, j) => j !== i) })} aria-label="Remove moment"
                  className="rounded p-1 text-muted hover:text-bad cursor-pointer"><Trash2 size={13} /></button>
              </div>
              <div className="mt-2 grid grid-cols-2 gap-2 text-[11px] text-muted">
                {(['s', 'e'] as const).map((k) => (
                  <div key={k} className="flex items-center justify-between rounded-full bg-panel px-1 py-0.5">
                    <button onClick={() => nudge(i, k, -0.5)} aria-label={`${k === 's' ? 'Start' : 'End'} earlier`} className="rounded-full p-1 hover:text-ink cursor-pointer"><Minus size={11} /></button>
                    <span>{k === 's' ? 'Start' : 'End'} ±0.5 s</span>
                    <button onClick={() => nudge(i, k, 0.5)} aria-label={`${k === 's' ? 'Start' : 'End'} later`} className="rounded-full p-1 hover:text-ink cursor-pointer"><Plus size={11} /></button>
                  </div>
                ))}
              </div>
            </div>
          </li>
        ))}
      </ol>
      <div className="flex items-center justify-between">
        <LengthMeter parts={parts} />
        <Button size="sm" variant={adding ? 'secondary' : 'ghost'} disabled={n >= EDIT_LIMITS.maxParts} onClick={onAdd}
          title="Drag a range on the original video's timeline to add it as a moment (any video of this campaign)"><Plus size={13} /> Add moment</Button>
      </div>
      {adding && <p className="text-[11px] text-accent">Drag a range on the timeline below to add it at the end.</p>}
      {changed && (
        <div className="flex items-center gap-2">
          <Button size="sm" variant="primary" disabled={!!problem || busy} onClick={onApply}>
            {busy ? <Loader2 size={13} className="animate-spin" /> : null} Apply moments
          </Button>
          <Button size="sm" variant="ghost" disabled={busy} onClick={onReset}><RotateCcw size={13} /> Undo changes</Button>
        </div>
      )}
      {changed && problem && <p className="text-[11px] text-bad">{problem}</p>}
      {changed && !problem && <p className="text-[11px] text-dim">Applying stitches the edit again and resets its caption edits and zoom punches.</p>}
    </div>
  )
}
