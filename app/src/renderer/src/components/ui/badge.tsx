import { cn } from '@/lib/utils'

const tones = {
  neutral: 'bg-panel-2 text-muted border-line',
  accent: 'bg-accent/15 text-accent border-accent/30',
  good: 'bg-good/15 text-good border-good/30',
  warn: 'bg-warn/15 text-warn border-warn/30',
  bad: 'bg-bad/15 text-bad border-bad/30'
}

export function Badge({ tone = 'neutral', children, className }: { tone?: keyof typeof tones; children: React.ReactNode; className?: string }) {
  return (
    <span className={cn('inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] font-medium uppercase tracking-wide', tones[tone], className)}>
      {children}
    </span>
  )
}
