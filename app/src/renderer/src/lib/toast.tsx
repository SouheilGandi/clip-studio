import { useSyncExternalStore } from 'react'
import { AlertTriangle, CheckCircle2, Info, X } from 'lucide-react'
import { cn } from '@/lib/utils'

/** Small messages in the bottom corner instead of text that pushes the layout around. */
export interface Toast {
  id: number
  text: string
  tone: 'good' | 'bad' | 'info'
  action?: { label: string; run: () => void }
}

let items: Toast[] = []
let next = 1
const subs = new Set<() => void>()
const emit = () => subs.forEach((f) => f())

export function toast(text: string, opts: { tone?: Toast['tone']; action?: Toast['action']; ms?: number } = {}) {
  const t: Toast = { id: next++, text, tone: opts.tone ?? 'good', action: opts.action }
  items = [...items.slice(-3), t]
  emit()
  setTimeout(() => dismiss(t.id), opts.ms ?? (t.tone === 'bad' ? 7000 : t.action ? 6000 : 2500))
}
toast.error = (e: unknown) => toast(e instanceof Error ? e.message : String(e), { tone: 'bad' })

export function dismiss(id: number) {
  items = items.filter((t) => t.id !== id)
  emit()
}

export function Toaster() {
  const list = useSyncExternalStore((f) => { subs.add(f); return () => { subs.delete(f) } }, () => items)
  return (
    <div className="pointer-events-none fixed bottom-4 right-4 z-50 flex w-[360px] flex-col gap-2">
      {list.map((t) => (
        <div key={t.id} className={cn('pointer-events-auto flex items-start gap-2.5 cs-in rounded-2xl border bg-panel-2 px-4 py-3 text-sm shadow-[0_20px_50px_rgba(0,0,0,0.5)]',
          t.tone === 'bad' ? 'border-bad/40' : 'border-line')}>
          {t.tone === 'good' ? <CheckCircle2 size={16} className="mt-0.5 shrink-0 text-good" />
            : t.tone === 'bad' ? <AlertTriangle size={16} className="mt-0.5 shrink-0 text-bad" />
            : <Info size={16} className="mt-0.5 shrink-0 text-accent" />}
          <span className="flex-1">{t.text}</span>
          {t.action && (
            <button className="shrink-0 font-medium text-accent hover:underline cursor-pointer"
              onClick={() => { t.action!.run(); dismiss(t.id) }}>{t.action.label}</button>
          )}
          <button className="shrink-0 text-muted hover:text-ink cursor-pointer" onClick={() => dismiss(t.id)}><X size={14} /></button>
        </div>
      ))}
    </div>
  )
}
