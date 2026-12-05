import type { Clip } from './types'

type Tone = 'neutral' | 'accent' | 'good' | 'bad'

/** How each clip status reads in the app: words, badge tone and grid dot colour. */
export const CLIP_STATUS: Record<Clip['status'], { label: string; tone: Tone; dot: string }> = {
  pending: { label: 'waiting', tone: 'neutral', dot: 'bg-muted' },
  rendering: { label: 'processing', tone: 'accent', dot: 'bg-muted' },
  ready: { label: 'to review', tone: 'accent', dot: 'bg-accent' },
  approved: { label: 'approved', tone: 'good', dot: 'bg-good' },
  rejected: { label: 'rejected', tone: 'bad', dot: 'bg-bad' },
  failed: { label: 'failed', tone: 'bad', dot: 'bg-bad' }
}
