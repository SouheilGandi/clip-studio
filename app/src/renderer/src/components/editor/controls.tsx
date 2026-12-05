/** Small form controls used by the editor panels. */
import { cn } from '@/lib/utils'
import { Label } from '@/components/ui/field'

export function Color({ label, value, onChange }: { label: string; value: string; onChange: (v: string) => void }) {
  return (
    <label className="flex items-center gap-2 text-xs">
      <input type="color" value={value} onChange={(e) => onChange(e.target.value.toUpperCase())}
        className="h-7 w-9 cursor-pointer rounded border border-line bg-transparent p-0.5" />
      {label}
    </label>
  )
}

export function Slider({ label, value, min, max, step = 1, onChange, suffix = '' }: {
  label: string; value: number; min: number; max: number; step?: number; onChange: (v: number) => void; suffix?: string
}) {
  return (
    <div>
      <Label>{label} · {value}{suffix}</Label>
      <input type="range" min={min} max={max} step={step} value={value} onChange={(e) => onChange(Number(e.target.value))}
        className="w-full accent-[var(--color-accent)]" />
    </div>
  )
}

export function Check({ label, checked, onChange }: { label: string; checked: boolean; onChange: (v: boolean) => void }) {
  return (
    <label className="flex items-center gap-2 text-xs cursor-pointer">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} className="accent-[var(--color-accent)]" />
      {label}
    </label>
  )
}

export function Choice<T extends string>({ value, options, labels, onChange, disabled }: {
  value: T; options: readonly T[]; labels: Record<T, string>; onChange: (v: T) => void; disabled?: boolean
}) {
  return (
    <div className="flex gap-1.5">
      {options.map((o) => (
        <button key={o} disabled={disabled} onClick={() => onChange(o)}
          className={cn('flex-1 rounded-md border px-2 py-1.5 text-xs cursor-pointer disabled:cursor-not-allowed disabled:opacity-50',
            value === o ? 'border-accent bg-accent/15 text-ink' : 'border-line text-muted hover:text-ink')}>
          {labels[o]}
        </button>
      ))}
    </div>
  )
}
