import { useEffect, useMemo, useState } from 'react'
import { CalendarClock, Copy, Send } from 'lucide-react'
import { Api, Campaign, Post } from '@/lib/api'
import { cn } from '@/lib/utils'
import { toast } from '@/lib/toast'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { openPosters, PostRow, whenText } from '@/components/Posting'

type Filter = number | 'all' | 'none'

/** The posting queue: what's due now, what's coming, and the links of what's posted. */
export function PostsView({ api, campaigns, tick }: { api: Api; campaigns: Campaign[]; tick: number }) {
  const [posts, setPosts] = useState<Post[] | null>(null)
  const [filter, setFilter] = useState<Filter>('all')
  const [, setNow] = useState(0)

  useEffect(() => { api.posts().then(setPosts).catch((e) => toast.error(e)) }, [api, tick])
  // "due now" changes with the clock
  useEffect(() => { const t = setInterval(() => setNow((x) => x + 1), 30_000); return () => clearInterval(t) }, [])

  const shown = useMemo(() => (posts ?? []).filter((p) =>
    filter === 'all' ? true : filter === 'none' ? p.campaign_id == null : p.campaign_id === filter), [posts, filter])
  const now = Date.now() / 1000
  const due = shown.filter((p) => (p.status === 'scheduled' && p.due_at <= now) || p.status === 'posting' || p.status === 'failed')
  const upcoming = shown.filter((p) => p.status === 'scheduled' && p.due_at > now)
  const posted = shown.filter((p) => p.status === 'posted').sort((a, b) => (b.posted_at ?? 0) - (a.posted_at ?? 0))
  const days = useMemo(() => {
    const m = new Map<string, Post[]>()
    for (const p of upcoming) {
      const k = whenText(p.due_at).replace(/\s\d{1,2}:\d{2}.*$/, '')
      m.set(k, [...(m.get(k) ?? []), p])
    }
    return [...m.entries()]
  }, [upcoming])

  const usedCampaigns = campaigns.filter((c) => posts?.some((p) => p.campaign_id === c.id))
  const hasNone = posts?.some((p) => p.campaign_id == null)

  function copyLinks() {
    const links = posted.filter((p) => p.url).map((p) => p.url!)
    if (!links.length) { toast('No links yet. Paste them on the posted rows below.'); return }
    navigator.clipboard.writeText(links.join('\n'))
    toast(`${links.length} link${links.length === 1 ? '' : 's'} copied, ready to submit to the campaign`)
  }

  if (!posts) return <div className="space-y-2">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-14" />)}</div>

  return (
    <div className="space-y-6 pb-10">
      {(usedCampaigns.length > 0 || hasNone) && (
        <div className="flex flex-wrap gap-1.5">
          {([['all', 'All campaigns'], ...usedCampaigns.map((c) => [c.id, c.name]), ...(hasNone ? [['none', 'No campaign']] : [])] as [Filter, string][]).map(([id, label]) => (
            <button key={String(id)} onClick={() => setFilter(id)}
              className={cn('rounded-full border px-3 py-1 text-xs cursor-pointer', filter === id ? 'border-accent bg-accent/15 text-ink' : 'border-line text-muted hover:text-ink')}>
              {label}
            </button>
          ))}
        </div>
      )}

      {!posts.length && (
        <div className="rounded-xl border border-line py-16 text-center text-sm text-muted">
          Nothing queued yet. Open a clip's <b className="text-ink">Post</b> tab, or select clips on the grid and press <b className="text-ink">Post</b>.
        </div>
      )}

      {due.length > 0 && (
        <section className="space-y-2">
          <div className="flex items-center gap-2">
            <h2 className="text-sm font-semibold text-warn">Now · {due.length}</h2>
            <Button size="sm" variant="primary" className="ml-auto" onClick={() => openPosters(due.filter((p) => p.status !== 'posting').slice(0, 3), api)}
              title="Opens up to 3 posting windows at once"><Send size={13} /> Post {Math.min(3, due.length)} now</Button>
          </div>
          {due.map((p) => <PostRow key={p.id} api={api} post={p} showClip />)}
        </section>
      )}

      {days.length > 0 && (
        <section className="space-y-3">
          <h2 className="flex items-center gap-2 text-sm font-semibold"><CalendarClock size={15} className="text-accent" /> Coming up · {upcoming.length}</h2>
          {days.map(([day, list]) => (
            <div key={day} className="space-y-2">
              <div className="text-xs uppercase tracking-wide text-muted">{day}</div>
              {list.map((p) => <PostRow key={p.id} api={api} post={p} showClip />)}
            </div>
          ))}
        </section>
      )}

      {posted.length > 0 && (
        <section className="space-y-2">
          <div className="flex items-center gap-2">
            <h2 className="text-sm font-semibold">Posted · {posted.length}</h2>
            <Button size="sm" className="ml-auto" onClick={copyLinks}
              title="Copy every post link of this list, one per line, to submit to the campaign"><Copy size={13} /> Copy all links</Button>
          </div>
          {posted.map((p) => <PostRow key={p.id} api={api} post={p} showClip />)}
        </section>
      )}
    </div>
  )
}
