import { Copy, Loader2, Play, RotateCcw } from 'lucide-react'
import type { CaptionStyle, EditPart, JoinTransition, Transition } from '@/lib/api'
import { TRANSITIONS, EDIT_LIMITS } from '@/lib/api'
import { cn, fmtTime } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Choice } from '@/components/editor/controls'
import { JOIN_TRANSITIONS, Join, JumpStyle, TR } from '@/lib/transitions'

const JUMP_LABEL: Record<JumpStyle, string> = { zoom: 'Zoom in / out', cut: 'Plain cut', fade: 'Quick fade' }

function Row({ n, at, kind, tr, d, max, selected, options, onTr, onD, onSeek, onSelect }: {
  n: number; at: number; kind: string; tr: string; d: number; max: number; selected: boolean
  options: { id: string; label: string }[]
  onTr: (tr: string) => void; onD: (d: number) => void; onSeek: () => void; onSelect: () => void
}) {
  return (
    <div onClick={onSelect} className={cn('space-y-2 rounded-xl border p-2.5 cursor-pointer',
      selected ? 'border-accent bg-accent/[0.06]' : 'border-line hover:bg-panel-2')}>
      <div className="flex items-center gap-2 text-xs">
        <span className="font-semibold">Join {n}</span>
        <span className="tabular-nums text-muted">{fmtTime(at)}.{Math.floor((at % 1) * 10)}</span>
        <span className="text-muted">· {kind}</span>
        <button onClick={(e) => { e.stopPropagation(); onSeek() }} title="Play from just before this join"
          className="ml-auto rounded-full p-1 text-muted hover:bg-panel-2 hover:text-ink cursor-pointer"><Play size={12} /></button>
      </div>
      <div className="flex items-center gap-2">
        <select value={tr} onChange={(e) => onTr(e.target.value)} onClick={(e) => e.stopPropagation()} aria-label={`Transition of join ${n}`}
          className="h-8 flex-1 rounded-lg border border-line bg-panel-2 px-2 text-xs cursor-pointer">
          {options.map((o) => <option key={o.id} value={o.id}>{o.label}</option>)}
        </select>
        {tr !== 'cut' && (
          <label className="flex items-center gap-1.5 text-[11px] text-muted" onClick={(e) => e.stopPropagation()}>
            <input type="range" min={TR.min} max={Math.max(TR.min, Math.min(TR.max, max))} step={0.05} value={Math.min(d, max)}
              onChange={(e) => onD(Number(e.target.value))} className="w-20 accent-[var(--color-accent)]" />
            <span className="w-9 tabular-nums">{d.toFixed(2)} s</span>
          </label>
        )}
      </div>
    </div>
  )
}

/**
 * Transitions tab: every join of the clip (where a cut part was), each with its own transition
 * and length; how pause cuts look; the default for the parts you delete. For an edit, the joins
 * between its moments.
 */
export function TransitionsPanel({ joins, style, onStyle, onJoin, selected, onSelect, onSeek, onAllJoins, onResetJoins,
  editParts, onEditPart, onApplyAll, applying, campaign }: {
  joins: Join[]
  style: CaptionStyle
  onStyle: (s: CaptionStyle) => void
  onJoin: (j: Join, tr: JoinTransition, d: number) => void
  selected: number | null
  onSelect: (i: number | null) => void
  onSeek: (t: number) => void
  onAllJoins: (tr: JoinTransition, d: number) => void
  onResetJoins: (() => void) | null
  /** an edit's moments (transitions between them), else null */
  editParts: EditPart[] | null
  onEditPart: (i: number, tr: Transition, d: number) => void
  onApplyAll: () => void
  applying: boolean
  campaign: boolean
}) {
  const jump = style.jump_style ?? 'zoom'
  const mine = style.join_transition ?? 'cut'
  const sel = selected != null ? joins[selected] : null
  return (
    <div className="space-y-4">
      {editParts && editParts.length > 1 && (
        <div className="space-y-2">
          <span className="text-xs font-semibold">Between the moments of this edit</span>
          {editParts.slice(1).map((p, k) => (
            <Row key={k} n={k + 1} at={p.s} kind={`into moment ${k + 2}`} tr={p.tr} d={p.d ?? EDIT_LIMITS.tr} max={TR.max} selected={false}
              options={TRANSITIONS} onTr={(tr) => onEditPart(k + 1, tr as Transition, p.d ?? EDIT_LIMITS.tr)}
              onD={(d) => onEditPart(k + 1, p.tr, d)} onSeek={() => {}} onSelect={() => {}} />
          ))}
          <p className="text-[11px] text-muted">The preview shows these for real. A change rebuilds the edit's video, which takes a few seconds.</p>
        </div>
      )}

      <div className="space-y-2">
        <span className="text-xs font-semibold">Pause cuts</span>
        <Choice value={jump} options={['zoom', 'cut', 'fade'] as const} labels={JUMP_LABEL}
          onChange={(v) => onStyle({ ...style, jump_style: v })} />
        <p className="text-[11px] text-muted">
          {jump === 'zoom' ? 'The picture switches between normal and slightly zoomed in at each pause cut, so the jump looks intended.'
            : jump === 'fade' ? 'Each pause cut gets a quick fade.' : 'Pause cuts are plain cuts (the sound still blends, so nothing clicks).'}
        </p>
      </div>

      <div className="space-y-2 border-t border-line pt-4">
        <span className="text-xs font-semibold">Parts you delete</span>
        <select value={mine} onChange={(e) => onStyle({ ...style, join_transition: e.target.value as JoinTransition })} aria-label="Transition for parts you delete"
          className="h-8 w-full rounded-lg border border-line bg-panel-2 px-2 text-xs cursor-pointer">
          {JOIN_TRANSITIONS.map((o) => <option key={o.id} value={o.id}>{o.label}</option>)}
        </select>
      </div>

      <div className="space-y-2 border-t border-line pt-4">
        <div className="flex items-center justify-between">
          <span className="text-xs font-semibold">Joins in this clip {joins.length > 0 && <span className="font-normal text-muted">· {joins.length}</span>}</span>
          {onResetJoins && <Button size="sm" variant="ghost" onClick={onResetJoins} title="Every join back to the defaults above"><RotateCcw size={12} /> Defaults</Button>}
        </div>
        {joins.length === 0 ? (
          <p className="text-xs text-muted">No joins yet. Turn on "Cut pauses" in the Clip tab, or split the clip on the timeline and delete a piece: each place where two pieces meet shows up here.</p>
        ) : (
          <>
            <div className="space-y-1.5">
              {joins.map((j, i) => (
                <Row key={`${j.a}`} n={i + 1} at={j.a} kind={j.auto ? 'pause cut' : 'your cut'} tr={j.tr} d={j.d}
                  max={Math.max(TR.min, j.b - j.a)} selected={selected === i} options={JOIN_TRANSITIONS}
                  onTr={(tr) => onJoin(j, tr as JoinTransition, j.tr === 'cut' ? TR.d : j.d)} onD={(d) => onJoin(j, j.tr, d)}
                  onSeek={() => onSeek(Math.max(0, j.a - 1.5))} onSelect={() => onSelect(selected === i ? null : i)} />
              ))}
            </div>
            {sel && sel.tr !== 'cut' && (
              <Button size="sm" variant="ghost" onClick={() => onAllJoins(sel.tr, sel.d)} title="Use this transition on every join of this clip">
                <Copy size={12} /> Use {JOIN_TRANSITIONS.find((o) => o.id === sel.tr)?.label} on every join
              </Button>
            )}
            <p className="text-[11px] text-muted">A transition borrows a little of the part that was cut, so it never makes the clip shorter. Very short cuts can only take a plain cut. The preview shows a quick hint, the export the real thing.</p>
          </>
        )}
      </div>

      <div className="border-t border-line pt-4">
        <Button size="sm" disabled={applying} onClick={onApplyAll} title="Use the pause-cut look and the default transition for every clip, including future ones">
          {applying ? <Loader2 size={13} className="animate-spin" /> : <Copy size={13} />} Apply to all clips in this {campaign ? 'campaign' : 'project'}
        </Button>
      </div>
    </div>
  )
}
