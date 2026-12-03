import { useEffect, useState } from 'react'
import { AlertTriangle, Check, CheckCircle2, Copy, Film, Loader2, PackageCheck, Sparkles } from 'lucide-react'
import { Api, Clip, PostTexts, RuleCheck } from '@/lib/api'
import { cn } from '@/lib/utils'
import { toast } from '@/lib/toast'
import { Button } from '@/components/ui/button'
import { Label, Textarea } from '@/components/ui/field'

export function RuleChecks({ checks }: { checks?: RuleCheck[] }) {
  if (!checks?.length) return null
  return (
    <div className="flex flex-wrap gap-1.5">
      {checks.map((c) => (
        <span key={c.rule} title={c.detail}
          className={cn('inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px]',
            c.ok ? 'border-good/30 bg-good/10 text-good' : 'border-warn/40 bg-warn/10 text-warn')}>
          {c.ok ? <CheckCircle2 size={12} /> : <AlertTriangle size={12} />} {c.rule}
          {!c.ok && <span className="text-muted">· {c.detail}</span>}
        </span>
      ))}
    </div>
  )
}

const EMPTY: PostTexts = { tiktok: '', instagram: '', youtube_title: '', youtube: '', x: '' }
const FIELDS: { key: keyof PostTexts; label: string; rows: number }[] = [
  { key: 'tiktok', label: 'TikTok caption', rows: 2 },
  { key: 'instagram', label: 'Instagram Reels caption', rows: 3 },
  { key: 'youtube_title', label: 'YouTube Shorts title', rows: 1 },
  { key: 'youtube', label: 'YouTube Shorts description', rows: 2 },
  { key: 'x', label: 'X post (max 280 characters)', rows: 2 }
]

function CopyBtn({ text }: { text: string }) {
  const [done, setDone] = useState(false)
  return (
    <button className="flex items-center gap-1 text-[11px] text-muted hover:text-ink cursor-pointer disabled:opacity-40" disabled={!text}
      onClick={async () => { await navigator.clipboard.writeText(text); setDone(true); setTimeout(() => setDone(false), 1200) }}>
      {done ? <Check size={12} /> : <Copy size={12} />} {done ? 'Copied' : 'Copy'}
    </button>
  )
}

export function PostPanel({ api, clip }: { api: Api; clip: Clip }) {
  const [post, setPost] = useState<PostTexts>(clip.post ?? EMPTY)
  const [busy, setBusy] = useState<'write' | 'save' | null>(null)
  const [xBusy, setXBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const saved = JSON.stringify(clip.post ?? EMPTY)
  useEffect(() => { setPost(clip.post ?? EMPTY) }, [clip.id, saved]) // eslint-disable-line react-hooks/exhaustive-deps
  const dirty = JSON.stringify(post) !== saved
  // saved by itself a moment after you stop typing
  useEffect(() => {
    if (!dirty) return
    const t = setTimeout(() => { run('save', () => api.setPost(clip.id, post)) }, 800)
    return () => clearTimeout(t)
  }, [post]) // eslint-disable-line react-hooks/exhaustive-deps

  async function run(kind: 'write' | 'save', fn: () => Promise<unknown>) {
    setErr(null); setBusy(kind)
    try { await fn() } catch (e) { setErr(e instanceof Error ? e.message : String(e)) } finally { setBusy(null) }
  }

  return (
    <div className="space-y-3">
      <div className="flex items-center gap-2">
        <Button size="sm" variant={clip.post ? 'secondary' : 'primary'} disabled={!!busy} onClick={() => run('write', () => api.writePosts(clip.job_id, [clip.id]))}>
          {busy === 'write' ? <Loader2 size={13} className="animate-spin" /> : <Sparkles size={13} />} {clip.post ? 'Rewrite with AI' : 'Write with AI'}
        </Button>
        <span className="text-xs text-muted">Follows the campaign's mentions, hashtags and language. Edits save by themselves.</span>
        <Button size="sm" variant="ghost" className="ml-auto" disabled={xBusy}
          title="The 4:5 version that goes to X: hook title in a bar on top, the whole video below"
          onClick={async () => {
            setXBusy(true)
            try { const { path } = await api.xVersion(clip.id); window.desktop.openPath(path) } catch (e) { toast.error(e) } finally { setXBusy(false) }
          }}>
          {xBusy ? <Loader2 size={13} className="animate-spin" /> : <Film size={13} />} X version
        </Button>
      </div>
      {FIELDS.map((f) => (
        <div key={f.key}>
          <div className="flex items-center justify-between"><Label>{f.label}</Label>
            <span className="flex items-center gap-3">
              {f.key === 'x' && <span className={cn('text-[11px]', (post.x ?? '').length > 280 ? 'text-bad' : 'text-muted')}>{(post.x ?? '').length}/280</span>}
              <CopyBtn text={post[f.key] ?? ''} />
            </span></div>
          <Textarea rows={f.rows} value={post[f.key] ?? ''} placeholder={f.key === 'x' && !post.x ? post.tiktok : undefined}
            onChange={(e) => setPost({ ...post, [f.key]: e.target.value })} />
        </div>
      ))}
      {err && <p className="text-xs text-bad">{err}</p>}
      <p className="text-[11px] text-muted">{busy === 'save' ? 'Saving…' : dirty ? 'Unsaved changes' : clip.post ? 'Saved' : ''}</p>
    </div>
  )
}

/** "Export approved clips" for a campaign (campaignId, null = No campaign) or one project (jobId). */
export function ExportButton({ api, campaignId, jobId, size = 'sm' }: { api: Api; campaignId?: number | null; jobId?: number; size?: 'sm' | 'md' }) {
  const [busy, setBusy] = useState(false)
  async function go() {
    setBusy(true)
    try {
      const r = await api.exportClips(jobId != null ? { job_id: jobId } : { campaign_id: campaignId ?? null })
      toast(`${r.count} clip${r.count === 1 ? '' : 's'} exported${r.posts_failed ? ' (post texts failed, write them in the Post tab)' : ''}`,
        { action: { label: 'Open folder', run: () => window.desktop.openPath(r.folder) } })
    } catch (e) {
      toast.error(e)
    } finally {
      setBusy(false)
    }
  }
  return (
    <Button size={size} disabled={busy} onClick={go} title="Copy approved clips and their post texts into the export folder (edited clips are built first)">
      {busy ? <Loader2 size={14} className="animate-spin" /> : <PackageCheck size={14} />} {busy ? 'Exporting…' : 'Export approved'}
    </Button>
  )
}
