/** Caption lines panel: edit the words of each line. */
import { RotateCcw } from 'lucide-react'
import { CaptionLine } from '@/lib/api'
import { fmtTime } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/field'

export function CaptionsPanel({ lines, onChange, onReset, edited, onSeek }: {
  lines: CaptionLine[]; onChange: (lines: CaptionLine[]) => void; onReset: () => void; edited: boolean; onSeek?: (t: number) => void
}) {
  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between">
        <span className="text-xs text-muted">Fix any word the transcription got wrong. Each line shows on screen at its time.</span>
        {edited && <Button size="sm" variant="ghost" onClick={onReset}><RotateCcw size={13} /> Automatic captions</Button>}
      </div>
      <div className="max-h-[420px] space-y-1.5 overflow-y-auto pr-1">
        {lines.map((l, i) => (
          <div key={`${l.s}-${i}`} className="flex items-center gap-2">
            <button onClick={() => onSeek?.(l.s)} className="w-12 shrink-0 text-left text-[11px] tabular-nums text-muted hover:text-ink cursor-pointer">{fmtTime(l.s)}</button>
            <Input className="h-8 text-sm" value={l.text}
              onChange={(e) => onChange(lines.map((x, j) => (j === i ? { ...x, text: e.target.value, words: undefined } : x)))} />
          </div>
        ))}
        {!lines.length && <p className="text-xs text-muted">No speech in this clip.</p>}
      </div>
    </div>
  )
}
