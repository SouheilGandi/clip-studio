import { useEffect, useMemo, useState } from 'react'
import { ArrowLeft, Clapperboard, Film, FolderOpen, Inbox, Layers, Loader2, Megaphone, Plus, Settings2, Trash2 } from 'lucide-react'
import { ACTIVE, Api, Campaign, Clip, Job, liveOf } from '@/lib/api'
import { LiveBadge, LiveLine } from '@/components/LiveStatus'
import { cn, fmtTime } from '@/lib/utils'
import { toast } from '@/lib/toast'
import { Skeleton } from '@/components/ui/skeleton'
import { Badge } from '@/components/ui/badge'
import { Button, Pills } from '@/components/ui/button'
import { Card, CardBody } from '@/components/ui/card'
import { Input, Select } from '@/components/ui/field'
import { CampaignSettings } from '@/views/CampaignSettings'
import { ExportButton } from '@/components/Publish'
import { EditDraftDialog } from '@/components/EditDraftDialog'
import { DeleteCampaignDialog } from '@/components/DeleteCampaignDialog'
import { ClipEditorView } from '@/views/ClipEditorView'
import { ClipGrid, GridTab } from '@/components/ClipGrid'

/** null = "No campaign" bucket */
type Place = { kind: 'home' } | { kind: 'campaign'; id: number | null } | { kind: 'clip'; campaignId: number | null; clipId: number; list: number[] }

function ScorePill({ score }: { score?: number | null }) {
  if (score == null) return null
  const tone = score >= 80 ? 'text-accent bg-accent/15' : score >= 60 ? 'text-ink bg-panel-2' : 'text-muted bg-panel-2'
  return <span className={cn('rounded-full px-2 py-0.5 font-display text-[11px] font-bold tabular-nums', tone)} title="Best AI score">{score}</span>
}

function CampaignCard({ api, campaign, jobs, tick, onOpen, onDelete }: {
  api: Api; campaign: Campaign | null; jobs: Job[]; tick: number; onOpen: () => void; onDelete?: () => void
}) {
  const [top, setTop] = useState<Clip[] | null>(null)
  const cid = campaign?.id ?? null
  useEffect(() => {
    api.campaignClips(cid).then((c) => setTop(c.filter((x) => x.path && x.status !== 'rejected').slice(0, 3))).catch(() => setTop([]))
  }, [api, cid, tick, jobs.length])
  const toReview = jobs.reduce((n, j) => n + (j.clip_counts?.ready ?? 0), 0)
  const approved = jobs.reduce((n, j) => n + (j.clip_counts?.approved ?? 0), 0)
  const clips = jobs.reduce((n, j) => n + (j.clip_counts?.total ?? 0), 0)
  const running = jobs.some((j) => ACTIVE.includes(j.status) || j.status === 'queued')
  return (
    <div role="button" tabIndex={0} onClick={onOpen} onKeyDown={(e) => e.key === 'Enter' && onOpen()}
      className="cs-in group flex cursor-pointer flex-col overflow-hidden rounded-3xl bg-panel text-left ring-1 ring-transparent transition-all duration-200 hover:-translate-y-0.5 hover:ring-ink/25">
      <div className="grid grid-cols-3 gap-1.5 p-2 pb-0">
        {top === null ? [0, 1, 2].map((i) => <Skeleton key={i} className="aspect-[9/16] rounded-xl" />)
          : [0, 1, 2].map((i) => top[i] ? (
            <div key={i} className="relative aspect-[9/16] overflow-hidden rounded-xl bg-panel-2">
              <img src={api.thumbUrl(top[i].id, top[i].updated_at)} loading="lazy" alt="" className="h-full w-full object-cover" />
              {top[i].score != null && <span className={cn('absolute left-1.5 top-1 font-display text-base font-bold tabular-nums [text-shadow:0_1px_6px_rgba(0,0,0,0.6)]', top[i].score! >= 80 ? 'text-accent' : 'text-white')}>{top[i].score}</span>}
            </div>
          ) : <div key={i} className="aspect-[9/16] rounded-xl bg-panel-2/60" />)}
      </div>
      <div className="flex flex-1 flex-col gap-3 p-5">
        <div className="flex items-start gap-3">
          <div className="grid h-10 w-10 shrink-0 place-items-center overflow-hidden rounded-xl bg-panel-2">
            {campaign?.logo_path
              ? <img src={api.logoUrl(campaign.id, campaign.updated_at)} className="h-full w-full object-contain p-1" alt="" />
              : campaign ? <Megaphone size={17} className="text-muted" /> : <Inbox size={17} className="text-muted" />}
          </div>
          <div className="min-w-0 flex-1">
            <div className="truncate font-display text-lg font-bold leading-tight">{campaign?.name ?? 'No campaign'}</div>
            <div className="line-clamp-1 text-xs text-muted">
              {campaign ? campaign.rules.summary || (campaign.rules_text ? 'Rules saved' : 'No rules yet') : 'Videos not tied to a campaign'}
            </div>
          </div>
          {onDelete && (
            <button title="Delete campaign" onClick={(e) => { e.stopPropagation(); onDelete() }}
              className="rounded-lg p-1.5 text-muted opacity-0 transition-opacity hover:bg-bad/15 hover:text-bad group-hover:opacity-100 cursor-pointer">
              <Trash2 size={15} />
            </button>
          )}
        </div>
        <div className="mt-auto flex flex-wrap items-center gap-1.5 text-[11px]">
          {toReview > 0 && <span className="rounded-full bg-accent px-2.5 py-0.5 font-semibold text-accent-ink">{toReview} to review</span>}
          {approved > 0 && <span className="rounded-full bg-good/15 px-2.5 py-0.5 font-medium text-good">{approved} approved</span>}
          <span className="text-dim">{jobs.length} video{jobs.length === 1 ? '' : 's'} · {clips} clips</span>
          {running && <span className="flex items-center gap-1 text-accent"><Loader2 size={11} className="animate-spin" /> working</span>}
        </div>
      </div>
    </div>
  )
}

function NewCampaignCard({ onCreate }: { onCreate: (name: string) => Promise<void> }) {
  const [open, setOpen] = useState(false)
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const go = async () => {
    if (!name.trim()) return
    setBusy(true)
    try { await onCreate(name.trim()); setName(''); setOpen(false) } finally { setBusy(false) }
  }
  return (
    <div className="grid min-h-[260px] place-items-center rounded-3xl border-2 border-dashed border-line p-6 transition-colors hover:border-ink/30">
      {open ? (
        <div className="w-full space-y-2">
          <div className="text-sm font-medium">New campaign</div>
          <Input autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder="Campaign name"
            onKeyDown={(e) => { if (e.key === 'Enter') go(); if (e.key === 'Escape') setOpen(false) }} />
          <div className="flex gap-2">
            <Button size="sm" variant="primary" disabled={!name.trim() || busy} onClick={go}>
              {busy ? <Loader2 size={13} className="animate-spin" /> : <Plus size={13} />} Create
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setOpen(false)}>Cancel</Button>
          </div>
          <p className="text-[11px] text-muted">Next you can paste its rules and add its logo.</p>
        </div>
      ) : (
        <button onClick={() => setOpen(true)} className="flex flex-col items-center gap-2 text-sm text-muted hover:text-ink cursor-pointer">
          <span className="grid h-12 w-12 place-items-center rounded-full bg-accent text-accent-ink"><Plus size={22} /></span>
          New campaign
        </button>
      )}
    </div>
  )
}

function ProjectRow({ api, job, campaigns, onOpen, onMove }: {
  api: Api; job: Job; campaigns: Campaign[]; onOpen: () => void; onMove: (cid: number | null) => void
}) {
  const c = job.clip_counts
  const busy = ACTIVE.includes(job.status) || job.status === 'queued'
  return (
    <Card className="rounded-2xl transition-colors hover:border-ink/25">
      <div className="flex items-center gap-4 px-5 py-3.5">
        <button onClick={onOpen} className="flex min-w-0 flex-1 items-center gap-3 text-left cursor-pointer">
          <div className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-panel-2"><Film size={16} className="text-muted" /></div>
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2">
              <span className="truncate text-sm font-medium">{job.title || job.source}</span>
              <LiveBadge job={job} />
              <ScorePill score={job.best_score} />
            </div>
            <div className="mt-0.5 flex items-center gap-2 text-[11px] text-muted">
              {busy && !liveOf(job) && <><Loader2 size={11} className="animate-spin text-accent" /><span className="text-accent">{job.message || job.status}</span></>}
              {job.status === 'failed' && <Badge tone="bad">failed</Badge>}
              {job.duration ? <span>{fmtTime(job.duration)}</span> : null}
              {c && <span>· {c.total} clips</span>}
              {c && c.ready > 0 && <span className="text-accent">· {c.ready} to review</span>}
              {c && c.approved > 0 && <span className="text-good">· {c.approved} approved</span>}
              <AiUsage usage={job.options?.ai_usage as AiUsageInfo | undefined} />
            </div>
          </div>
        </button>
        <Select className="h-9 w-44 rounded-full text-xs" value={job.campaign_id ?? ''} title="Move to another campaign"
          onChange={(e) => onMove(e.target.value === '' ? null : Number(e.target.value))}>
          <option value="">No campaign</option>
          {campaigns.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
        </Select>
        {job.workdir && <Button size="sm" variant="ghost" title="Open folder" onClick={() => window.desktop.openPath(job.workdir!)}><FolderOpen size={14} /></Button>}
      </div>
      {busy && liveOf(job) && <div className="-mt-1.5 pb-3 pl-[76px] pr-5"><LiveLine api={api} job={job} /></div>}
    </Card>
  )
}

export function MediaView({ api, jobs, campaigns, tick }: { api: Api; jobs: Job[]; campaigns: Campaign[]; tick: number }) {
  const [place, setPlace] = useState<Place>({ kind: 'home' })
  const [tab, setTab] = useState<'clips' | 'videos' | 'settings'>('clips')
  const [gridTab, setGridTab] = useState<GridTab>('review')
  const [video, setVideo] = useState<number | null>(null)
  const [clips, setClips] = useState<Clip[]>([])
  const [clipsTick, setClipsTick] = useState(0)
  const openCampaign = place.kind === 'campaign' ? place.id : place.kind === 'clip' ? place.campaignId : undefined
  const [deleting, setDeleting] = useState<Campaign | null>(null)
  const [drafting, setDrafting] = useState(false)

  const byCampaign = useMemo(() => {
    const m = new Map<number | null, Job[]>()
    for (const j of jobs) {
      const k = campaigns.some((c) => c.id === j.campaign_id) ? j.campaign_id : null
      m.set(k, [...(m.get(k) ?? []), j])
    }
    return m
  }, [jobs, campaigns])

  // the open campaign's clips, kept fresh while clips are made or reviewed
  useEffect(() => {
    if (openCampaign === undefined) return
    let stale = false
    api.campaignClips(openCampaign).then((c) => { if (!stale) setClips(c) }).catch(() => {})
    return () => { stale = true }
  }, [api, openCampaign, tick, clipsTick, jobs.length])
  useEffect(() => { setVideo(null); setGridTab('review') }, [openCampaign])

  async function create(name: string) {
    try {
      const c = await api.addCampaign(name)
      setTab('settings')
      setPlace({ kind: 'campaign', id: c.id })
    } catch (e) {
      toast.error(e)
    }
  }

  const dialog = deleting && (
    <DeleteCampaignDialog api={api} campaign={deleting} projects={(byCampaign.get(deleting.id) ?? []).length}
      onClose={() => setDeleting(null)} onDeleted={() => { setDeleting(null); setPlace({ kind: 'home' }) }} />
  )

  if (place.kind === 'clip') {
    const camp = campaigns.find((c) => c.id === place.campaignId)
    return (
      <ClipEditorView api={api} jobs={jobs} list={place.list} clipId={place.clipId} tick={tick} logoVersion={camp?.updated_at}
        onOpen={(clipId, list) => setPlace({ ...place, clipId, list })}
        onBack={() => { setTab('clips'); setPlace({ kind: 'campaign', id: place.campaignId }); setClipsTick((t) => t + 1) }} />
    )
  }

  if (place.kind === 'campaign') {
    const camp = place.id == null ? null : campaigns.find((c) => c.id === place.id) ?? null
    if (place.id != null && !camp) {
      return <p className="text-sm text-muted">Loading… <button className="underline cursor-pointer" onClick={() => setPlace({ kind: 'home' })}>back</button></p>
    }
    const projects = [...(byCampaign.get(place.id) ?? [])].sort((a, b) => b.created_at - a.created_at)
    return (
      <div className="space-y-6 pb-6">
        <div className="flex flex-wrap items-end gap-4 pt-4">
          <div className="min-w-0">
            <button onClick={() => setPlace({ kind: 'home' })} className="mb-2 flex items-center gap-1.5 text-[13px] text-dim hover:text-ink cursor-pointer">
              <ArrowLeft size={14} /> All campaigns
            </button>
            <h1 className="truncate text-4xl font-bold leading-none tracking-[-0.03em]">{camp?.name ?? 'No campaign'}</h1>
          </div>
          <div className="flex-1" />
          <Pills value={tab} onChange={setTab}
            items={(camp ? ['clips', 'videos', 'settings'] as const : ['clips', 'videos'] as const).map((t) => ({
              id: t,
              label: <>{t === 'clips' ? <Clapperboard size={14} /> : t === 'videos' ? <Film size={14} /> : <Settings2 size={14} />}
                {t === 'clips' ? `Clips ${clips.length}` : t === 'videos' ? `Videos ${projects.length}` : 'Rules & style'}</>
            }))} />
          {camp && (
            <Button variant="ghost" className="text-muted hover:text-bad" title="Delete campaign" aria-label="Delete campaign" onClick={() => setDeleting(camp)}>
              <Trash2 size={15} />
            </Button>
          )}
          <Button size="md" onClick={() => setDrafting(true)} disabled={!projects.some((j) => j.status === 'done')}
            title="The AI stitches moments from several videos of this campaign into one edit">
            <Layers size={15} /> New edit
          </Button>
          <ExportButton api={api} campaignId={camp?.id ?? null} size="md" primary />
        </div>
        {drafting && <EditDraftDialog api={api} campaignId={camp?.id ?? null} onClose={() => setDrafting(false)} />}
        {camp && tab === 'settings' ? (
          <CampaignSettings key={camp.id} api={api} campaign={camp} onDelete={() => setDeleting(camp)} />
        ) : tab === 'clips' ? (
          <ClipGrid api={api} clips={clips} jobs={projects} campaignId={camp?.id ?? null}
            tab={gridTab} onTab={setGridTab} video={video} onVideo={setVideo}
            onOpen={(clipId, list) => setPlace({ kind: 'clip', campaignId: camp?.id ?? null, clipId, list })}
            onChanged={() => setClipsTick((t) => t + 1)} />
        ) : projects.length ? (
          <div className="space-y-2">
            {projects.map((j) => (
              <ProjectRow key={j.id} api={api} job={j} campaigns={campaigns}
                onOpen={() => { setVideo(j.id); setTab('clips') }}
                onMove={(cid) => api.moveJob(j.id, cid).then(() => toast('Video moved')).catch(toast.error)} />
            ))}
          </div>
        ) : (
          <Card><CardBody className="py-12 text-center text-sm text-muted">
            No projects yet. Pick this campaign on the Create screen and add videos.
          </CardBody></Card>
        )}
        {dialog}
      </div>
    )
  }

  const unassigned = byCampaign.get(null) ?? []
  return (
    <div className="space-y-5 pb-6">
      <div className="pt-4">
        <h1 className="text-4xl font-bold leading-none tracking-[-0.03em]">Campaigns</h1>
        <p className="mt-2 text-sm text-muted">Open a campaign to review its clips, best first.</p>
      </div>
      <div className="grid grid-cols-[repeat(auto-fill,minmax(280px,1fr))] gap-5">
        {campaigns.map((c) => (
          <CampaignCard key={c.id} api={api} campaign={c} jobs={byCampaign.get(c.id) ?? []} tick={tick}
            onOpen={() => { setTab('clips'); setPlace({ kind: 'campaign', id: c.id }) }}
            onDelete={() => setDeleting(c)} />
        ))}
        {(unassigned.length > 0 || campaigns.length === 0) && (
          <CampaignCard api={api} campaign={null} jobs={unassigned} tick={tick} onOpen={() => { setTab('clips'); setPlace({ kind: 'campaign', id: null }) }} />
        )}
        <NewCampaignCard onCreate={create} />
      </div>
      {dialog}
    </div>
  )
}

interface AiUsageInfo { calls: number; tokens: number; cost: number; models?: Record<string, number> }

/** What AI picking of this video used (added up over "pick more"), to keep an eye on the plan limit. */
function AiUsage({ usage }: { usage?: AiUsageInfo }) {
  if (!usage || !usage.calls) return null
  const k = usage.tokens >= 1000 ? `${Math.round(usage.tokens / 1000)}k` : String(usage.tokens)
  const models = Object.keys(usage.models ?? {}).map((m) => m.replace(/^claude-/, '')).join(', ')
  return (
    <span title={`${usage.calls} AI calls${models ? ` (${models})` : ''} · about $${usage.cost.toFixed(2)} at API prices, which is what plan limits follow`}>
      · AI {k} tokens
    </span>
  )
}
