import { useRef, useState } from 'react'
import { Minus, Plus } from 'lucide-react'
import { fmtTime } from '@/lib/utils'

const ROOM = 15 // seconds of extra room shown on each side of the clip

function fmt(t: number) {
  return `${fmtTime(t)}.${Math.floor((t % 1) * 10)}`
}

/**
 * Trim the clip without the source video: a bar showing the clip with some room on each side.
 * Drag the edges (or the whole clip), or use the ± buttons for half-second steps.
 */
export function TrimBar({ start, end, duration, segments, onChange }: {
  start: number; end: number; duration: number
  segments?: { s: number; e: number }[]
  onChange: (start: number, end: number) => void
}) {
  const bar = useRef<HTMLDivElement>(null)
  const [, redraw] = useState(0)
  // the window is fixed while dragging so the bar does not move under the mouse
  const win = useRef<{ w0: number; w1: number } | null>(null)
  const w0 = win.current?.w0 ?? Math.max(0, start - ROOM)
  const w1 = win.current?.w1 ?? Math.min(duration || end + ROOM, end + ROOM)
  const span = Math.max(1, w1 - w0)
  const pct = (t: number) => `${((t - w0) / span) * 100}%`

  const clamp = (s: number, e: number): [number, number] => {
    s = Math.max(0, s)
    e = Math.min(duration || Infinity, e)
    return [Math.round(s * 10) / 10, Math.round(e * 10) / 10]
  }

  const drag = (kind: 'start' | 'end' | 'move') => (ev: React.PointerEvent) => {
    ev.preventDefault()
    ev.stopPropagation()
    const el = bar.current
    if (!el) return
    win.current = { w0, w1 }
    const rect = el.getBoundingClientRect()
    const x0 = ev.clientX
    const s0 = start
    const e0 = end
    const move = (m: PointerEvent) => {
      const dt = ((m.clientX - x0) / rect.width) * span
      if (kind === 'start') onChange(...clamp(Math.min(s0 + dt, e0 - 1), e0))
      else if (kind === 'end') onChange(...clamp(s0, Math.max(e0 + dt, s0 + 1)))
      else {
        const d = Math.max(-s0, Math.min(dt, (duration || Infinity) - e0))
        onChange(...clamp(s0 + d, e0 + d))
      }
    }
    const up = () => {
      win.current = null
      window.removeEventListener('pointermove', move)
      window.removeEventListener('pointerup', up)
      redraw((n) => n + 1) // re-centre the window on the new range
    }
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', up)
  }

  const nudge = (k: 'start' | 'end', d: number) => {
    if (k === 'start') onChange(...clamp(Math.min(start + d, end - 1), end))
    else onChange(...clamp(start, Math.max(end + d, start + 1)))
  }

  return (
    <div className="w-full select-none space-y-2">
      <div ref={bar} className="relative h-12 overflow-hidden rounded-lg border border-line bg-panel-2">
        {/* speech as faint blocks, so you can see where sentences start and stop */}
        {segments?.filter((s) => s.e > w0 && s.s < w1).map((s, i) => (
          <div key={i} className="absolute bottom-2 top-2 rounded-sm bg-ink/10"
            style={{ left: pct(Math.max(s.s, w0)), width: `${((Math.min(s.e, w1) - Math.max(s.s, w0)) / span) * 100}%` }} />
        ))}
        <div onPointerDown={drag('move')} title="Drag to move the clip"
          className="absolute inset-y-0 cursor-grab border-y-2 border-accent bg-accent/20 active:cursor-grabbing"
          style={{ left: pct(start), width: `${((end - start) / span) * 100}%` }}>
          <div onPointerDown={drag('start')} title="Drag to change the start"
            className="absolute inset-y-0 -left-1 w-3 cursor-ew-resize rounded-l-md bg-accent" />
          <div onPointerDown={drag('end')} title="Drag to change the end"
            className="absolute inset-y-0 -right-1 w-3 cursor-ew-resize rounded-r-md bg-accent" />
        </div>
      </div>
      <div className="flex items-center justify-between text-xs">
        <div className="flex items-center gap-1">
          <button className="rounded p-1 text-muted hover:bg-panel-2 hover:text-ink cursor-pointer" onClick={() => nudge('start', -0.5)} title="Start 0.5 s earlier"><Minus size={12} /></button>
          <span className="w-12 text-center tabular-nums">{fmt(start)}</span>
          <button className="rounded p-1 text-muted hover:bg-panel-2 hover:text-ink cursor-pointer" onClick={() => nudge('start', 0.5)} title="Start 0.5 s later"><Plus size={12} /></button>
        </div>
        <span className="font-medium tabular-nums">{Math.round((end - start) * 10) / 10}s</span>
        <div className="flex items-center gap-1">
          <button className="rounded p-1 text-muted hover:bg-panel-2 hover:text-ink cursor-pointer" onClick={() => nudge('end', -0.5)} title="End 0.5 s earlier"><Minus size={12} /></button>
          <span className="w-12 text-center tabular-nums">{fmt(end)}</span>
          <button className="rounded p-1 text-muted hover:bg-panel-2 hover:text-ink cursor-pointer" onClick={() => nudge('end', 0.5)} title="End 0.5 s later"><Plus size={12} /></button>
        </div>
      </div>
    </div>
  )
}
