import { useMemo, useRef, useState } from 'react'
import { AlertTriangle, Check, CheckSquare, Layers, Loader2, PackageCheck, RotateCcw, Send, Square, X } from 'lucide-react'
import { ACTIVE, Api, byScore, Clip, Job } from '@/lib/api'
import { EditDraftDialog } from '@/components/EditDraftDialog'
import { cn, fmtTime } from '@/lib/utils'
import { toast } from '@/lib/toast'
import { Button, Pills } from '@/components/ui/button'
import { PostDialog } from '@/components/Posting'
import { Scorecard } from '@/components/Scorecard'

export type GridTab = 'review' | 'approved' | 'rejected' | 'all'

const TABS: { id: GridTab; label: string; match: (c: Clip) => boolean }[] = [
  { id: 'review', label: 'To review', match: (c) => ['ready', 'pending', 'rendering', 'failed'].includes(c.status) },
  { id: 'approved', label: 'Approved', match: (c) => c.status === 'approved' },
  { id: 'rejected', label: 'Rejected', match: (c) => c.status === 'rejected' },
  { id: 'all', label: 'All', match: () => true }
]

const DOT: Record<Clip['status'], string> = {
  pending: 'bg-muted', rendering: 'bg-muted', ready: 'bg-accent', approved: 'bg-good', rejected: 'bg-bad', failed: 'bg-bad'
}
const STATUS: Record<Clip['status'], string> = {
  pending: 'waiting', rendering: 'processing', ready: 'to review', approved: 'approved', rejected: 'rejected', failed: 'failed'
}

function scoreTone(s: number) {
  return s >= 80 ? 'text-accent' : s >= 60 ? 'text-white' : 'text-white/70'
}

/** One 9:16 card: thumbnail, plays muted on hover, score, duration, hook title, status. */
function ClipCard({ api, clip, picked, picking, onOpen, onPick }: {
  api: Api; clip: Clip; picked: boolean; picking: boolean; onOpen: () => void; onPick: () => void
}) {
  const [hover, setHover] = useState(false)
  const [thumbOk, setThumbOk] = useState(true)
  const ready = ['ready', 'approved', 'rejected'].includes(clip.status) && !!clip.path
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined)
  return (
    <div className="group relative"
      onMouseEnter={() => { timer.current = setTimeout(() => setHover(true), 250) }}
      onMouseLeave={() => { clearTimeout(timer.current); setHover(false) }}>
      <button onClick={picking ? onPick : onOpen} disabled={!ready && clip.status !== 'failed'}
        className={cn('block w-full overflow-hidden rounded-2xl bg-black text-left ring-1 transition-all duration-200 cursor-pointer disabled:cursor-default group-hover:-translate-y-0.5',
          picked ? 'ring-2 ring-accent' : 'ring-transparent group-hover:ring-ink/30')}>
        <div className="relative aspect-[9/16]">
          {ready && hover ? (
            <video src={api.clipUrl(clip.id, clip.updated_at)} autoPlay muted loop playsInline className="h-full w-full object-cover" />
          ) : ready && thumbOk ? (
            <img src={api.thumbUrl(clip.id, clip.updated_at)} onError={() => setThumbOk(false)} loading="lazy" alt=""
              className="h-full w-full object-cover" />
          ) : (
            <div className="grid h-full place-items-center bg-panel-2 text-xs text-muted">
              {clip.status === 'failed'
                ? <span className="flex items-center gap-1.5 text-bad"><AlertTriangle size={14} /> failed</span>
                : ready ? 'no preview'
                : <span className="flex items-center gap-1.5"><Loader2 size={14} className="animate-spin" /> {STATUS[clip.status]}</span>}
            </div>
          )}
          <div className="pointer-events-none absolute inset-x-0 top-0 h-20 bg-gradient-to-b from-black/55 to-transparent" />
          {clip.score != null && (
            <span className={cn('peer absolute left-3 top-2 font-display text-[28px] font-bold leading-none tracking-[-0.04em] tabular-nums [text-shadow:0_1px_8px_rgba(0,0,0,0.5)]', scoreTone(clip.score))}
              title="AI score">
              {clip.score}
            </span>
          )}
          {clip.scorecard && (
            <div className="pointer-events-none absolute inset-x-2 top-11 z-10 rounded-2xl border border-line bg-panel/95 p-3 text-ink opacity-0 shadow-lg transition-opacity peer-hover:opacity-100">
              <Scorecard card={clip.scorecard} compact />
            </div>
          )}
          <span className="absolute bottom-2.5 right-2.5 rounded-full bg-black/70 px-2 py-0.5 text-[11px] tabular-nums text-white">
            {fmtTime(clip.end - clip.start)}
          </span>
          {!!clip.needs_render && (
            <span className="absolute bottom-2.5 left-1/2 -translate-x-1/2 rounded-full bg-black/70 px-2 py-0.5 text-[10px] text-white"
              title="You edited this clip. The preview here shows the old version; the export uses your edits.">edited</span>
          )}
          {clip.checks?.some((k) => !k.ok) && (
            <span className="absolute bottom-2.5 left-2.5 rounded-full bg-black/70 p-1 text-warn" title="Breaks a campaign rule"><AlertTriangle size={12} /></span>
          )}
        </div>
      </button>
      {ready && (
        <button onClick={onPick} title="Select"
          className={cn('absolute right-2.5 top-2.5 rounded-lg bg-black/60 p-1 text-white transition-opacity cursor-pointer',
            picked || picking ? 'opacity-100' : 'opacity-0 group-hover:opacity-100')}>
          {picked ? <CheckSquare size={16} className="text-accent" /> : <Square size={16} />}
        </button>
      )}
      <div className="mt-2.5 flex items-start gap-2 px-0.5">
        <span className={cn('mt-1.5 h-2 w-2 shrink-0 rounded-full', DOT[clip.status])} title={STATUS[clip.status]} />
        <div className="min-w-0">
          <div className="line-clamp-2 text-[14px] font-semibold leading-snug">{clip.title || 'Untitled'}</div>
          {clip.edit && (
            <div className="mt-1 flex items-start gap-1.5 text-[11px] leading-snug text-muted">
              <span className="flex shrink-0 items-center gap-1 rounded-full bg-accent/15 px-1.5 py-px font-semibold text-accent">
                <Layers size={10} /> {clip.edit.kind === 'story' ? 'Story edit' : 'Compilation'} · {clip.edit.parts.length}
              </span>
              {clip.why && <span className="line-clamp-2" title={clip.why}>{clip.why}</span>}
            </div>
          )}
          <div className="truncate text-[11px] text-dim">{clip.job_title || clip.job_source}</div>
        </div>
      </div>
    </div>
  )
}

/** A grey card for a video that is still being downloaded / transcribed / picked. */
function ProcessingCard({ job }: { job: Job }) {
  return (
    <div>
      <div className="grid aspect-[9/16] place-items-center rounded-2xl border border-dashed border-line bg-panel/60 p-3 text-center text-xs text-muted">
        <div className="space-y-2">
          <Loader2 size={18} className="mx-auto animate-spin text-accent" />
          <div>{job.message || job.status}</div>
          <div className="h-1 w-24 overflow-hidden rounded-full bg-line"><div className="h-full bg-accent" style={{ width: `${Math.round(job.progress * 100)}%` }} /></div>
        </div>
      </div>
      <div className="mt-2 truncate px-0.5 text-[11px] text-muted">{job.title || job.source}</div>
    </div>
  )
}

/** All clips of a campaign, ranked by AI score, as a grid of vertical cards. */
export function ClipGrid({ api, clips, jobs, campaignId, tab, onTab, video, onVideo, onOpen, onChanged }: {
  api: Api; clips: Clip[]; jobs: Job[]; campaignId: number | null
  tab: GridTab; onTab: (t: GridTab) => void; video: number | null; onVideo: (id: number | null) => void
  onOpen: (clipId: number, list: number[]) => void; onChanged: () => void
}) {
  const [picked, setPicked] = useState<Set<number>>(new Set())
  const [busy, setBusy] = useState<string | null>(null)
  const [posting, setPosting] = useState<number[] | null>(null)
  const [drafting, setDrafting] = useState(false)

  const inVideo = useMemo(() => clips.filter((c) => video == null || c.job_id === video), [clips, video])
  const shown = useMemo(() => inVideo.filter(TABS.find((t) => t.id === tab)!.match).sort(byScore), [inVideo, tab])
  const counts = useMemo(() => Object.fromEntries(TABS.map((t) => [t.id, inVideo.filter(t.match).length])), [inVideo])
  const processing = jobs.filter((j) => (video == null || j.id === video) &&
    (j.status === 'queued' || (ACTIVE.includes(j.status) && j.status !== 'rendering')) && !clips.some((c) => c.job_id === j.id))
  const videos = jobs.filter((j) => clips.some((c) => c.job_id === j.id))
  const pickedIds = shown.filter((c) => picked.has(c.id)).map((c) => c.id)

  const toggle = (id: number) => setPicked((p) => { const n = new Set(p); if (n.has(id)) n.delete(id); else n.add(id); return n })

  async function bulk(kind: 'approve' | 'reject' | 'reset' | 'export') {
    setBusy(kind)
    try {
      if (kind === 'export') {
        const r = await api.exportClips({ campaign_id: campaignId, clip_ids: pickedIds })
        toast(`${r.count} clip${r.count === 1 ? '' : 's'} exported${r.posts_failed ? ' (post texts failed, write them in the Post tab)' : ''}`,
          { action: { label: 'Open folder', run: () => window.desktop.openPath(r.folder) } })
      } else {
        for (const id of pickedIds) await api.review(id, kind).catch(() => {})
        toast(`${pickedIds.length} clip${pickedIds.length === 1 ? '' : 's'} ${kind === 'approve' ? 'approved' : kind === 'reject' ? 'rejected' : 'back to review'}`)
      }
      setPicked(new Set())
      onChanged()
    } catch (e) {
      toast.error(e)
    } finally {
      setBusy(null)
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <Pills value={tab} onChange={(id) => { onTab(id); setPicked(new Set()) }}
          items={TABS.map((t) => ({ id: t.id, label: <>{t.label} <span className="tabular-nums opacity-60">{counts[t.id]}</span></> }))} />
        {videos.length > 1 && (
          <div className="flex flex-wrap gap-1.5">
            {[null, ...videos.map((j) => j.id)].map((id) => {
              const j = videos.find((x) => x.id === id)
              return (
                <button key={id ?? 'all'} onClick={() => onVideo(id)}
                  className={cn('h-8 max-w-[240px] truncate rounded-full px-3.5 text-xs cursor-pointer transition-colors',
                    video === id ? 'bg-panel-2 font-medium text-ink ring-1 ring-ink/25' : 'border border-line text-muted hover:text-ink')}>
                  {j ? j.title || j.source : 'All videos'}
                </button>
              )
            })}
          </div>
        )}
        {shown.length > 0 && (
          <button className="ml-auto text-xs text-muted hover:text-ink cursor-pointer"
            onClick={() => setPicked(pickedIds.length === shown.filter((c) => c.path).length ? new Set() : new Set(shown.filter((c) => c.path).map((c) => c.id)))}>
            {pickedIds.length && pickedIds.length === shown.filter((c) => c.path).length ? 'Clear selection' : 'Select all'}
          </button>
        )}
      </div>

      {shown.length || processing.length ? (
        <div className="grid grid-cols-[repeat(auto-fill,minmax(200px,1fr))] gap-x-5 gap-y-7">
          {processing.map((j) => <ProcessingCard key={`job-${j.id}`} job={j} />)}
          {shown.map((c) => (
            <ClipCard key={c.id} api={api} clip={c} picked={picked.has(c.id)} picking={pickedIds.length > 0}
              onPick={() => toggle(c.id)} onOpen={() => onOpen(c.id, shown.map((x) => x.id))} />
          ))}
        </div>
      ) : (
        <div className="rounded-3xl border border-dashed border-line py-20 text-center text-sm text-muted">
          {clips.length ? `No clips in "${TABS.find((t) => t.id === tab)!.label}".` : 'No clips yet. Pick this campaign on the Create screen and add videos.'}
        </div>
      )}

      {drafting && (
        <EditDraftDialog api={api} campaignId={campaignId}
          clipIds={pickedIds.filter((id) => !shown.find((c) => c.id === id)?.edit)}
          onClose={() => { setDrafting(false); setPicked(new Set()) }} />
      )}
      {posting && posting.length > 0 && (
        <PostDialog api={api} clipIds={posting} campaignId={campaignId} onClose={() => { setPosting(null); setPicked(new Set()) }} />
      )}
      {pickedIds.length > 0 && (
        <div className="sticky bottom-4 z-20 mx-auto flex w-fit items-center gap-2 cs-in rounded-full border border-line bg-panel-2 py-2 pl-5 pr-2 shadow-[0_20px_60px_rgba(0,0,0,0.6)]">
          <span className="px-1 text-sm">{pickedIds.length} selected</span>
          <Button size="sm" className="bg-good/20 text-good hover:bg-good/30" disabled={!!busy} onClick={() => bulk('approve')}>
            {busy === 'approve' ? <Loader2 size={13} className="animate-spin" /> : <Check size={13} />} Approve
          </Button>
          <Button size="sm" variant="danger" disabled={!!busy} onClick={() => bulk('reject')}>
            {busy === 'reject' ? <Loader2 size={13} className="animate-spin" /> : <X size={13} />} Reject
          </Button>
          <Button size="sm" variant="ghost" disabled={!!busy} onClick={() => bulk('reset')}><RotateCcw size={13} /> Back to review</Button>
          <Button size="sm" variant="primary" disabled={!!busy} onClick={() => bulk('export')}
            title="Copy these clips and their post texts into the export folder (edited clips are built first)">
            {busy === 'export' ? <Loader2 size={13} className="animate-spin" /> : <PackageCheck size={13} />} {busy === 'export' ? 'Exporting…' : 'Export'}
          </Button>
          <Button size="sm" disabled={!!busy || !pickedIds.some((id) => !shown.find((c) => c.id === id)?.edit)}
            onClick={() => setDrafting(true)} title="The AI stitches the best part of each ticked clip into one edit, with transitions">
            <Layers size={13} /> Make edit
          </Button>
          <Button size="sm" disabled={!!busy} onClick={() => setPosting(pickedIds.filter((id) => shown.find((c) => c.id === id)?.path))}
            title="Queue these clips on your social accounts"><Send size={13} /> Post</Button>
          <Button size="sm" variant="ghost" onClick={() => setPicked(new Set())}>Cancel</Button>
        </div>
      )}
    </div>
  )
}
