import { cn } from '@/lib/utils'

/** A grey shape that pulses while its content loads. */
export const Skeleton = ({ className, style }: { className?: string; style?: React.CSSProperties }) => (
  <div className={cn('animate-pulse rounded-lg bg-panel-2', className)} style={style} />
)
