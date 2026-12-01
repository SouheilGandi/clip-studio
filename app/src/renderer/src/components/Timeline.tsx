import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ZoomIn, ZoomOut, Maximize2 } from 'lucide-react'
import type { Clip, Segment } from '@/lib/api'
import { cn, fmtTime } from '@/lib/utils'
import { Button } from '@/components/ui/button'

type Drag =
  | { kind: 'start' | 'end'; clipId: number }
  | { kind: 'create'; from: number }
  | { kind: 'pan'; from: number; view: [number, number] }

interface Props {
  duration: number
  segments: Segment[]
  clips: Clip[]
  selectedId: number | null
  draft: { start: number; end: number } | null // edited range of the selected clip
  playhead: number
  onSelect: (id: number) => void
  onDraft: (start: number, end: number) => void
  onSeek: (t: number) => void
  onCreate: (start: number, end: number) => void
}

const MIN_LEN = 1
const TONE: Record<Clip['status'], string> = {
  pending: 'bg-muted/30 border-muted/50',
  rendering: 'bg-accent/30 border-accent/60 animate-pulse',
  ready: 'bg-accent/35 border-accent',
  approved: 'bg-good/35 border-good',
  rejected: 'bg-bad/20 border-bad/60 opacity-60',
  failed: 'bg-bad/40 border-bad'
}

function niceStep(span: number): number {
  const target = span / 8
  const steps = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600]
  return steps.find((s) => s >= target) ?? 3600
}

/** Whole-video timeline: AI picks as segments, drag edges to trim, drag empty space to add a clip. */
export function Timeline(p: Props) {
  const ref = useRef<HTMLDivElement>(null)
  const [view, setView] = useState<[number, number]>([0, Math.max(p.duration, 1)])
  const [drag, setDrag] = useState<Drag | null>(null)
  const [ghost, setGhost] = useState<[number, number] | null>(null)
  const [hover, setHover] = useState<number | null>(null)

  useEffect(() => setView([0, Math.max(p.duration, 1)]), [p.duration])

  // zoom onto the selected clip so short clips in long videos are workable
  useEffect(() => {
    const c = p.clips.find((x) => x.id === p.selectedId)
    if (!c || !p.duration) return
    const len = c.end - c.start
    const pad = Math.max(20, len)
    setView([Math.max(0, c.start - pad), Math.min(p.duration, c.end + pad)])
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [p.selectedId])

  const [v0, v1] = view
  const span = v1 - v0
  const pct = (t: number) => ((t - v0) / span) * 100
  const timeAt = useCallback(
    (clientX: number) => {
      const r = ref.current!.getBoundingClientRect()
      const x = Math.min(Math.max(clientX - r.left, 0), r.width)
      return v0 + (x / r.width) * span
    },
    [v0, span]
  )

  const zoom = (factor: number, center = (v0 + v1) / 2) => {
    const ns = Math.min(p.duration, Math.max(5, span * factor))
    let a = center - (center - v0) * (ns / span)
    a = Math.max(0, Math.min(a, p.duration - ns))
    setView([a, a + ns])
  }

  const onWheel = (e: React.WheelEvent) => {
    if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) {
      const d = ((e.deltaX || e.deltaY) / 600) * span
      const a = Math.max(0, Math.min(v0 + d, p.duration - span))
      setView([a, a + span])
    } else {
      zoom(e.deltaY > 0 ? 1.25 : 0.8, timeAt(e.clientX))
    }
  }

  useEffect(() => {
    if (!drag) return
    const move = (e: PointerEvent) => {
      const t = timeAt(e.clientX)
      if (drag.kind === 'pan') {
        const r = ref.current!.getBoundingClientRect()
        const d = ((drag.from - e.clientX) / r.width) * (drag.view[1] - drag.view[0])
        const a = Math.max(0, Math.min(drag.view[0] + d, p.duration - (drag.view[1] - drag.view[0])))
        setView([a, a + (drag.view[1] - drag.view[0])])
      } else if (drag.kind === 'create') {
        setGhost([Math.min(drag.from, t), Math.max(drag.from, t)])
      } else if (p.draft) {
        if (drag.kind === 'start') p.onDraft(Math.min(t, p.draft.end - MIN_LEN), p.draft.end)
        else p.onDraft(p.draft.start, Math.max(t, p.draft.start + MIN_LEN))
      }
    }
    const up = (e: PointerEvent) => {
      if (drag.kind === 'create') {
        const t = timeAt(e.clientX)
        const a = Math.min(drag.from, t)
        const b = Math.max(drag.from, t)
        if (b - a >= MIN_LEN) p.onCreate(a, b)
        else p.onSeek(drag.from)
        setGhost(null)
      }
      setDrag(null)
    }
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', up)
    return () => {
      window.removeEventListener('pointermove', move)
      window.removeEventListener('pointerup', up)
    }
  }, [drag, timeAt, p])

  const ticks = useMemo(() => {
    const step = niceStep(span)
    const out: number[] = []
    for (let t = Math.ceil(v0 / step) * step; t <= v1; t += step) out.push(t)
    return out
  }, [v0, v1, span])

  const hoverText = hover != null ? p.segments.find((s) => hover >= s.s && hover <= s.e)?.text : undefined

  return (
    <div className="select-none">
      <div className="mb-2 flex items-center gap-2 text-xs text-muted">
        <span>Drag a clip's edges to trim it · drag on empty space to add your own clip · scroll to zoom, shift+scroll to pan</span>
        <div className="ml-auto flex gap-1">
          <Button size="sm" variant="ghost" title="Zoom in" onClick={() => zoom(0.5)}><ZoomIn size={14} /></Button>
          <Button size="sm" variant="ghost" title="Zoom out" onClick={() => zoom(2)}><ZoomOut size={14} /></Button>
          <Button size="sm" variant="ghost" title="Whole video" onClick={() => setView([0, p.duration])}><Maximize2 size={14} /></Button>
        </div>
      </div>

      {/* overview: whole video with the visible window */}
      <div
        className="relative mb-2 h-3 cursor-grab rounded bg-panel-2"
        onPointerDown={(e) => {
          const r = e.currentTarget.getBoundingClientRect()
          const c = ((e.clientX - r.left) / r.width) * p.duration
          const a = Math.max(0, Math.min(c - span / 2, p.duration - span))
          setView([a, a + span])
        }}
      >
        {p.clips.map((c) => (
          <div key={c.id} className={cn('absolute top-0.5 bottom-0.5 rounded-sm', c.status === 'approved' ? 'bg-good/70' : c.status === 'rejected' ? 'bg-bad/40' : 'bg-accent/70')}
            style={{ left: `${(c.start / p.duration) * 100}%`, width: `${Math.max(0.3, ((c.end - c.start) / p.duration) * 100)}%` }} />
        ))}
        <div className="absolute inset-y-0 rounded border border-ink/40 bg-ink/5"
          style={{ left: `${(v0 / p.duration) * 100}%`, width: `${(span / p.duration) * 100}%` }} />
      </div>

      <div
        ref={ref}
        className="relative h-28 overflow-hidden rounded-lg border border-line bg-panel-2"
        onWheel={onWheel}
        onPointerMove={(e) => setHover(timeAt(e.clientX))}
        onPointerLeave={() => setHover(null)}
        onPointerDown={(e) => {
          if (e.button === 1 || e.altKey) setDrag({ kind: 'pan', from: e.clientX, view })
          else setDrag({ kind: 'create', from: timeAt(e.clientX) })
        }}
      >
        {/* time ruler */}
        {ticks.map((t) => (
          <div key={t} className="absolute top-0 bottom-0 border-l border-line/70" style={{ left: `${pct(t)}%` }}>
            <span className="absolute top-1 left-1 text-[10px] text-muted tabular-nums">{fmtTime(t)}</span>
          </div>
        ))}
        {/* speech: transcript segments as a strip */}
        {p.segments.filter((s) => s.e >= v0 && s.s <= v1).map((s, i) => (
          <div key={i} className="absolute bottom-2 h-2 rounded-sm bg-ink/15"
            style={{ left: `${pct(s.s)}%`, width: `${Math.max(0.2, ((s.e - s.s) / span) * 100)}%` }} />
        ))}
        {/* clips */}
        {p.clips.map((c) => {
          const sel = c.id === p.selectedId
          const start = sel && p.draft ? p.draft.start : c.start
          const end = sel && p.draft ? p.draft.end : c.end
          if (end < v0 || start > v1) return null
          return (
            <div
              key={c.id}
              className={cn('absolute top-6 h-12 rounded-md border text-[11px] text-ink', TONE[c.status], sel && 'ring-2 ring-ink/80 z-10')}
              style={{ left: `${pct(start)}%`, width: `${((end - start) / span) * 100}%` }}
              onPointerDown={(e) => {
                e.stopPropagation()
                p.onSelect(c.id)
              }}
            >
              <div className="truncate px-2 pt-1 font-medium">{c.idx.toString().padStart(2, '0')} {c.title}</div>
              <div className="truncate px-2 text-muted tabular-nums">{Math.round(end - start)}s</div>
              {sel && (
                <>
                  <div className="absolute inset-y-0 -left-1.5 w-3 cursor-ew-resize rounded bg-ink/80"
                    onPointerDown={(e) => { e.stopPropagation(); setDrag({ kind: 'start', clipId: c.id }) }} />
                  <div className="absolute inset-y-0 -right-1.5 w-3 cursor-ew-resize rounded bg-ink/80"
                    onPointerDown={(e) => { e.stopPropagation(); setDrag({ kind: 'end', clipId: c.id }) }} />
                </>
              )}
            </div>
          )
        })}
        {ghost && (
          <div className="absolute top-6 h-12 rounded-md border border-dashed border-ink/70 bg-ink/10"
            style={{ left: `${pct(ghost[0])}%`, width: `${((ghost[1] - ghost[0]) / span) * 100}%` }}>
            <span className="px-2 text-[11px] tabular-nums">{Math.round(ghost[1] - ghost[0])}s</span>
          </div>
        )}
        {/* playhead + hover */}
        {p.playhead >= v0 && p.playhead <= v1 && (
          <div className="pointer-events-none absolute top-0 bottom-0 w-px bg-warn z-20" style={{ left: `${pct(p.playhead)}%` }} />
        )}
        {hover != null && !drag && (
          <div className="pointer-events-none absolute top-0 bottom-0 w-px bg-ink/30" style={{ left: `${pct(hover)}%` }} />
        )}
      </div>
      <div className="mt-1.5 h-5 truncate text-xs text-muted">
        {hover != null ? <><span className="tabular-nums text-ink">{fmtTime(hover)}</span> {hoverText ?? ''}</> : null}
      </div>
    </div>
  )
}
