import { useMemo, useState } from 'react'
import { ArrowLeft, ChevronRight, Film, FolderOpen, Inbox, Loader2, Megaphone, Plus, Settings2, Trash2 } from 'lucide-react'
import { ACTIVE, Api, Campaign, Job } from '@/lib/api'
import { cn, fmtTime } from '@/lib/utils'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardBody } from '@/components/ui/card'
import { Input, Select } from '@/components/ui/field'
import { CampaignSettings } from '@/views/CampaignSettings'
import { ExportButton } from '@/components/Publish'
import { DeleteCampaignDialog } from '@/components/DeleteCampaignDialog'
import { ReviewView } from '@/views/ReviewView'

/** null = "No campaign" bucket */
type Place = { kind: 'home' } | { kind: 'campaign'; id: number | null } | { kind: 'project'; jobId: number }

function ScorePill({ score }: { score?: number | null }) {
  if (score == null) return null
  const tone = score >= 80 ? 'text-good bg-good/15' : score >= 60 ? 'text-accent bg-accent/15' : 'text-muted bg-panel-2'
  return <span className={cn('rounded-md px-1.5 py-0.5 text-[11px] font-semibold tabular-nums', tone)} title="Best AI score">{score}</span>
}

function CampaignCard({ api, campaign, jobs, onOpen, onDelete }: {
  api: Api; campaign: Campaign | null; jobs: Job[]; onOpen: () => void; onDelete?: () => void
}) {
  const clips = jobs.reduce((n, j) => n + (j.clip_counts?.total ?? 0), 0)
  const toReview = jobs.reduce((n, j) => n + (j.clip_counts?.ready ?? 0), 0)
  const running = jobs.some((j) => ACTIVE.includes(j.status) || j.status === 'queued')
  return (
    <button onClick={onOpen} className="group text-left cursor-pointer">
      <Card className="h-full transition-colors group-hover:border-ink/30">
        <CardBody className="flex h-full flex-col gap-3">
          <div className="flex items-start gap-3">
            <div className="grid h-11 w-11 shrink-0 place-items-center overflow-hidden rounded-lg bg-panel-2">
              {campaign?.logo_path
                ? <img src={api.logoUrl(campaign.id, campaign.updated_at)} className="h-full w-full object-contain p-1" alt="" />
                : campaign ? <Megaphone size={18} className="text-muted" /> : <Inbox size={18} className="text-muted" />}
            </div>
            <div className="min-w-0 flex-1">
              <div className="truncate font-medium">{campaign?.name ?? 'No campaign'}</div>
              <div className="line-clamp-2 text-xs text-muted">
                {campaign ? campaign.rules.summary || (campaign.rules_text ? 'Rules saved' : 'No rules yet') : 'Videos not tied to a campaign'}
              </div>
            </div>
            {onDelete && (
              <span role="button" title="Delete campaign" onClick={(e) => { e.stopPropagation(); onDelete() }}
                className="rounded-md p-1 text-muted opacity-0 transition-opacity hover:bg-bad/15 hover:text-bad group-hover:opacity-100">
                <Trash2 size={15} />
              </span>
            )}
            <ChevronRight size={16} className="mt-1 text-muted group-hover:text-ink" />
          </div>
          <div className="mt-auto flex flex-wrap items-center gap-2 text-[11px] text-muted">
            <span>{jobs.length} project{jobs.length === 1 ? '' : 's'}</span>
            <span>· {clips} clips</span>
            {toReview > 0 && <span className="text-accent">· {toReview} to review</span>}
            {running && <Loader2 size={11} className="animate-spin text-accent" />}
          </div>
        </CardBody>
      </Card>
    </button>
  )
}

function ProjectRow({ job, campaigns, onOpen, onMove }: {
  job: Job; campaigns: Campaign[]; onOpen: () => void; onMove: (cid: number | null) => void
}) {
  const c = job.clip_counts
  const busy = ACTIVE.includes(job.status) || job.status === 'queued'
  return (
    <Card className="transition-colors hover:border-ink/30">
      <div className="flex items-center gap-4 px-4 py-3">
        <button onClick={onOpen} className="flex min-w-0 flex-1 items-center gap-3 text-left cursor-pointer">
          <div className="grid h-10 w-10 shrink-0 place-items-center rounded-lg bg-panel-2"><Film size={16} className="text-muted" /></div>
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2">
              <span className="truncate text-sm font-medium">{job.title || job.source}</span>
              <ScorePill score={job.best_score} />
            </div>
            <div className="mt-0.5 flex items-center gap-2 text-[11px] text-muted">
              {busy && <><Loader2 size={11} className="animate-spin text-accent" /><span className="text-accent">{job.message || job.status}</span></>}
              {job.status === 'failed' && <Badge tone="bad">failed</Badge>}
              {job.duration ? <span>{fmtTime(job.duration)}</span> : null}
              {c && <span>· {c.total} clips</span>}
              {c && c.ready > 0 && <span className="text-accent">· {c.ready} to review</span>}
              {c && c.approved > 0 && <span className="text-good">· {c.approved} approved</span>}
            </div>
          </div>
        </button>
        <Select className="h-8 w-44 text-xs" value={job.campaign_id ?? ''} title="Move to another campaign"
          onChange={(e) => onMove(e.target.value === '' ? null : Number(e.target.value))}>
          <option value="">No campaign</option>
          {campaigns.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
        </Select>
        {job.workdir && <Button size="sm" variant="ghost" title="Open folder" onClick={() => window.desktop.openPath(job.workdir!)}><FolderOpen size={14} /></Button>}
      </div>
    </Card>
  )
}

export function MediaView({ api, jobs, campaigns, tick }: { api: Api; jobs: Job[]; campaigns: Campaign[]; tick: number }) {
  const [place, setPlace] = useState<Place>({ kind: 'home' })
  const [newName, setNewName] = useState('')
  const [tab, setTab] = useState<'projects' | 'settings'>('projects')
  const [err, setErr] = useState<string | null>(null)
  const [deleting, setDeleting] = useState<Campaign | null>(null)

  const byCampaign = useMemo(() => {
    const m = new Map<number | null, Job[]>()
    for (const j of jobs) {
      const k = campaigns.some((c) => c.id === j.campaign_id) ? j.campaign_id : null
      m.set(k, [...(m.get(k) ?? []), j])
    }
    return m
  }, [jobs, campaigns])

  async function create() {
    setErr(null)
    try {
      const c = await api.addCampaign(newName.trim())
      setNewName('')
      setTab('settings')
      setPlace({ kind: 'campaign', id: c.id })
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    }
  }

  const dialog = deleting && (
    <DeleteCampaignDialog api={api} campaign={deleting} projects={(byCampaign.get(deleting.id) ?? []).length}
      onClose={() => setDeleting(null)} onDeleted={() => { setDeleting(null); setPlace({ kind: 'home' }) }} />
  )

  if (place.kind === 'project') {
    const job = jobs.find((j) => j.id === place.jobId)
    const back = { kind: 'campaign' as const, id: job && campaigns.some((c) => c.id === job.campaign_id) ? job.campaign_id : null }
    const camp = campaigns.find((c) => c.id === back.id)
    return (
      <div className="space-y-4">
        <button onClick={() => { setTab('projects'); setPlace(back) }} className="flex items-center gap-1.5 text-sm text-muted hover:text-ink cursor-pointer">
          <ArrowLeft size={15} /> {camp?.name ?? 'No campaign'}
        </button>
        {job ? <ReviewView api={api} jobs={jobs} tick={tick} jobId={job.id} />
          : <p className="text-sm text-muted">This project was removed.</p>}
      </div>
    )
  }

  if (place.kind === 'campaign') {
    const camp = place.id == null ? null : campaigns.find((c) => c.id === place.id) ?? null
    if (place.id != null && !camp) {
      return <p className="text-sm text-muted">Loading… <button className="underline cursor-pointer" onClick={() => setPlace({ kind: 'home' })}>back</button></p>
    }
    const projects = [...(byCampaign.get(place.id) ?? [])].sort((a, b) => b.created_at - a.created_at)
    return (
      <div className="space-y-4 pb-6">
        <div className="flex items-center gap-3">
          <button onClick={() => setPlace({ kind: 'home' })} className="flex items-center gap-1.5 text-sm text-muted hover:text-ink cursor-pointer">
            <ArrowLeft size={15} /> All campaigns
          </button>
          <span className="text-muted">/</span>
          <span className="font-medium">{camp?.name ?? 'No campaign'}</span>
          <div className="ml-auto"><ExportButton api={api} campaignId={camp?.id ?? null} /></div>
          {camp && (
            <Button size="sm" variant="ghost" className="text-muted hover:text-bad" title="Delete campaign" onClick={() => setDeleting(camp)}>
              <Trash2 size={14} /> Delete
            </Button>
          )}
          {camp && (
            <div className="flex rounded-lg border border-line p-0.5 text-sm">
              {(['projects', 'settings'] as const).map((t) => (
                <button key={t} onClick={() => setTab(t)}
                  className={cn('flex items-center gap-1.5 rounded-md px-3 py-1 cursor-pointer', tab === t ? 'bg-panel-2 text-ink' : 'text-muted hover:text-ink')}>
                  {t === 'projects' ? <Film size={14} /> : <Settings2 size={14} />}
                  {t === 'projects' ? `Projects (${projects.length})` : 'Rules & logo'}
                </button>
              ))}
            </div>
          )}
        </div>
        {camp && tab === 'settings' ? (
          <CampaignSettings key={camp.id} api={api} campaign={camp} onDelete={() => setDeleting(camp)} />
        ) : projects.length ? (
          <div className="space-y-2">
            {projects.map((j) => (
              <ProjectRow key={j.id} job={j} campaigns={campaigns}
                onOpen={() => setPlace({ kind: 'project', jobId: j.id })}
                onMove={(cid) => api.moveJob(j.id, cid).catch((e) => setErr(String(e)))} />
            ))}
          </div>
        ) : (
          <Card><CardBody className="py-12 text-center text-sm text-muted">
            No projects yet. Pick this campaign on the Upload screen and add videos.
          </CardBody></Card>
        )}
        {err && <p className="text-xs text-bad">{err}</p>}
        {dialog}
      </div>
    )
  }

  const unassigned = byCampaign.get(null) ?? []
  return (
    <div className="space-y-5 pb-6">
      <div className="flex gap-2">
        <Input value={newName} onChange={(e) => setNewName(e.target.value)} placeholder="New campaign name"
          onKeyDown={(e) => e.key === 'Enter' && newName.trim() && create()} className="max-w-sm" />
        <Button variant="primary" disabled={!newName.trim()} onClick={create}><Plus size={16} /> New campaign</Button>
      </div>
      {err && <p className="text-xs text-bad">{err}</p>}
      <div className="grid grid-cols-[repeat(auto-fill,minmax(260px,1fr))] gap-3">
        {campaigns.map((c) => (
          <CampaignCard key={c.id} api={api} campaign={c} jobs={byCampaign.get(c.id) ?? []}
            onOpen={() => { setTab('projects'); setPlace({ kind: 'campaign', id: c.id }) }}
            onDelete={() => setDeleting(c)} />
        ))}
        {(unassigned.length > 0 || campaigns.length === 0) && (
          <CampaignCard api={api} campaign={null} jobs={unassigned} onOpen={() => setPlace({ kind: 'campaign', id: null })} />
        )}
      </div>
      {dialog}
    </div>
  )
}
