import { clsx, type ClassValue } from 'clsx'
import { twMerge } from 'tailwind-merge'

export const cn = (...v: ClassValue[]): string => twMerge(clsx(v))

export function fmtTime(sec: number | null | undefined): string {
  if (sec == null) return '--:--'
  const m = Math.floor(sec / 60)
  const s = Math.floor(sec % 60)
  return `${m}:${s.toString().padStart(2, '0')}`
}

/** The readable message of anything thrown. */
export const errorText = (e: unknown) => (e instanceof Error ? e.message : String(e))
