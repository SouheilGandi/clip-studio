import { useEffect, useState } from 'react'
import {
  ChevronDown, ChevronRight, Film, FolderOpen, Link2, ListPlus, Loader2, Plus, RotateCcw, SlidersHorizontal, Square, Trash2
} from 'lucide-react'
import { ACTIVE, Api, byScore, Campaign, Clip, Job, JobStatus, liveOf } from '@/lib/api'
import { LiveBadge, LiveLine } from '@/components/LiveStatus'
import { cn, fmtTime } from '@/lib/utils'
import { toast } from '@/lib/toast'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Input, Label, Select } from '@/components/ui/field'
import { Progress } from '@/components/ui/progress'

const STATUS: Record<JobStatus, { label: string; tone: 'neutral' | 'accent' | 'good' | 'warn' | 'bad' }> = {
  queued: { label: 'Queued', tone: 'neutral' },
  waiting: { label: 'Waiting for live', tone: 'neutral' },
  live: { label: 'Live', tone: 'bad' },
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
  const [edits, setEdits] = useState<string>('auto') // AI decides (maybe none), or 0-3
  const [language, setLanguage] = useState('')
  const [busy, setBusy] = useState(false)
  const [drag, setDrag] = useState(false)
  const [options, setOptions] = useState(false)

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
      const opts: Record<string, unknown> = { render: { mode } }
      if (picks !== '') opts.num_picks = picks
      opts.num_edits = edits === 'auto' ? 'auto' : Number(edits)
      if (language) opts.language = language
      await api.addJobs(sources, opts, cid)
      toast(`${sources.length} video${sources.length === 1 ? '' : 's'} added. Clips appear in Campaigns when ready.`)
      setText('')
      setPicks('')
    } catch (e) {
      toast.error(e)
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
    if (!paths.length && files.length) toast('Drop video files (mp4, mov, mkv, webm…)', { tone: 'bad' })
    else addPaths(paths)
  }

  const chip = (active: boolean) => cn('flex h-9 items-center gap-1.5 rounded-full px-4 text-[13px] cursor-pointer transition-colors',
    active ? 'bg-ink font-semibold text-bg' : 'border border-line text-muted hover:border-ink/25 hover:text-ink')

  return (
    <section className="flex flex-col items-center pb-4 pt-12">
      <h1 className="text-center text-5xl font-bold leading-none tracking-[-0.035em]">Drop a video. Get the moments.</h1>
      <p className="mt-4 text-center text-base text-muted">YouTube, Twitch, Kick, TikTok, X, any link, or video files from your computer. Paste a Twitch or Kick channel (kick.com/name) to clip a live while it streams.</p>

      {/* the box: paste links, drop files, go */}
      <div className={cn('mt-9 w-full max-w-3xl rounded-[32px] border bg-panel p-2.5 transition-colors',
        drag ? 'border-accent bg-accent/[0.06]' : 'border-line focus-within:border-ink/25')}
        onDragOver={(e) => { e.preventDefault(); setDrag(true) }}
        onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setDrag(false) }}
        onDrop={onDrop}>
        <div className="flex items-start gap-2">
          <textarea rows={text ? Math.min(6, sources.length + 1) : 1} value={text} onChange={(e) => setText(e.target.value)}
            aria-label="Video links"
            className="min-h-14 flex-1 resize-none bg-transparent px-5 py-4 text-[17px] leading-6 text-ink outline-none placeholder:text-dim"
            placeholder={drag ? 'Drop to add' : 'Paste a link, or drop videos here'}
            onKeyDown={(e) => e.key === 'Enter' && !e.shiftKey && sources.length && (e.preventDefault(), submit())} />
          <Button variant="primary" size="lg" className="h-14 px-7" disabled={!sources.length || busy} onClick={submit}>
            {busy ? <Loader2 size={17} className="animate-spin" /> : <ListPlus size={17} />}
            Make clips{sources.length > 1 ? ` (${sources.length})` : ''}
          </Button>
        </div>
        <div className="flex items-center gap-1 px-2 pb-0.5 pt-1">
          <Button size="sm" variant="ghost" onClick={addFiles}><FolderOpen size={14} /> Browse files</Button>
          <Button size="sm" variant="ghost" onClick={() => setOptions(!options)} aria-expanded={options}>
            <SlidersHorizontal size={14} /> {modeLabel(mode)} · {picks || picksDefault} clips · {editsLabel(edits)} {options ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
          </Button>
          {sources.length > 1 && <span className="ml-auto pr-3 text-[11px] text-dim">One per line · Shift+Enter for a new line</span>}
        </div>
        {options && (
          <div className="cs-in mx-2 mb-2 mt-1 grid grid-cols-4 gap-3 rounded-3xl bg-bg/50 p-4">
            <div>
              <Label>Crop</Label>
              <Select value={mode} onChange={(e) => setMode(e.target.value)}>
                <option value="auto">Auto (best layout per shot)</option>
                <option value="face">Face follow</option>
                <option value="center">Center crop</option>
                <option value="blur">Fit (blur background)</option>
                <option value="split">Split screen (webcam on top)</option>
                <option value="pip">Picture in picture</option>
                <option value="duo">Two speakers</option>
                <option value="action">Gameplay focus</option>
              </Select>
            </div>
            <div>
              <Label>Clips per video</Label>
              <Input type="number" min={1} max={20} value={picks} placeholder={`${picksDefault}`}
                onChange={(e) => setPicks(e.target.value === '' ? '' : Math.max(1, Number(e.target.value) || 1))} />
            </div>
            <div>
              <Label>Edits per video</Label>
              <Select value={edits} onChange={(e) => setEdits(e.target.value)}
                title="Edits stitch 2-6 moments of the video together with transitions (compilations and story recuts)">
                <option value="auto">AI decides</option>
                <option value="0">None</option>
                <option value="1">1</option>
                <option value="2">2</option>
                <option value="3">3</option>
              </Select>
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
          </div>
        )}
      </div>

      {/* campaign */}
      <div className="mt-5 flex max-w-4xl flex-wrap items-center justify-center gap-2">
        <span className="mr-1 text-[13px] text-dim">For</span>
        {campaigns.map((c) => (
          <button key={c.id} className={chip(campaignId === String(c.id))} onClick={() => setCampaignId(String(c.id))}>
            {c.logo_path && <img src={api.logoUrl(c.id, c.updated_at)} className="h-4 w-4 rounded object-contain" alt="" />}
            {c.name}
          </button>
        ))}
        <button className={chip(campaignId === '')} onClick={() => setCampaignId('')}>No campaign</button>
        <button className={chip(campaignId === NEW_CAMPAIGN)} onClick={() => setCampaignId(NEW_CAMPAIGN)}><Plus size={13} /> New campaign</button>
        {campaignId === NEW_CAMPAIGN && (
          <Input autoFocus value={newName} onChange={(e) => setNewName(e.target.value)} placeholder="New campaign name" className="h-9 w-56 rounded-full text-[13px]" />
        )}
      </div>
      {campaign && (
        <p className="mt-3 max-w-2xl text-center text-xs text-dim">{campaign.rules.summary || 'Rules not read yet: open the campaign in Campaigns to add them.'}</p>
      )}
    </section>
  )
}

const editsLabel = (e: string) => (e === 'auto' ? 'AI edits' : e === '0' ? 'no edits' : `${e} edit${e === '1' ? '' : 's'}`)

const modeLabel = (m: string) => ({ auto: 'Auto layout', face: 'Face follow', blur: 'Fit', center: 'Center crop', split: 'Split screen', pip: 'Picture in picture', duo: 'Two speakers', action: 'Gameplay focus' }[m] ?? m)

/** A readable name for a video: its title, else the file name or the site + path of the link. */
function niceName(job: Job) {
  if (job.title) return job.title
  const src = job.source
  if (/^https?:\/\//.test(src)) {
    try { const u = new URL(src); return u.hostname.replace(/^www\./, '') + u.pathname.slice(0, 40) } catch { return src }
  }
  return src.split(/[\\/]/).pop() || src
}

function sourceLabel(job: Job) {
  if (/^https?:\/\//.test(job.source)) {
    try { return new URL(job.source).hostname.replace(/^www\./, '') } catch { return 'link' }
  }
  return 'file from your PC'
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
        <div key={c.id} className="flex items-center gap-3 rounded-2xl bg-panel-2 px-4 py-2.5 text-sm">
          <span className="w-8 font-display text-sm font-bold tabular-nums text-accent" title="AI score">{c.score ?? '–'}</span>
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
      <p className="text-[11px] text-muted pt-1">Review and edit these clips in Campaigns.</p>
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
    <Card className={cn('cs-in', active && 'border-accent/30')}>
      <div className="flex items-center gap-4 px-5 py-4">
        <button onClick={() => setOpen(!open)} className="text-muted hover:text-ink cursor-pointer">
          {open ? <ChevronDown size={18} /> : <ChevronRight size={18} />}
        </button>
        <div className="h-[72px] w-[41px] shrink-0 overflow-hidden rounded-lg bg-panel-2">
          {job.best_clip_id
            ? <img src={api.thumbUrl(job.best_clip_id)} className="h-full w-full object-cover" alt="" loading="lazy" />
            : <div className="grid h-full place-items-center">{active ? <Loader2 size={13} className="animate-spin text-accent" /> : <Film size={13} className="text-muted" />}</div>}
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <span className="truncate text-[15px] font-semibold" title={job.source}>{niceName(job)}</span>
            {liveOf(job) && active ? <LiveBadge job={job} /> : <Badge tone={st.tone}>{st.label}</Badge>}
            {campaign && <Badge tone="accent" className="normal-case">{campaign.name}</Badge>}
          </div>
          <div className="mt-1 flex items-center gap-2 text-xs text-muted">
            <Link2 size={12} />
            <span className="truncate">{sourceLabel(job)}</span>
            {job.duration ? <span>· {fmtTime(job.duration)}</span> : null}
            {counts && counts.total > 0 && <span>· {counts.ready + counts.approved}/{counts.total} clips</span>}
          </div>
          {liveOf(job) && active && <div className="mt-2"><LiveLine api={api} job={job} /></div>}
          {active && !liveOf(job) && (
            <div className="mt-3">
              <div className="mb-1.5 flex gap-1">
                {STEPS.map((s, i) => (
                  <div key={s} className={cn('h-1 flex-1 rounded-full', i < stepIdx ? 'bg-accent' : i === stepIdx ? 'bg-accent/50' : 'bg-line')} />
                ))}
              </div>
              <Progress value={job.progress} indeterminate={job.status === 'picking'} />
              <div className="mt-1 text-xs text-muted">{job.message}</div>
            </div>
          )}
          {job.status === 'failed' && job.error && (
            <p className="mt-2 line-clamp-3 rounded-xl bg-bad/10 px-3 py-2 text-xs text-bad whitespace-pre-wrap" title={job.error}>{job.error}</p>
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
      <div className="flex items-baseline gap-3 pt-6">
        <h2 className="text-2xl font-bold">Queue</h2>
        <span className="text-[13px] text-dim">{running} running · {queued} waiting · {jobs.length} total</span>
      </div>
      {jobs.length === 0 ? (
        <div className="rounded-3xl border border-dashed border-line py-12 text-center text-sm text-muted">Nothing in the queue. Add videos above, then walk away: progress shows here and finished clips land in Campaigns.</div>
      ) : (
        <div className="space-y-3">{jobs.map((j) => <JobRow key={j.id} api={api} job={j} tick={tick} campaign={campaigns.find((c) => c.id === j.campaign_id)} />)}</div>
      )}
    </div>
  )
}
