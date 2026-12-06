/** Motion & sound for the live preview: zoom punches and which music file plays (same choice as the backend). */
import { MotionMode, SfxName } from '@/lib/api'

// ------------------------------------------------------------------ motion & sound
/** Same numbers as the backend (motion.py), so the preview zooms and sounds like the export. */
export const MOTION = {
  zoom: {
    subtle: { amount: 0.08, hold: 0.9, in: 0.12, out: 0.3 },
    strong: { amount: 0.16, hold: 1.1, in: 0.05, out: 0.25 }
  } as Record<string, { amount: number; hold: number; in: number; out: number }>,
  sfxLead: { whoosh: 0.27, impact: 0, pop: 0 } as Record<string, number>,
  duck: 0.35, musicGain: 0.6, sfxGain: 0.8, zoomY: 0.45
}

/** How far the picture is zoomed in at source time t (1 = not zoomed). */
export function zoomAt(mode: MotionMode, punches: number[], t: number) {
  const z = MOTION.zoom[mode]
  if (!z) return 1
  let env = 0
  for (const p of punches) {
    const b = p + z.in + z.hold + z.out
    env += Math.max(0, Math.min(1, (t - p) / z.in, (b - t) / z.out))
  }
  return 1 + z.amount * env
}

/** The music file a style's choice means for this clip (same pick as the backend). */
export function pickMusic(choice: string, files: string[], clipId: number) {
  if (!choice || !files.length) return null
  if (choice === 'random') return files[Math.abs(clipId) % files.length]
  return files.includes(choice) ? choice : null
}

export interface MotionPreview {
  mode: MotionMode; punches: number[]
  sfx: SfxName; sfxVolume: number
  music: string | null; musicVolume: number; duck: boolean
}
