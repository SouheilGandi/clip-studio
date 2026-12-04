import { useCallback, useEffect, useState } from 'react'
import { AlertTriangle, CheckCircle2, ChevronDown, ChevronRight, Copy, FileText, Film, Loader2, RefreshCw, Scissors, Send, Trash2 } from 'lucide-react'
import { Api, Problem } from '@/lib/api'
import { cn } from '@/lib/utils'
import { toast } from '@/lib/toast'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'

const ICON = { error: AlertTriangle, video: Film, clip: Scissors, post: Send }

function ago(t: number) {
  const s = Math.max(0, Date.now() / 1000 - t)
  if (s < 60) return 'just now'
  if (s < 3600) return `${Math.floor(s / 60)} min ago`
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`
  return new Date(t * 1000).toLocaleString()
}

/** Plain text of one or more problems, ready to paste to Claude. */
function asText(items: Problem[]) {
  return items.map((p) => [
    `[${new Date(p.time * 1000).toISOString()}] ${p.source}: ${p.message}`,
    Object.keys(p.ref).length ? `ref: ${JSON.stringify(p.ref)}` : '',
    p.detail
  ].filter(Boolean).join('\n')).join('\n\n---\n\n')
}

async function copy(text: string, what: string) {
  try { await navigator.clipboard.writeText(text); toast(`${what} copied. Paste it to Claude.`) } catch (e) { toast.error(e) }
}

function Row({ p }: { p: Problem }) {
  const [open, setOpen] = useState(false)
  const Icon = ICON[p.kind] ?? AlertTriangle
  return (
    <div className="cs-in rounded-2xl bg-panel">
      <div className="flex items-start gap-3 px-5 py-4">
        <span className={cn('mt-0.5 grid h-8 w-8 shrink-0 place-items-center rounded-full', p.kind === 'error' ? 'bg-bad/15 text-bad' : 'bg-warn/15 text-warn')}>
          <Icon size={15} />
        </span>
        <button onClick={() => setOpen(!open)} className="min-w-0 flex-1 text-left cursor-pointer" aria-expanded={open}>
          <div className="flex items-center gap-2 text-[11px] text-dim">
            <span className="rounded-full bg-panel-2 px-2 py-0.5 text-muted">{p.source}</span>
            <span>{ago(p.time)}</span>
          </div>
          <div className="mt-1 break-words text-sm font-medium">{p.message}</div>
          {!open && p.detail && <div className="mt-1 line-clamp-1 text-xs text-dim">{p.detail.split('\n').filter(Boolean).pop()}</div>}
        </button>
        <Button size="sm" variant="ghost" onClick={() => copy(asText([p]), 'Details')} title="Copy this problem with its details">
          <Copy size={13} /> Copy
        </Button>
        <button onClick={() => setOpen(!open)} aria-label={open ? 'Hide details' : 'Show details'} className="mt-1.5 text-muted hover:text-ink cursor-pointer">
          {open ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
        </button>
      </div>
      {open && p.detail && (
        <pre className="mx-5 mb-4 max-h-80 overflow-auto whitespace-pre-wrap break-words rounded-xl bg-bg/70 p-4 font-mono text-[11px] leading-relaxed text-muted">{p.detail}</pre>
      )}
    </div>
  )
}

/** Everything that went wrong, newest first, so it can be read (or pasted to Claude) instead of described. */
export function ProblemsView({ api, tick, onChange }: { api: Api; tick: number; onChange: (n: number) => void }) {
  const [items, setItems] = useState<Problem[] | null>(null)
  const [busy, setBusy] = useState(false)

  const load = useCallback(() => {
    api.problems().then((r) => { setItems(r.items); onChange(r.count) }).catch((e) => { setItems([]); toast.error(e) })
  }, [api, onChange])
  useEffect(load, [load, tick])

  async function clear() {
    setBusy(true)
    try { await api.clearProblems(); setItems([]); onChange(0); toast('List cleared') } catch (e) { toast.error(e) } finally { setBusy(false) }
  }

  return (
    <div className="space-y-5">
      <p className="-mt-3 text-sm text-muted">
        Errors and failed videos, clips and posts, newest first. Copy one (or all) and paste it to Claude to get it fixed.
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" variant="ghost" className="-ml-3" onClick={load}><RefreshCw size={13} /> Refresh</Button>
        <Button size="sm" variant="ghost" onClick={() => window.desktop.openLog()} title="The full backend log file"><FileText size={13} /> Open log file</Button>
        <Button size="sm" disabled={!items?.length} onClick={() => items && copy(asText(items), `${items.length} problem${items.length === 1 ? '' : 's'}`)}>
          <Copy size={13} /> Copy all
        </Button>
        <Button size="sm" variant="danger" className="ml-auto" disabled={!items?.length || busy} onClick={clear} title="Hide everything listed now (failed items stay failed)">
          {busy ? <Loader2 size={13} className="animate-spin" /> : <Trash2 size={13} />} Clear list
        </Button>
      </div>
      {items === null ? (
        <div className="space-y-3">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-20 rounded-2xl" />)}</div>
      ) : items.length === 0 ? (
        <div className="flex flex-col items-center gap-3 rounded-3xl border border-dashed border-line py-20 text-center">
          <CheckCircle2 size={28} className="text-good" />
          <div className="font-display text-lg font-bold">No problems</div>
          <div className="text-sm text-muted">Anything that goes wrong shows up here.</div>
        </div>
      ) : (
        <div className="space-y-2.5">{items.map((p, i) => <Row key={`${p.kind}-${p.time}-${i}`} p={p} />)}</div>
      )}
    </div>
  )
}
