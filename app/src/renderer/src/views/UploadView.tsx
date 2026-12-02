import { useEffect, useState } from 'react'
import {
  ChevronDown, ChevronRight, FolderOpen, Link2, ListPlus, Loader2, RotateCcw, Square, Trash2, UploadCloud
} from 'lucide-react'
import { ACTIVE, Api, byScore, Campaign, Clip, Job, JobStatus } from '@/lib/api'
import { cn, fmtTime } from '@/lib/utils'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardBody, CardHeader, CardTitle } from '@/components/ui/card'
import { Input, Label, Select, Textarea } from '@/components/ui/field'
import { Progress } from '@/components/ui/progress'

const STATUS: Record<JobStatus, { label: string; tone: 'neutral' | 'accent' | 'good' | 'warn' | 'bad' }> = {
  queued: { label: 'Queued', tone: 'neutral' },
  downloading: { label: 'Downloading', tone: 'accent' },
  transcribing: { label: 'Transcribing', tone: 'accent' },
  picking: { label: 'AI picking', tone: 'accent' },
  rendering: { label: 'Rendering', tone: 'accent' },
  done: { label: 'Ready', tone: 'good' },
  failed: { label: 'Failed', tone: 'bad' },
  cancelled: { label: 'Cancelled', tone: 'warn' }
}

const STEPS: JobStatus[] = ['downloading', 'transcribing', 'picking', 'rendering']

const VIDEO_EXT = /\.(mp4|mov|mkv|webm|m4v|avi|flv|ts)$/i
const NEW_CAMPAIGN = '__new__'

function AddVideos({ api, campaigns, defaults }: { api: Api; campaigns: Campaign[]; defaults: { picks: number; mode: string } }) {
  const [text, setText] = useState('')
  const [campaignId, setCampaignId] = useState<string>(() => localStorage.getItem('upload.campaign') ?? '')
  const [newName, setNewName] = useState('')
  const [mode, setMode] = useState(defaults.mode)
  const [picks, setPicks] = useState<number | ''>('')
  const [language, setLanguage] = useState('')
  const [busy, setBusy] = useState(false)
  const [drag, setDrag] = useState(false)
  const [err, setErr] = useState<string | null>(null)

  const campaign = campaigns.find((c) => String(c.id) === campaignId) ?? null
  // forget a campaign that was deleted
  useEffect(() => {
    if (campaignId && campaignId !== NEW_CAMPAIGN && campaigns.length && !campaign) setCampaignId('')
  }, [campaigns, campaign, campaignId])
  useEffect(() => {
    try { localStorage.setItem('upload.campaign', campaignId === NEW_CAMPAIGN ? '' : campaignId) } catch { /* private mode */ }
  }, [campaignId])
  useEffect(() => { setMode(defaults.mode) }, [defaults.mode])

  const picksDefault = campaign?.rules.num_picks ?? defaults.picks
  const sources = text.split('\n').map((s) => s.trim()).filter(Boolean)

  async function submit() {
    setBusy(true)
    setErr(null)
    try {
      let cid: number | null = campaign?.id ?? null
      if (campaignId === NEW_CAMPAIGN) {
        if (!newName.trim()) throw new Error('Name the new campaign first')
        const c = await api.addCampaign(newName.trim())
        cid = c.id
        setCampaignId(String(c.id))
        setNewName('')
      }
      // only what you change here is fixed on the video; the rest follows the campaign / settings
      const options: Record<string, unknown> = { render: { mode } }
      if (picks !== '') options.num_picks = picks
      if (language) options.language = language
      await api.addJobs(sources, options, cid)
      setText('')
      setPicks('')
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  const addPaths = (paths: string[]) => paths.length && setText((t) => [t.trim(), ...paths].filter(Boolean).join('\n'))

  async function addFiles() {
    addPaths(await window.desktop.pickFiles('video'))
  }

  function onDrop(e: React.DragEvent) {
    e.preventDefault()
    setDrag(false)
    const files = Array.from(e.dataTransfer.files)
    const paths = files.filter((f) => VIDEO_EXT.test(f.name)).map((f) => window.desktop.pathForFile(f)).filter(Boolean)
    const links = e.dataTransfer.getData('text/uri-list') || (!files.length ? e.dataTransfer.getData('text/plain') : '')
    if (links) paths.push(...links.split(/\s+/).filter((l) => /^https?:\/\//.test(l)))
    if (!paths.length && files.length) setErr('Drop video files (mp4, mov, mkv, webm…)')
    else addPaths(paths)
  }

  return (
    <Card className={cn('transition-colors', drag && 'border-accent ring-2 ring-accent/30')}
      onDragOver={(e) => { e.preventDefault(); setDrag(true) }}
      onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setDrag(false) }}
      onDrop={onDrop}>
      <CardHeader className="flex items-center justify-between">
        <CardTitle className="flex items-center gap-2"><UploadCloud size={16} /> Upload videos</CardTitle>
        <span className="text-xs text-muted">YouTube, Kick, Twitch, TikTok, Instagram, X… or files from your PC</span>
      </CardHeader>
      <CardBody className="space-y-4">
        <div className="grid grid-cols-[1fr_auto] gap-3 items-end">
          <div>
            <Label hint={campaign?.rules.summary || (campaign ? 'Rules not read yet: open the campaign in Media' : 'Clips follow your Settings only')}>Campaign</Label>
            <Select value={campaignId} onChange={(e) => setCampaignId(e.target.value)}>
              <option value="">No campaign</option>
              {campaigns.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
              <option value={NEW_CAMPAIGN}>+ New campaign…</option>
            </Select>
          </div>
          {campaign?.logo_path && <img src={api.logoUrl(campaign.id, campaign.updated_at)} className="h-10 max-w-24 rounded object-contain bg-panel-2 p-1" alt="" />}
        </div>
        {campaignId === NEW_CAMPAIGN && (
          <Input autoFocus value={newName} onChange={(e) => setNewName(e.target.value)} placeholder="Campaign name (add rules and logo later in Media)" />
        )}
        <div className="relative">
          <Textarea
            rows={4}
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder={'Paste links, one per line, or drop video files here\nhttps://www.youtube.com/watch?v=...\nhttps://kick.com/.../videos/...\nhttps://www.twitch.tv/videos/...'}
            onKeyDown={(e) => e.key === 'Enter' && (e.ctrlKey || e.metaKey) && sources.length && submit()}
          />
          {drag && <div className="pointer-events-none absolute inset-0 grid place-items-center rounded-lg bg-accent/10 text-sm font-medium text-accent">Drop to add</div>}
        </div>
        <div className="grid grid-cols-[1fr_1fr_1fr_auto_auto] gap-3 items-end">
          <div>
            <Label>Crop</Label>
            <Select value={mode} onChange={(e) => setMode(e.target.value)}>
              <option value="face">Face follow</option>
              <option value="blur">Blur background</option>
              <option value="center">Center crop</option>
            </Select>
          </div>
          <div>
            <Label>Clips per video</Label>
            <Input type="number" min={1} max={20} value={picks} placeholder={`${picksDefault}`}
              onChange={(e) => setPicks(e.target.value === '' ? '' : Math.max(1, Number(e.target.value) || 1))} />
          </div>
          <div>
            <Label>Language</Label>
            <Select value={language} onChange={(e) => setLanguage(e.target.value)}>
              <option value="">{campaign?.rules.language ? `Campaign (${campaign.rules.language})` : 'Settings default'}</option>
              <option value="en">English</option>
              <option value="fr">French</option>
              <option value="ar">Arabic</option>
              <option value="es">Spanish</option>
            </Select>
          </div>
          <Button onClick={addFiles}><FolderOpen size={16} /> Browse</Button>
          <Button variant="primary" disabled={!sources.length || busy} onClick={submit}>
            {busy ? <Loader2 size={16} className="animate-spin" /> : <ListPlus size={16} />}
            Queue {sources.length > 1 ? `${sources.length} videos` : 'video'}
          </Button>
        </div>
        {err && <p className="text-xs text-bad">{err}</p>}
      </CardBody>
    </Card>
  )
}

function ClipList({ api, job, tick }: { api: Api; job: Job; tick: number }) {
  const [clips, setClips] = useState<Clip[]>([])
  useEffect(() => {
    api.job(job.id).then((j) => setClips([...j.clips].sort(byScore))).catch(() => setClips([]))
  }, [api, job.id, job.status, tick])
  if (!clips.length) return <p className="px-5 pb-4 text-xs text-muted">No clips yet.</p>
  return (
    <div className="px-5 pb-4 grid gap-1.5">
      {clips.map((c) => (
        <div key={c.id} className="flex items-center gap-3 rounded-lg bg-panel-2 px-3 py-2 text-sm">
          <span className="w-8 text-xs tabular-nums text-muted" title="AI score">{c.score ?? '–'}</span>
          <span className="flex-1 truncate">{c.title || 'Untitled clip'}</span>
          <span className="text-xs text-muted tabular-nums">
            {fmtTime(c.start)} – {fmtTime(c.end)} · {Math.round(c.end - c.start)}s
          </span>
          {c.status === 'ready' && <Badge tone="good">ready</Badge>}
          {c.status === 'rendering' && <Badge tone="accent">rendering</Badge>}
          {c.status === 'pending' && <Badge>pending</Badge>}
          {c.status === 'failed' && <Badge tone="bad" className="normal-case" >{c.error?.slice(0, 40) ?? 'failed'}</Badge>}
        </div>
      ))}
      <p className="text-[11px] text-muted pt-1">Review and edit these clips in Media.</p>
    </div>
  )
}

function JobRow({ api, job, tick, campaign }: { api: Api; job: Job; tick: number; campaign?: Campaign }) {
  const [open, setOpen] = useState(false)
  const st = STATUS[job.status]
  const active = ACTIVE.includes(job.status)
  const stepIdx = STEPS.indexOf(job.status)
  const counts = job.clip_counts

  return (
    <Card className={cn(active && 'border-accent/40')}>
      <div className="flex items-center gap-4 px-5 py-4">
        <button onClick={() => setOpen(!open)} className="text-muted hover:text-ink cursor-pointer">
          {open ? <ChevronDown size={18} /> : <ChevronRight size={18} />}
        </button>
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <span className="truncate font-medium">{job.title || job.source}</span>
            <Badge tone={st.tone}>{st.label}</Badge>
            {campaign && <Badge tone="accent" className="normal-case">{campaign.name}</Badge>}
            {job.provider && <Badge>{job.provider}</Badge>}
          </div>
          <div className="mt-1 flex items-center gap-2 text-xs text-muted">
            <Link2 size={12} />
            <span className="truncate">{job.source}</span>
            {job.duration ? <span>· {fmtTime(job.duration)}</span> : null}
            {counts && counts.total > 0 && <span>· {counts.ready + counts.approved}/{counts.total} clips</span>}
          </div>
          {active && (
            <div className="mt-3">
              <div className="mb-1.5 flex gap-1">
                {STEPS.map((s, i) => (
                  <div key={s} className={cn('h-1 flex-1 rounded-full', i < stepIdx ? 'bg-accent' : i === stepIdx ? 'bg-accent/50' : 'bg-panel-2')} />
                ))}
              </div>
              <Progress value={job.progress} indeterminate={job.status === 'picking'} />
              <div className="mt-1 text-xs text-muted">{job.message}</div>
            </div>
          )}
          {job.status === 'failed' && job.error && (
            <p className="mt-2 rounded-md bg-bad/10 px-3 py-2 text-xs text-bad whitespace-pre-wrap">{job.error}</p>
          )}
          {job.status === 'done' && <div className="mt-1 text-xs text-good">{job.message}</div>}
        </div>
        <div className="flex items-center gap-1">
          {job.workdir && (
            <Button size="sm" variant="ghost" title="Open folder" onClick={() => window.desktop.openPath(job.workdir!)}>
              <FolderOpen size={15} />
            </Button>
          )}
          {(active || job.status === 'queued') && (
            <Button size="sm" variant="ghost" title="Cancel" onClick={() => api.cancel(job.id)}><Square size={14} /></Button>
          )}
          {['failed', 'cancelled', 'done'].includes(job.status) && (
            <Button size="sm" variant="ghost" title="Run again (keeps the transcript)" onClick={() => api.retry(job.id)}>
              <RotateCcw size={15} />
            </Button>
          )}
          {['failed', 'cancelled', 'done'].includes(job.status) && (
            <Button size="sm" variant="danger" title="Remove from list (files stay on disk)" onClick={() => api.remove(job.id)}>
              <Trash2 size={15} />
            </Button>
          )}
        </div>
      </div>
      {open && <ClipList api={api} job={job} tick={tick} />}
    </Card>
  )
}

export function UploadView({ api, jobs, campaigns, tick, defaults }: {
  api: Api; jobs: Job[]; campaigns: Campaign[]; tick: number; defaults: { picks: number; mode: string }
}) {
  const running = jobs.filter((j) => ACTIVE.includes(j.status)).length
  const queued = jobs.filter((j) => j.status === 'queued').length
  return (
    <div className="space-y-5">
      <AddVideos api={api} campaigns={campaigns} defaults={defaults} />
      <div className="flex items-center justify-between">
        <h2 className="text-sm font-semibold">Queue</h2>
        <span className="text-xs text-muted">{running} running · {queued} waiting · {jobs.length} total</span>
      </div>
      {jobs.length === 0 ? (
        <Card><CardBody className="text-center text-sm text-muted py-12">Paste links or drop videos above, then walk away. Progress shows here, finished clips land in Media.</CardBody></Card>
      ) : (
        <div className="space-y-3">{jobs.map((j) => <JobRow key={j.id} api={api} job={j} tick={tick} campaign={campaigns.find((c) => c.id === j.campaign_id)} />)}</div>
      )}
    </div>
  )
}
