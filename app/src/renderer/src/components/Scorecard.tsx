import { Clip } from '@/lib/api'
import { cn } from '@/lib/utils'

const LABELS: Record<string, string> = {
  hook: 'Hook', payoff: 'Payoff', standalone: 'No context needed', emotion: 'Emotion', reach: 'Broad appeal', rules: 'Campaign rules'
}
const SIGNALS: Record<string, string> = {
  replay: 'Replayed on YouTube', chat: 'Chat reacted', loud: 'Loud moment', react: 'Laughing / cheering', laugh: 'Laughter', fast: 'Fast, excited talk'
}

function tone(v: number) {
  return v >= 8 ? 'bg-good' : v >= 5 ? 'bg-accent' : 'bg-bad'
}

/** The AI's marks per criterion (0-10) with its reasons, viewer signals and the critic's note. */
export function Scorecard({ card, compact = false }: { card: NonNullable<Clip['scorecard']>; compact?: boolean }) {
  const marks = Object.entries(card.marks || {}).filter(([k]) => k in LABELS)
  const hot = Object.entries(card.signals || {}).filter(([, v]) => v >= 0.5)
  if (!marks.length && !hot.length && !card.critic) return null
  return (
    <div className={cn('space-y-1.5', compact ? 'text-[11px]' : 'text-xs')}>
      {marks.map(([k, v]) => (
        <div key={k}>
          <div className="flex items-center gap-2">
            <span className={cn('shrink-0', compact ? 'w-24' : 'w-32')}>{LABELS[k]}</span>
            <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-line">
              <div className={cn('h-full', tone(v))} style={{ width: `${v * 10}%` }} />
            </div>
            <span className="w-5 text-right tabular-nums">{v}</span>
          </div>
          {card.reasons?.[k] && <div className="text-muted">{card.reasons[k]}</div>}
        </div>
      ))}
      {!!hot.length && (
        <div className="flex flex-wrap gap-1 pt-0.5">
          {hot.map(([k]) => <span key={k} className="rounded bg-accent/15 px-1.5 py-0.5 text-accent">🔥 {SIGNALS[k] || k}</span>)}
        </div>
      )}
      {card.critic && <div className="text-muted">Critic: {card.critic}</div>}
    </div>
  )
}
