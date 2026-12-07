import { useEffect, useRef, useState } from 'react'
import { Minus, Plus, RotateCcw, Scissors, Trash2, Undo } from 'lucide-react'
import { cn, fmtTime } from '@/lib/utils'
import { followPointer } from '@/lib/drag'
import { Button } from '@/components/ui/button'
import { JOIN_TRANSITIONS, Join } from '@/lib/transitions'

type Range = [number, number]
const ROOM = 15 // seconds of extra room shown on each side of the clip

function fmt(t: number) {
  return `${fmtTime(t)}.${Math.floor((t % 1) * 10)}`
}

/** The pieces of [start, end] between split points. */
export function piecesOf(start: number, end: number, splits: number[] = []): Range[] {
  const pts = [start, ...splits.filter((t) => t > start + 0.05 && t < end - 0.05).sort((a, b) => a - b), end]
  return pts.slice(1).map((b, i) => [pts[i], b])
}

/** `cuts` with [a, b] taken out of them (restoring that stretch). */
export function uncut(cuts: Range[], a: number, b: number): Range[] {
  return cuts.flatMap(([x, y]): Range[] => {
    if (y <= a || x >= b) return [[x, y]]
    const out: Range[] = []
    if (x < a - 0.04) out.push([x, a])
    if (y > b + 0.04) out.push([b, y])
    return out
  })
}

/** Is [a, b] (almost) entirely inside one of `cuts`? */
export const isCut = (cuts: Range[], a: number, b: number) => cuts.some(([x, y]) => x <= a + 0.05 && y >= b - 0.05)

/**
 * The clip's own timeline, always under the preview (like CapCut): drag the ends to trim,
 * split at the playhead (S), click a piece and delete it (Del). Deleted pieces stay on the
 * timeline, hatched, and come back with a click; so do the automatic pause / filler cuts (red).
 */
export function ClipTimeline({ start, end, duration, pad, segments, auto, keep, manual, splits, selected,
  playheadRef, onTrim, onSeek, onSelect, onSplit, onRemoveSplit, onDelete, onRestore, onToggleAuto, onRestoreAll,
  joins = [], selectedJoin = null, onJoin, speeds = [], freezes = [], outLen, broll = [], onBroll }: {
  start: number; end: number; duration: number; pad: number
  segments?: { s: number; e: number }[]
  /** automatic clean-up cuts (all of them, restored ones too) */
  auto: Range[]
  keep: number[]
  /** parts deleted by hand */
  manual: Range[]
  splits: number[]
  selected: Range | null
  playheadRef: React.MutableRefObject<number>
  onTrim: (start: number, end: number) => void
  onSeek: (t: number) => void
  onSelect: (piece: Range | null) => void
  onSplit: () => void
  onRemoveSplit: (t: number) => void
  onDelete: () => void
  onRestore: (piece: Range) => void
  onToggleAuto: (cut: Range) => void
  onRestoreAll: () => void
  /** piece speeds (marked on the piece) and freeze frames (a snowflake mark) */
  speeds?: { t: number; k: number }[]
  freezes?: { t: number; d: number }[]
  /** length of the exported clip, with speed and freezes */
  outLen?: number
  /** b-roll ranges (source seconds): a bar along the top, click to edit */
  broll?: Range[]
  onBroll?: (i: number) => void
  /** where kept pieces meet, with their transitions (lib/transitions.ts) */
  joins?: Join[]
  selectedJoin?: number | null
  onJoin?: (i: number) => void
}) {
  const bar = useRef<HTMLDivElement>(null)
  const head = useRef<HTMLDivElement>(null)
  const [, redraw] = useState(0)
  // the window is fixed while dragging so the bar does not move under the mouse
  const win = useRef<{ w0: number; w1: number } | null>(null)
  const w0 = win.current?.w0 ?? Math.max(0, start - ROOM)
  const w1 = win.current?.w1 ?? Math.min(duration || end + ROOM, end + ROOM)
  const span = Math.max(1, w1 - w0)
  const x = (t: number) => ((t - w0) / span) * 100
  const pct = (t: number) => `${x(t)}%`
  const wide = (a: number, b: number) => `${Math.max(0, x(b) - x(a))}%`
  const restored = (c: Range) => keep.some((t) => c[0] - 0.05 <= t && t <= c[1] + 0.05)
  const pieces = piecesOf(start, end, splits)
  const deleted = (p: Range) => isCut(manual, p[0], p[1])

  // the playhead follows the preview every frame without re-rendering the editor
  useEffect(() => {
    let raf = 0
    const tick = () => {
      if (head.current) {
        const t = playheadRef.current
        head.current.style.left = `${((t - w0) / span) * 100}%`
        head.current.style.display = t >= w0 && t <= w1 ? '' : 'none'
      }
      raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [playheadRef, w0, w1, span])

  const clamp = (s: number, e: number): Range => {
    s = Math.max(0, s)
    e = Math.min(duration || Infinity, e)
    return [Math.round(s * 10) / 10, Math.round(e * 10) / 10]
  }
  const timeAt = (clientX: number) => {
    const r = bar.current!.getBoundingClientRect()
    return w0 + ((clientX - r.left) / r.width) * span
  }

  const dragEdge = (kind: 'start' | 'end') => (ev: React.PointerEvent) => {
    ev.preventDefault()
    ev.stopPropagation()
    const el = bar.current
    if (!el) return
    win.current = { w0, w1 }
    const rect = el.getBoundingClientRect()
    const x0 = ev.clientX
    const s0 = start, e0 = end
    followPointer((m) => {
      const dt = ((m.clientX - x0) / rect.width) * span
      if (kind === 'start') onTrim(...clamp(Math.min(s0 + dt, e0 - 1), e0))
      else onTrim(...clamp(s0, Math.max(e0 + dt, s0 + 1)))
    }, () => { win.current = null; redraw((n) => n + 1) })
  }

  // a click on the clip moves the playhead there and selects that piece; a drag moves the whole clip
  const pressClip = (ev: React.PointerEvent) => {
    if (ev.button !== 0) return
    ev.preventDefault()
    ;(document.activeElement as HTMLElement | null)?.blur?.() // S / Delete go to the editor, not a field
    const el = bar.current
    if (!el) return
    const rect = el.getBoundingClientRect()
    const x0 = ev.clientX
    const s0 = start, e0 = end
    let moved = false
    win.current = { w0, w1 }
    followPointer((m) => {
      if (!moved && Math.abs(m.clientX - x0) < 5) return
      moved = true
      const dt = ((m.clientX - x0) / rect.width) * span
      const d = Math.max(-s0, Math.min(dt, (duration || Infinity) - e0))
      onTrim(...clamp(s0 + d, e0 + d))
    }, (up) => {
      win.current = null
      redraw((n) => n + 1)
      if (moved) return
      const t = timeAt(up.clientX)
      const p = pieces.find(([a, b]) => t >= a && t <= b) ?? null
      onSelect(p)
      onSeek(t)
    })
  }

  const nudge = (k: 'start' | 'end', d: number) => {
    if (k === 'start') onTrim(...clamp(Math.min(start + d, end - 1), end))
    else onTrim(...clamp(start, Math.max(end + d, start + 1)))
  }

  const [s0, s1] = [Math.max(0, start - pad), end + pad]
  const allCuts = [...auto.filter((c) => !restored(c)), ...manual]
    .map(([a, b]): Range => [Math.max(s0, a), Math.min(s1, b)]).filter(([a, b]) => b > a)
  const cutLen = allCuts.sort((p, q) => p[0] - q[0]).reduce((acc, [a, b]) => {
    const last = acc[acc.length - 1]
    if (last && a <= last[1]) { last[1] = Math.max(last[1], b); return acc }
    return [...acc, [a, b] as Range]
  }, [] as Range[]).reduce((n, [a, b]) => n + b - a, 0)
  const length = s1 - s0
  const selDeleted = selected ? deleted(selected) : false
  const hasChanges = manual.length > 0 || keep.length > 0 || splits.length > 0

  return (
    <div className="w-full select-none space-y-2">
      <div ref={bar} className="relative h-16 overflow-hidden rounded-lg border border-line bg-panel-2">
        {/* speech as faint blocks, so you can see where sentences start and stop */}
        {segments?.filter((s) => s.e > w0 && s.s < w1).map((s, i) => (
          <div key={i} className="pointer-events-none absolute bottom-3 top-3 rounded-sm bg-ink/10"
            style={{ left: pct(Math.max(s.s, w0)), width: wide(Math.max(s.s, w0), Math.min(s.e, w1)) }} />
        ))}
        {/* the clip */}
        <div onPointerDown={pressClip} title="Click to move the playhead and pick a piece, drag to move the whole clip"
          className="absolute inset-y-0 cursor-pointer border-y-2 border-accent bg-accent/15"
          style={{ left: pct(start), width: wide(start, end) }}>
          <div onPointerDown={dragEdge('start')} title="Drag to change the start"
            className="absolute inset-y-0 -left-1 z-20 w-3 cursor-ew-resize rounded-l-md bg-accent" />
          <div onPointerDown={dragEdge('end')} title="Drag to change the end"
            className="absolute inset-y-0 -right-1 z-20 w-3 cursor-ew-resize rounded-r-md bg-accent" />
        </div>
        {/* the selected piece */}
        {selected && (
          <div className="pointer-events-none absolute inset-y-1 z-10 rounded-md ring-2 ring-ink"
            style={{ left: pct(selected[0]), width: wide(selected[0], selected[1]) }} />
        )}
        {/* parts you deleted: hatched, click to bring back */}
        {manual.filter(([a, b]) => b > w0 && a < w1).map(([a, b]) => (
          <button key={`m${a}`} onClick={() => onRestore([a, b])} title={`Deleted (${(b - a).toFixed(1)} s). Click to bring it back`}
            className="absolute inset-y-0 z-10 cursor-pointer border-x border-bad/70 bg-[repeating-linear-gradient(135deg,rgba(0,0,0,0.65)_0_6px,rgba(255,80,80,0.35)_6px_12px)] hover:opacity-70"
            style={{ left: pct(Math.max(a, w0)), width: wide(Math.max(a, w0), Math.min(b, w1)) }} />
        ))}
        {/* automatic pause / filler cuts: red in the lower half, click to keep that part */}
        {auto.filter(([a, b]) => b > w0 && a < w1).map((c) => (
          <button key={`a${c[0]}`} onClick={() => onToggleAuto(c)}
            title={restored(c) ? 'Kept. Click to cut this pause again' : `Pause cut (${(c[1] - c[0]).toFixed(1)} s). Click to keep it`}
            className={cn('absolute bottom-0 z-10 h-1/2 cursor-pointer rounded-t-sm hover:opacity-70',
              restored(c) ? 'border border-dashed border-bad/70 bg-transparent' : 'bg-bad/60')}
            style={{ left: pct(c[0]), width: wide(c[0], c[1]), minWidth: 3 }} />
        ))}
        {/* split points: click the handle to join the pieces again */}
        {splits.filter((t) => t > start && t < end).map((t) => (
          <button key={`s${t}`} onClick={() => onRemoveSplit(t)} title="Split. Click to join the pieces again"
            className="group absolute inset-y-0 z-20 w-3 -translate-x-1/2 cursor-pointer" style={{ left: pct(t) }}>
            <span className="absolute inset-y-0 left-1/2 w-0.5 -translate-x-1/2 bg-ink group-hover:bg-bad" />
            <span className="absolute left-1/2 top-0 h-2 w-3 -translate-x-1/2 rounded-b-sm bg-ink group-hover:bg-bad" />
          </button>
        ))}
        {/* joins: a dot on each place two pieces meet; filled when it has a transition, click to choose one */}
        {joins.filter((j) => j.a > w0 && j.a < w1).map((j, i) => (
          <button key={`j${j.a}`} onClick={() => onJoin?.(i)}
            title={`Join ${i + 1}: ${JOIN_TRANSITIONS.find((o) => o.id === j.tr)?.label ?? 'Cut'}${j.zoom ? ' (zoomed in after)' : ''}. Click to change the transition`}
            className={cn('absolute bottom-0.5 z-20 h-3.5 w-3.5 -translate-x-1/2 rotate-45 rounded-[3px] border-2 cursor-pointer hover:scale-125',
              selectedJoin === i ? 'border-ink bg-ink' : j.tr !== 'cut' ? 'border-accent bg-accent' : 'border-ink/70 bg-panel-2')}
            style={{ left: pct((j.a + j.b) / 2) }} />
        ))}
        {/* speed of a piece (shown at its start) and freeze frames */}
        {pieces.map(([a, b]) => {
          const sp = speeds.find((x) => x.t >= a - 1e-6 && x.t < b - 1e-6)
          return sp && sp.k !== 1 && b > w0 && a < w1 ? (
            <span key={`k${a}`} className="pointer-events-none absolute top-0.5 z-20 rounded bg-ink/80 px-1 text-[10px] font-semibold leading-4 text-bg"
              style={{ left: `calc(${pct(Math.max(a, w0))} + 4px)` }}>{sp.k}x</span>
          ) : null
        })}
        {freezes.filter((f) => f.t > w0 && f.t < w1).map((f) => (
          <span key={`f${f.t}`} title={`Freeze frame, ${f.d.toFixed(1)} s`}
            className="pointer-events-none absolute top-0 z-20 h-full w-0.5 -translate-x-1/2 bg-sky-400" style={{ left: pct(f.t) }}>
            <span className="absolute left-1/2 top-0.5 -translate-x-1/2 text-[10px] leading-none">❄</span>
          </span>
        ))}
        {/* b-roll: a purple bar along the top for each */}
        {broll.map(([a, b], i) => (b > w0 && a < w1 ? (
          <button key={`b${i}`} onClick={() => onBroll?.(i)} title={`B-roll ${i + 1}: ${(b - a).toFixed(1)} s. Click to edit`}
            className="absolute top-0 z-20 h-2 cursor-pointer rounded-b-sm bg-violet-400/90 hover:bg-violet-300"
            style={{ left: pct(Math.max(a, w0)), width: wide(Math.max(a, w0), Math.min(b, w1)) }} />
        ) : null))}
        {/* playhead */}
        <div ref={head} className="pointer-events-none absolute inset-y-0 z-30 w-0.5 -translate-x-1/2 bg-white shadow-[0_0_4px_rgba(0,0,0,0.8)]" />
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex items-center gap-1">
          <button className="rounded p-1 text-muted hover:bg-panel-2 hover:text-ink cursor-pointer" onClick={() => nudge('start', -0.5)} title="Start 0.5 s earlier"><Minus size={12} /></button>
          <span className="w-12 text-center tabular-nums">{fmt(start)}</span>
          <button className="rounded p-1 text-muted hover:bg-panel-2 hover:text-ink cursor-pointer" onClick={() => nudge('start', 0.5)} title="Start 0.5 s later"><Plus size={12} /></button>
        </div>
        <div className="flex items-center gap-1.5">
          <Button size="sm" variant="ghost" onClick={onSplit} title="Split the clip at the playhead (S)"><Scissors size={13} /> Split</Button>
          {selDeleted ? (
            <Button size="sm" variant="ghost" onClick={() => selected && onRestore(selected)} title="Bring the selected piece back (Del)"><Undo size={13} /> Bring back</Button>
          ) : (
            <Button size="sm" variant="ghost" disabled={!selected} onClick={onDelete}
              title={selected ? 'Delete the selected piece (Del)' : 'Split the clip, click a piece, then delete it'}><Trash2 size={13} /> Delete piece</Button>
          )}
          {hasChanges && <Button size="sm" variant="ghost" onClick={onRestoreAll} title="Remove every split and bring back everything you deleted or kept"><RotateCcw size={13} /> Reset cuts</Button>}
          <span className="font-medium tabular-nums" title="Length of the exported clip">
            {outLen != null && Math.abs(outLen - (length - cutLen)) > 0.05
              ? <>{(Math.round(length * 10) / 10)}s → {Math.round(outLen * 10) / 10}s</>
              : cutLen > 0.05 ? <>{(Math.round(length * 10) / 10)}s → {Math.round((length - cutLen) * 10) / 10}s</> : <>{Math.round((end - start) * 10) / 10}s</>}
          </span>
        </div>
        <div className="flex items-center gap-1">
          <button className="rounded p-1 text-muted hover:bg-panel-2 hover:text-ink cursor-pointer" onClick={() => nudge('end', -0.5)} title="End 0.5 s earlier"><Minus size={12} /></button>
          <span className="w-12 text-center tabular-nums">{fmt(end)}</span>
          <button className="rounded p-1 text-muted hover:bg-panel-2 hover:text-ink cursor-pointer" onClick={() => nudge('end', 0.5)} title="End 0.5 s later"><Plus size={12} /></button>
        </div>
      </div>
    </div>
  )
}
