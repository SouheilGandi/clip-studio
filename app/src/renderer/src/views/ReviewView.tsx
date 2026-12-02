import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Check, FolderOpen, Loader2, Minus, Play, Plus, RotateCcw, Save, Sparkles, Undo2, X
} from 'lucide-react'
import { ACTIVE, Api, byScore, Clip, Job, Segment } from '@/lib/api'
import { cn, fmtTime } from '@/lib/utils'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardBody } from '@/components/ui/card'
import { Input } from '@/components/ui/field'
import { Timeline } from '@/components/Timeline'

const CLIP_TONE: Record<Clip['status'], 'neutral' | 'accent' | 'good' | 'warn' | 'bad'> = {
  pending: 'neutral', rendering: 'accent', ready: 'accent', approved: 'good', rejected: 'bad', failed: 'bad'
}
const CLIP_LABEL: Record<Clip['status'], string> = {
  pending: 'waiting', rendering: 'rendering', ready: 'to review', approved: 'approved', rejected: 'rejected', failed: 'failed'
}

function JobList({ jobs, selected, onSelect }: { jobs: Job[]; selected: number | null; onSelect: (id: number) => void }) {
  if (!jobs.length) return <p className="text-sm text-muted">No videos with clips yet. Add some in the Queue.</p>
  return (
    <div className="space-y-1.5">
      {jobs.map((j) => {
        const c = j.clip_counts
        return (
          <button key={j.id} onClick={() => onSelect(j.id)}
            className={cn('w-full rounded-lg px-3 py-2.5 text-left transition-colors cursor-pointer',
              selected === j.id ? 'bg-panel-2 ring-1 ring-line' : 'hover:bg-panel-2/60')}>
            <div className="truncate text-sm">{j.title || j.source}</div>
            <div className="mt-1 flex items-center gap-2 text-[11px] text-muted">
              {ACTIVE.includes(j.status) && <Loader2 size={11} className="animate-spin text-accent" />}
              {c && c.ready > 0 && <span className="text-accent">{c.ready} to review</span>}
              {c && c.approved > 0 && <span className="text-good">{c.approved} approved</span>}
              {c && <span>{c.total} clips</span>}
            </div>
          </button>
        )
      })}
    </div>
  )
}

/** Review the clips of one project. With `jobId` the project is fixed (opened from Media). */
export function ReviewView({ api, jobs, tick, jobId: fixedJobId }: { api: Api; jobs: Job[]; tick: number; jobId?: number }) {
  const reviewable = useMemo(() => jobs.filter((j) => (j.clip_counts?.total ?? 0) > 0 || j.status === 'done'), [jobs])
  const [pickedJobId, setJobId] = useState<number | null>(null)
  const jobId = fixedJobId ?? pickedJobId
  const [clips, setClips] = useState<Clip[]>([])
  const [segments, setSegments] = useState<Segment[]>([])
  const [selId, setSelId] = useState<number | null>(null)
  const [draft, setDraft] = useState<{ start: number; end: number; title: string } | null>(null)
  const [playhead, setPlayhead] = useState(0)
  const [duration, setDuration] = useState(0)
  const [more, setMore] = useState(3)
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const src = useRef<HTMLVideoElement>(null)
  const stopAt = useRef<number | null>(null)

  const job = jobs.find((j) => j.id === jobId) ?? null
  const sel = clips.find((c) => c.id === selId) ?? null
  const dirty = !!(sel && draft && (Math.abs(draft.start - sel.start) > 0.05 || Math.abs(draft.end - sel.end) > 0.05 || draft.title !== sel.title))

  // pick the first video that has clips waiting for review
  useEffect(() => {
    if (fixedJobId == null && jobId == null && reviewable.length) {
      setJobId((reviewable.find((j) => (j.clip_counts?.ready ?? 0) > 0) ?? reviewable[0]).id)
    }
  }, [reviewable, jobId, fixedJobId])

  const loadClips = useCallback(async () => {
    if (jobId == null) return
    const j = await api.job(jobId)
    setClips([...j.clips].sort(byScore)) // best AI score first
    if (j.duration) setDuration(j.duration)
  }, [api, jobId])

  useEffect(() => {
    setClips([]); setSegments([]); setSelId(null); setDraft(null); setPlayhead(0); setDuration(0)
    if (jobId == null) return
    loadClips().catch((e) => setErr(String(e)))
    api.transcript(jobId).then(setSegments).catch(() => setSegments([]))
  }, [jobId, api, loadClips])

  useEffect(() => { loadClips().catch(() => {}) }, [tick, loadClips])

  // keep the draft in sync with the selected clip unless the user is editing it
  useEffect(() => {
    if (!sel) { setDraft(null); return }
    setDraft((d) => (d && dirty ? d : { start: sel.start, end: sel.end, title: sel.title }))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sel?.id, sel?.start, sel?.end, sel?.title])

  useEffect(() => {
    if (selId == null && clips.length) setSelId((clips.find((c) => c.status === 'ready') ?? clips[0]).id)
  }, [clips, selId])

  const select = (id: number) => {
    const c = clips.find((x) => x.id === id)
    setSelId(id)
    if (c) setDraft({ start: c.start, end: c.end, title: c.title })
    if (c && src.current) { src.current.currentTime = c.start; setPlayhead(c.start) }
  }

  const seek = (t: number) => {
    stopAt.current = null
    if (src.current) src.current.currentTime = t
    setPlayhead(t)
  }

  const playRange = () => {
    if (!draft || !src.current) return
    src.current.currentTime = draft.start
    stopAt.current = draft.end
    src.current.play()
  }

  async function run(fn: () => Promise<unknown>) {
    setErr(null)
    setBusy(true)
    try {
      await fn()
      await loadClips()
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  const step = (dir: number) => {
    const i = clips.findIndex((c) => c.id === selId)
    const n = clips[i + dir]
    if (n) select(n.id)
  }

  const review = (action: 'approve' | 'reject' | 'reset') => {
    if (!sel) return
    if (action !== 'reset' && (sel.status !== 'ready' || dirty)) return
    run(() => api.review(sel.id, action)).then(() => { if (action !== 'reset') step(1) })
  }

  const save = () => sel && draft && run(() => api.editClip(sel.id, draft))
  const nudge = (k: 'start' | 'end', d: number) => {
    if (!draft) return
    const max = duration || Infinity
    const v = Math.min(Math.max(0, draft[k] + d), max)
    if (k === 'start' && v > draft.end - 1) return
    if (k === 'end' && v < draft.start + 1) return
    setDraft({ ...draft, [k]: v })
    seek(k === 'start' ? v : Math.max(draft.start, v - 2))
  }

  // keyboard: A approve, R reject, ←/→ previous/next clip, space play the clip range
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement)?.closest('input, textarea, select')) return
      if (e.key === 'a') review('approve')
      else if (e.key === 'r') review('reject')
      else if (e.key === 'ArrowRight') step(1)
      else if (e.key === 'ArrowLeft') step(-1)
      else if (e.key === ' ') {
        e.preventDefault()
        if (src.current && !src.current.paused) src.current.pause()
        else playRange()
      } else return
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })

  const busyJob = job ? ACTIVE.includes(job.status) : false

  return (
    <div className={cn('grid gap-6 pb-10', fixedJobId == null && 'grid-cols-[220px_1fr]')}>
      {fixedJobId == null && <JobList jobs={reviewable} selected={jobId} onSelect={setJobId} />}

      {!job ? <div /> : (
        <div className="min-w-0 space-y-4">
          <div className="flex items-center gap-3">
            <div className="min-w-0 flex-1">
              <div className="truncate font-medium">{job.title || job.source}</div>
              <div className="text-xs text-muted">{fmtTime(duration)} · {clips.length} clips{busyJob ? ` · ${job.message}` : ''}</div>
            </div>
            <div className="flex items-center gap-1.5">
              <Input type="number" min={1} max={10} value={more} onChange={(e) => setMore(Number(e.target.value))} className="h-8 w-16" />
              <Button size="sm" disabled={busyJob || busy} onClick={() => run(() => api.pickMore(job.id, more))}
                title="Ask the AI for more clips, avoiding the ones you already have">
                {busyJob ? <Loader2 size={14} className="animate-spin" /> : <Sparkles size={14} />} Pick more
              </Button>
              {job.workdir && <Button size="sm" variant="ghost" title="Open folder" onClick={() => window.desktop.openPath(job.workdir!)}><FolderOpen size={14} /></Button>}
            </div>
          </div>

          <div className="grid grid-cols-[1fr_auto] gap-4">
            <div className="overflow-hidden rounded-xl border border-line bg-black">
              <video ref={src} src={api.sourceUrl(job.id)} controls className="aspect-video w-full"
                onLoadedMetadata={(e) => { if (!duration) setDuration(e.currentTarget.duration) }}
                onTimeUpdate={(e) => {
                  const t = e.currentTarget.currentTime
                  setPlayhead(t)
                  if (stopAt.current != null && t >= stopAt.current) { e.currentTarget.pause(); stopAt.current = null }
                }} />
            </div>
            <div className="w-[200px]">
              <div className="aspect-[9/16] overflow-hidden rounded-xl border border-line bg-black">
                {sel?.status && ['ready', 'approved', 'rejected'].includes(sel.status) && sel.path ? (
                  <video key={`${sel.id}-${sel.updated_at}`} src={api.clipUrl(sel.id, sel.updated_at)} controls className="h-full w-full" />
                ) : (
                  <div className="grid h-full place-items-center p-4 text-center text-xs text-muted">
                    {sel?.status === 'rendering' || sel?.status === 'pending'
                      ? <span className="flex items-center gap-2"><Loader2 size={14} className="animate-spin" /> Rendering…</span>
                      : sel?.status === 'failed' ? sel.error ?? 'Render failed' : 'Select a clip'}
                  </div>
                )}
              </div>
              <div className="mt-1 text-center text-[11px] text-muted">final clip</div>
            </div>
          </div>

          {duration > 0 && (
            <Card>
              <CardBody>
                <Timeline duration={duration} segments={segments} clips={clips} selectedId={selId}
                  draft={draft ? { start: draft.start, end: draft.end } : null} playhead={playhead}
                  onSelect={select}
                  onDraft={(s, e) => { if (draft) setDraft({ ...draft, start: s, end: e }) }}
                  onSeek={seek}
                  onCreate={(s, e) => run(async () => { const c = await api.addClip(job.id, s, e); setSelId(c.id) })} />
              </CardBody>
            </Card>
          )}

          {err && <div className="rounded-lg border border-bad/40 bg-bad/10 px-3 py-2 text-sm text-bad">{err}</div>}

          {sel && draft && (
            <Card>
              <CardBody className="space-y-4">
                <div className="flex items-center gap-3">
                  <span className="text-xs text-muted tabular-nums">#{sel.idx.toString().padStart(2, '0')}</span>
                  {sel.score != null && <Badge tone={sel.score >= 80 ? 'good' : sel.score >= 60 ? 'accent' : 'neutral'}>score {sel.score}</Badge>}
                  <Input value={draft.title} onChange={(e) => setDraft({ ...draft, title: e.target.value })} placeholder="Hook title" className="flex-1" />
                  <Badge tone={CLIP_TONE[sel.status]}>{CLIP_LABEL[sel.status]}</Badge>
                </div>
                {sel.why && <p className="text-xs text-muted">AI: {sel.why}</p>}
                <div className="flex flex-wrap items-center gap-6">
                  {(['start', 'end'] as const).map((k) => (
                    <div key={k} className="flex items-center gap-1.5">
                      <span className="w-9 text-xs capitalize text-muted">{k}</span>
                      <Button size="sm" onClick={() => nudge(k, -1)} title="1 second earlier"><Minus size={13} /></Button>
                      <span className="w-14 text-center text-sm tabular-nums">{fmtTime(draft[k])}.{Math.floor((draft[k] % 1) * 10)}</span>
                      <Button size="sm" onClick={() => nudge(k, 1)} title="1 second later"><Plus size={13} /></Button>
                    </div>
                  ))}
                  <span className="text-xs text-muted tabular-nums">{Math.round(draft.end - draft.start)}s long</span>
                  <Button size="sm" variant="ghost" onClick={playRange} title="Play this range in the source (space)"><Play size={13} /> Preview range</Button>
                </div>
                <div className="flex flex-wrap items-center gap-2 border-t border-line pt-4">
                  <Button variant="primary" disabled={!dirty || busy} onClick={save}><Save size={15} /> Save and re-render</Button>
                  {dirty && <Button variant="ghost" onClick={() => setDraft({ start: sel.start, end: sel.end, title: sel.title })}><Undo2 size={15} /> Undo changes</Button>}
                  <div className="ml-auto flex gap-2">
                    {sel.status === 'approved' || sel.status === 'rejected' ? (
                      <Button onClick={() => review('reset')} disabled={busy}><RotateCcw size={15} /> Undo review</Button>
                    ) : (
                      <>
                        <Button variant="danger" disabled={busy || sel.status !== 'ready' || dirty} onClick={() => review('reject')} title="R"><X size={15} /> Reject</Button>
                        <Button className="bg-good/20 text-good hover:bg-good/30" disabled={busy || sel.status !== 'ready' || dirty} onClick={() => review('approve')} title="A"><Check size={15} /> Approve</Button>
                      </>
                    )}
                  </div>
                </div>
              </CardBody>
            </Card>
          )}

          <div className="flex flex-wrap gap-2">
            {clips.map((c) => (
              <button key={c.id} onClick={() => select(c.id)}
                className={cn('flex max-w-[260px] items-center gap-2 rounded-lg border px-2.5 py-1.5 text-left text-xs cursor-pointer',
                  c.id === selId ? 'border-ink/60 bg-panel-2' : 'border-line hover:bg-panel-2/60')}>
                <span className={cn('h-2 w-2 shrink-0 rounded-full',
                  c.status === 'approved' ? 'bg-good' : c.status === 'rejected' || c.status === 'failed' ? 'bg-bad' : c.status === 'ready' ? 'bg-accent' : 'bg-muted')} />
                {c.score != null && <span className="tabular-nums font-semibold text-muted">{c.score}</span>}
                <span className="truncate">{c.title || 'Untitled'}</span>
              </button>
            ))}
          </div>
          <p className="text-[11px] text-muted">Clips are sorted by AI score, best first. Shortcuts: A approve · R reject · ← → previous/next clip · space play the clip range</p>
        </div>
      )}
    </div>
  )
}
