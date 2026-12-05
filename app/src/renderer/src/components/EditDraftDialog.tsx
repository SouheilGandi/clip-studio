import { useState } from 'react'
import { Layers, Loader2, Sparkles } from 'lucide-react'
import { Api } from '@/lib/api'
import { cn } from '@/lib/utils'
import { toast } from '@/lib/toast'
import { Button } from '@/components/ui/button'
import { Input, Label, Textarea } from '@/components/ui/field'

type Kind = 'auto' | 'compilation' | 'story'
const KINDS: { id: Kind; label: string; hint: string }[] = [
  { id: 'auto', label: 'AI decides', hint: 'The AI picks what fits the moments' },
  { id: 'compilation', label: 'Compilation', hint: 'Moments on one theme in a row, with #3, #2, #1 cards' },
  { id: 'story', label: 'Story recut', hint: 'Moments that tell one story together' }
]

/**
 * Ask the AI for one edit made of moments from several videos: every video of the campaign, or
 * only the clips you ticked. New links are processed first and joined in. Runs in the background;
 * a message says when the edit is ready (it appears in the grid).
 */
export function EditDraftDialog({ api, campaignId, clipIds, onClose }: {
  api: Api; campaignId: number | null; clipIds?: number[]; onClose: () => void
}) {
  const [theme, setTheme] = useState('')
  const [kind, setKind] = useState<Kind>('auto')
  const [links, setLinks] = useState('')
  const [busy, setBusy] = useState(false)
  const sources = links.split(/\s+/).map((s) => s.trim()).filter(Boolean)

  async function go() {
    setBusy(true)
    try {
      await api.draftEdit({ campaign_id: campaignId, theme, kind, clip_ids: clipIds?.length ? clipIds : null, sources })
      toast(sources.length
        ? `Processing ${sources.length} new video${sources.length === 1 ? '' : 's'} first, then the AI builds the edit. It appears in the grid when ready.`
        : 'The AI is building the edit. It appears in the grid when ready.', { tone: 'info' })
      onClose()
    } catch (e) {
      toast.error(e)
      setBusy(false)
    }
  }

  return (
    <div className="fixed inset-0 z-50 grid place-items-center bg-black/70 p-4 backdrop-blur-sm" onClick={() => !busy && onClose()}>
      <div className="w-full max-w-lg space-y-4 rounded-3xl border border-line bg-panel p-6 shadow-2xl" onClick={(e) => e.stopPropagation()}>
        <div>
          <div className="flex items-center gap-2 font-display text-lg font-bold"><Layers size={18} className="text-accent" /> New edit</div>
          <p className="mt-1 text-sm text-muted">
            {clipIds?.length
              ? `The AI stitches the best 3-15 s of the ${clipIds.length} clip${clipIds.length === 1 ? '' : 's'} you ticked into one 20-40 s video, with transitions.`
              : 'The AI looks through every video in this campaign and stitches 2-6 moments into one 20-40 s video, with transitions.'}
          </p>
        </div>
        <div>
          <Label hint="optional">Theme</Label>
          <Input autoFocus value={theme} onChange={(e) => setTheme(e.target.value)} maxLength={300}
            placeholder='e.g. "every time he loses it", "best money advice", "the setup and the payoff"'
            onKeyDown={(e) => e.key === 'Enter' && !busy && go()} />
        </div>
        <div>
          <Label>Kind</Label>
          <div className="flex gap-1.5">
            {KINDS.map((k) => (
              <button key={k.id} onClick={() => setKind(k.id)} title={k.hint}
                className={cn('h-8 rounded-full px-3.5 text-[13px] cursor-pointer transition-colors',
                  kind === k.id ? 'bg-ink font-semibold text-bg' : 'border border-line text-muted hover:text-ink')}>{k.label}</button>
            ))}
          </div>
        </div>
        <div>
          <Label hint="optional">Add new videos</Label>
          <Textarea rows={2} value={links} onChange={(e) => setLinks(e.target.value)}
            placeholder="Paste links (one per line). They're added to this campaign and processed first." />
        </div>
        <div className="flex justify-end gap-2">
          <Button variant="ghost" disabled={busy} onClick={onClose}>Cancel</Button>
          <Button variant="primary" disabled={busy} onClick={go}>
            {busy ? <Loader2 size={15} className="animate-spin" /> : <Sparkles size={15} />} Make edit
          </Button>
        </div>
      </div>
    </div>
  )
}
