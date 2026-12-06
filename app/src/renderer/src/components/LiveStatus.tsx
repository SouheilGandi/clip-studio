import { CircleStop, Radio } from 'lucide-react'
import { Api, Job, liveOf } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { toast } from '@/lib/toast'
import { cn } from '@/lib/utils'

const hms = (sec: number) => {
  const h = Math.floor(sec / 3600)
  const m = Math.floor((sec % 3600) / 60)
  return h ? `${h}h ${m.toString().padStart(2, '0')}m` : `${m} min`
}

/** Red LIVE / WAITING badge for a live stream project. */
export function LiveBadge({ job }: { job: Job }) {
  const live = liveOf(job)
  if (!live) return null
  const recording = job.status === 'live'
  const waiting = job.status === 'waiting'
  if (!recording && !waiting) return null
  return (
    <span className={cn('inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-bold tracking-wide',
      recording ? 'bg-bad text-white' : 'bg-panel-2 text-muted')}>
      <span className={cn('h-1.5 w-1.5 rounded-full', recording ? 'bg-white animate-pulse' : 'bg-muted')} />
      {recording ? 'LIVE' : 'WAITING'}
    </span>
  )
}

/** One line under a live project: recording time, next clips countdown, chat, and Stop. */
export function LiveLine({ api, job }: { api: Api; job: Job }) {
  const live = liveOf(job)
  if (!live || (job.status !== 'live' && job.status !== 'waiting')) return null
  const recording = job.status === 'live'
  async function stop() {
    try {
      await api.stopLive(job.id)
      toast(recording ? 'Stopping: the last part is still clipped' : 'Stopped waiting')
    } catch (e) { toast.error(e) }
  }
  return (
    <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted">
      <Radio size={12} className={recording ? 'text-bad' : 'text-muted'} />
      <span className="capitalize">{live.platform}</span>
      <span>· {live.channel}</span>
      {recording && live.recorded != null && <span>· recording {hms(live.recorded)}</span>}
      {recording && live.next_in != null && /^recording/.test(job.message) && <span>· next clips in {Math.max(1, Math.round(live.next_in / 60))} min</span>}
      {recording && !/^recording/.test(job.message) && <span className="text-accent">· {job.message}</span>}
      {recording && live.chunks ? <span>· {live.chunks} part{live.chunks === 1 ? '' : 's'} clipped</span> : null}
      {recording && live.chat && <span>· reading chat</span>}
      {!recording && <span className="text-accent">· {job.message}</span>}
      <Button size="sm" variant="ghost" className="h-6 px-2 text-[11px]" title={recording ? 'Stop recording and clip the last part' : 'Stop waiting'}
        onClick={(e) => { e.stopPropagation(); stop() }}>
        <CircleStop size={12} /> Stop
      </Button>
    </div>
  )
}
