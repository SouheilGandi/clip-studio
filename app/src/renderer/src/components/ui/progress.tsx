import { cn } from '@/lib/utils'

export function Progress({ value, className, indeterminate }: { value: number; className?: string; indeterminate?: boolean }) {
  return (
    <div className={cn('h-1.5 w-full overflow-hidden rounded-full bg-panel-2', className)}>
      <div
        className={cn('h-full rounded-full bg-accent transition-[width] duration-300', indeterminate && 'animate-pulse')}
        style={{ width: `${indeterminate ? 100 : Math.max(2, Math.min(100, value * 100))}%` }}
      />
    </div>
  )
}
