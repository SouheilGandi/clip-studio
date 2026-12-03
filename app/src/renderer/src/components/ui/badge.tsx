import { cn } from '@/lib/utils'

const tones = {
  neutral: 'bg-panel-2 text-muted',
  accent: 'bg-accent/15 text-accent',
  good: 'bg-good/15 text-good',
  warn: 'bg-warn/15 text-warn',
  bad: 'bg-bad/15 text-bad'
}

export function Badge({ tone = 'neutral', children, className }: { tone?: keyof typeof tones; children: React.ReactNode; className?: string }) {
  return (
    <span className={cn('inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[11px] font-medium', tones[tone], className)}>
      {children}
    </span>
  )
}
