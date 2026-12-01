import { useEffect, useState } from 'react'
import {
  ChevronDown, ChevronRight, FolderOpen, Link2, ListPlus, Loader2, RotateCcw, Square, Trash2, Upload
} from 'lucide-react'
import { ACTIVE, Api, Clip, Job, JobStatus } from '@/lib/api'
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

function AddVideos({ api, defaults }: { api: Api; defaults: { picks: number; mode: string } }) {
  const [text, setText] = useState('')
  const [mode, setMode] = useState(defaults.mode)
  const [picks, setPicks] = useState(defaults.picks)
  const [language, setLanguage] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)

  useEffect(() => {
    setMode(defaults.mode)
    setPicks(defaults.picks)
  }, [defaults.mode, defaults.picks])

  const sources = text.split('\n').map((s) => s.trim()).filter(Boolean)

  async function submit() {
    setBusy(true)
    setErr(null)
    try {
      const options: Record<string, unknown> = { num_picks: picks, render: { mode } }
      if (language) options.language = language
      await api.addJobs(sources, options)
      setText('')
    } catch (e) {
      setErr(String(e))
    } finally {
      setBusy(false)
    }
  }

  async function addFiles() {
    const files = await window.desktop.pickFiles('video')
    if (files.length) setText((t) => [t.trim(), ...files].filter(Boolean).join('\n'))
  }

  return (
    <Card>
      <CardHeader className="flex items-center justify-between">
        <CardTitle className="flex items-center gap-2"><ListPlus size={16} /> Add videos</CardTitle>
        <span className="text-xs text-muted">One campaign link or file per line</span>
      </CardHeader>
      <CardBody className="space-y-4">
        <Textarea
          rows={4}
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder={'https://www.youtube.com/watch?v=...\nhttps://drive.google.com/...'}
          onKeyDown={(e) => e.key === 'Enter' && (e.ctrlKey || e.metaKey) && sources.length && submit()}
        />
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
            <Input type="number" min={1} max={20} value={picks} onChange={(e) => setPicks(Number(e.target.value) || 1)} />
          </div>
          <div>
            <Label>Language</Label>
            <Select value={language} onChange={(e) => setLanguage(e.target.value)}>
              <option value="">Settings default</option>
              <option value="en">English</option>
              <option value="fr">French</option>
              <option value="ar">Arabic</option>
              <option value="es">Spanish</option>
            </Select>
          </div>
          <Button onClick={addFiles}><Upload size={16} /> Files</Button>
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
    api.job(job.id).then((j) => setClips(j.clips)).catch(() => setClips([]))
  }, [api, job.id, job.status, tick])
  if (!clips.length) return <p className="px-5 pb-4 text-xs text-muted">No clips yet.</p>
  return (
    <div className="px-5 pb-4 grid gap-1.5">
      {clips.map((c) => (
        <div key={c.id} className="flex items-center gap-3 rounded-lg bg-panel-2 px-3 py-2 text-sm">
          <span className="w-6 text-xs text-muted">{c.idx.toString().padStart(2, '0')}</span>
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
      <p className="text-[11px] text-muted pt-1">Preview, approve/reject and the timeline arrive in the Review screen (next milestone).</p>
    </div>
  )
}

function JobRow({ api, job, tick }: { api: Api; job: Job; tick: number }) {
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

export function QueueView({ api, jobs, tick, defaults }: { api: Api; jobs: Job[]; tick: number; defaults: { picks: number; mode: string } }) {
  const running = jobs.filter((j) => ACTIVE.includes(j.status)).length
  const queued = jobs.filter((j) => j.status === 'queued').length
  return (
    <div className="space-y-5">
      <AddVideos api={api} defaults={defaults} />
      <div className="flex items-center justify-between">
        <h2 className="text-sm font-semibold">Queue</h2>
        <span className="text-xs text-muted">{running} running · {queued} waiting · {jobs.length} total</span>
      </div>
      {jobs.length === 0 ? (
        <Card><CardBody className="text-center text-sm text-muted py-12">Paste campaign links above, then walk away. Clips land here.</CardBody></Card>
      ) : (
        <div className="space-y-3">{jobs.map((j) => <JobRow key={j.id} api={api} job={j} tick={tick} />)}</div>
      )}
    </div>
  )
}
