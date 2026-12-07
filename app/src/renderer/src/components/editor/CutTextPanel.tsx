import { useEffect, useRef } from 'react'
import { Scissors } from 'lucide-react'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'

type Range = [number, number]
type Word = { w: string; s: number; e: number }

/** Where to cut to remove words i..j: into the pauses around them, without touching the
 * neighbouring words (transcripts often end a word a little before its sound does). */
export function wordCut(words: Word[], i: number, j: number): Range {
  const prev = words[i - 1], next = words[j + 1]
  const a = words[i].s, b = words[j].e
  const before = prev ? a - prev.e : 1
  const after = next ? next.s - b : 1
  return [
    Math.round((before < 0.4 ? a - before / 2 : a - 0.1) * 1000) / 1000,
    Math.round((after < 0.4 ? b + after / 2 : b + 0.2) * 1000) / 1000
  ]
}

/**
 * Cut by text: the clip's words; drag over some (or click one, then Shift+click another) and
 * press Delete or "Cut". Cut words are struck through; click one to bring it back.
 */
export function CutTextPanel({ words, cuts, selection, onSelection, onCut, onRestoreWord, onSeek }: {
  words: Word[]
  /** everything the export cuts (automatic and by hand) */
  cuts: Range[]
  selection: [number, number] | null
  onSelection: (sel: [number, number] | null) => void
  onCut: () => void
  onRestoreWord: (w: Word) => void
  onSeek: (t: number) => void
}) {
  const dragFrom = useRef<number | null>(null)
  useEffect(() => {
    const up = () => { dragFrom.current = null }
    window.addEventListener('pointerup', up)
    return () => window.removeEventListener('pointerup', up)
  }, [])
  const isGone = (w: Word) => cuts.some(([a, b]) => a <= (w.s + w.e) / 2 && (w.s + w.e) / 2 <= b)
  const [lo, hi] = selection ? [Math.min(...selection), Math.max(...selection)] : [-1, -2]
  if (!words.length) return <p className="text-xs text-muted">No words in this clip.</p>
  return (
    <div className="space-y-2">
      <div className="max-h-56 overflow-y-auto rounded-xl border border-line bg-panel-2 p-2.5 text-[13px] leading-7 select-none">
        {words.map((w, i) => {
          const gone = isGone(w)
          return (
            <span key={i}
              onPointerDown={(e) => {
                if (gone) { onRestoreWord(w); return }
                if (e.shiftKey && selection) { onSelection([selection[0], i]); return }
                dragFrom.current = i
                onSelection([i, i])
                onSeek(w.s)
              }}
              onPointerEnter={() => { if (dragFrom.current != null && !gone) onSelection([dragFrom.current, i]) }}
              title={gone ? 'Cut. Click to bring it back' : undefined}
              className={cn('cursor-pointer rounded px-0.5',
                gone ? 'text-dim line-through decoration-bad decoration-2 hover:text-muted'
                  : i >= lo && i <= hi ? 'bg-accent text-bg' : 'hover:bg-ink/10')}>
              {w.w}{' '}
            </span>
          )
        })}
      </div>
      <div className="flex items-center gap-2">
        <Button size="sm" variant="primary" disabled={!selection} onClick={onCut} title="Cut the selected words out of the clip (Delete)">
          <Scissors size={13} /> Cut {selection ? `${hi - lo + 1} word${hi === lo ? '' : 's'}` : 'words'}
        </Button>
        {selection && <Button size="sm" variant="ghost" onClick={() => onSelection(null)}>Clear</Button>}
      </div>
      <p className="text-[11px] text-muted">Drag over words (or click one, then Shift+click another) and press Delete. Struck-through words are cut: click one to bring it back.</p>
    </div>
  )
}
