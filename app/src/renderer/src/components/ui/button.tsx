import { ButtonHTMLAttributes, forwardRef } from 'react'
import { cn } from '@/lib/utils'

type Variant = 'primary' | 'secondary' | 'ghost' | 'danger' | 'light'
type Size = 'sm' | 'md' | 'lg'

const variants: Record<Variant, string> = {
  primary: 'bg-accent text-accent-ink font-semibold hover:brightness-110 active:brightness-95',
  light: 'bg-ink text-bg font-semibold hover:bg-ink/90',
  secondary: 'bg-panel-2 text-ink border border-line hover:bg-line/70',
  ghost: 'text-muted hover:text-ink hover:bg-panel-2',
  danger: 'text-bad hover:bg-bad/10'
}
const sizes: Record<Size, string> = {
  sm: 'h-8 px-3 text-xs gap-1.5',
  md: 'h-10 px-4 text-sm gap-2',
  lg: 'h-12 px-6 text-[15px] gap-2'
}

export const Button = forwardRef<HTMLButtonElement, ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant; size?: Size }>(
  ({ className, variant = 'secondary', size = 'md', ...props }, ref) => (
    <button
      ref={ref}
      className={cn(
        'inline-flex items-center justify-center whitespace-nowrap rounded-full font-medium transition-[background-color,color,filter,transform] duration-150 active:scale-[0.98] disabled:opacity-40 disabled:pointer-events-none cursor-pointer',
        variants[variant], (variant === 'primary' || variant === 'light') && 'disabled:bg-panel-2 disabled:text-muted disabled:opacity-100', sizes[size], className
      )}
      {...props}
    />
  )
)
Button.displayName = 'Button'

/** A row of pill tabs, like the main navigation: the active one is a solid light pill. */
export function Pills<T extends string | number>({ items, value, onChange, className, size = 'md' }: {
  items: { id: T; label: React.ReactNode; badge?: React.ReactNode }[]
  value: T
  onChange: (v: T) => void
  className?: string
  size?: 'sm' | 'md'
}) {
  return (
    <div role="tablist" className={cn('inline-flex flex-wrap gap-1 rounded-full bg-panel p-1', className)}>
      {items.map((it) => (
        <button key={String(it.id)} role="tab" aria-selected={value === it.id} onClick={() => onChange(it.id)}
          className={cn('relative inline-flex items-center gap-1.5 rounded-full font-medium transition-colors cursor-pointer',
            size === 'sm' ? 'h-7 px-3 text-xs' : 'h-9 px-4 text-[13px]',
            value === it.id ? 'bg-ink text-bg' : 'text-muted hover:text-ink')}>
          {it.label}{it.badge}
        </button>
      ))}
    </div>
  )
}
