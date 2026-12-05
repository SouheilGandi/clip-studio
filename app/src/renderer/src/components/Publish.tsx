import { useEffect, useRef, useState } from 'react'
import { AlertTriangle, Check, CheckCircle2, Copy, Film, Lightbulb, Loader2, PackageCheck, ShieldAlert, Sparkles, Users, X } from 'lucide-react'
import { ALL_PLATFORMS, Api, Campaign, Clip, Job, Platform, PostTexts, RuleCheck, targetsOf } from '@/lib/api'
import { ClipPosts, PLATFORM_DOT, PLATFORM_LABEL } from '@/components/Posting'
import { cn } from '@/lib/utils'
import { toast } from '@/lib/toast'
import { Button } from '@/components/ui/button'
import { Input, Label, Textarea } from '@/components/ui/field'

export function RuleChecks({ checks }: { checks?: RuleCheck[] }) {
  if (!checks?.length) return null
  return (
    <div className="flex flex-wrap gap-1.5">
      {checks.map((c) => (
        <span key={`${c.platform ?? ''}-${c.rule}`} title={c.detail}
          className={cn('inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px]',
            c.ok ? 'border-good/30 bg-good/10 text-good' : 'border-warn/40 bg-warn/10 text-warn')}>
          {c.ok ? <CheckCircle2 size={12} /> : <AlertTriangle size={12} />} {c.platform ? `${PLATFORM_LABEL[c.platform]} · ` : ''}{c.rule}
          {!c.ok && <span className="text-muted">· {c.detail}</span>}
        </span>
      ))}
    </div>
  )
}

const EMPTY: PostTexts = { tiktok: '', instagram: '', youtube_title: '', youtube: '', x: '' }
const FIELDS: Record<Platform, { key: keyof PostTexts; label: string; rows: number; max?: number }[]> = {
  tiktok: [{ key: 'tiktok', label: 'Caption', rows: 3 }],
  instagram: [{ key: 'instagram', label: 'Caption', rows: 4 }],
  youtube: [{ key: 'youtube_title', label: 'Title', rows: 1, max: 100 }, { key: 'youtube', label: 'Description', rows: 3 }],
  x: [{ key: 'x', label: 'Post', rows: 3, max: 280 }]
}
const TIP_KEY = 'cs.tip.platform-tabs'

function CopyBtn({ text }: { text: string }) {
  const [done, setDone] = useState(false)
  return (
    <button className="flex items-center gap-1 text-[11px] text-muted hover:text-ink cursor-pointer disabled:opacity-40" disabled={!text}
      onClick={async () => { await navigator.clipboard.writeText(text); setDone(true); setTimeout(() => setDone(false), 1200) }}>
      {done ? <Check size={12} /> : <Copy size={12} />} {done ? 'Copied' : 'Copy'}
    </button>
  )
}

type AltKey = 'tiktok' | 'instagram' | 'youtube_title' | 'x'
const ALT_KEYS: string[] = ['tiktok', 'instagram', 'youtube_title', 'x']

/** The AI's other versions of a text: picking one swaps it with the current text. */
function AltPicker({ post, field, onPick }: { post: PostTexts; field: keyof PostTexts; onPick: (p: PostTexts) => void }) {
  if (!ALT_KEYS.includes(field)) return null
  const key = field as AltKey
  const alts = post.alts?.[key] ?? []
  if (!alts.length) return null
  const cur = String(post[key] ?? '')
  return (
    <div className="mt-1.5 space-y-1">
      <span className="text-[11px] text-muted">Other options (click to use):</span>
      {alts.map((a, i) => (
        <button key={i} title={a}
          onClick={() => onPick({ ...post, [key]: a, alts: { ...post.alts, [key]: alts.map((x, j) => (j === i ? cur : x)).filter(Boolean) } })}
          className="block w-full truncate rounded-md border border-line px-2 py-1 text-left text-[11px] text-muted hover:border-accent hover:text-ink cursor-pointer">
          {i + 2}. {a}
        </button>
      ))}
    </div>
  )
}

/** The people / show of a project: found by the AI, editable, used in post texts. */
function KeyNames({ api, jobId, required }: { api: Api; jobId: number; required: boolean }) {
  const [names, setNames] = useState<string[] | null>(null)
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    setNames(null)
    api.keyNames(jobId).then((r) => { setNames(r.names); setText(r.names.join(', ')) })
      .catch(() => { setNames([]); setText('') })
  }, [api, jobId])
  async function save() {
    const list = text.split(',').map((x) => x.trim()).filter(Boolean)
    if (JSON.stringify(list) === JSON.stringify(names)) return
    try { const r = await api.setKeyNames(jobId, list); setNames(r.names); setText(r.names.join(', ')) } catch (e) { toast.error(e) }
  }
  async function detect() {
    setBusy(true)
    try { const r = await api.detectKeyNames(jobId); setNames(r.names); setText(r.names.join(', ')) } catch (e) { toast.error(e) } finally { setBusy(false) }
  }
  return (
    <div>
      <div className="flex items-center justify-between">
        <Label hint={required ? 'The campaign wants these named in every post text' : 'Used by the AI when it writes the post texts'}>
          <span className="flex items-center gap-1.5"><Users size={12} /> People / show in this video</span>
        </Label>
        <button className="flex items-center gap-1 text-[11px] text-muted hover:text-ink cursor-pointer disabled:opacity-40" disabled={busy} onClick={detect}>
          {busy ? <Loader2 size={12} className="animate-spin" /> : <Sparkles size={12} />} Find with AI
        </button>
      </div>
      <Input value={text} disabled={names === null} placeholder={names === null ? 'Finding the names…' : 'e.g. Sarah Arabic, The Apollo Show'}
        onChange={(e) => setText(e.target.value)} onBlur={save} onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur() }} />
    </div>
  )
}

/**
 * The Post tab: one tab per platform the clip goes to (the campaign's platforms), each with
 * its post text, its rule checks, what video goes there, and its Post button.
 */
export function PlatformsPanel({ api, clip, job, tick }: { api: Api; clip: Clip; job: Job | null; tick: number }) {
  const [campaign, setCampaign] = useState<Campaign | null>(null)
  const [post, setPost] = useState<PostTexts>(clip.post ?? EMPTY)
  const [busy, setBusy] = useState<'write' | 'save' | null>(null)
  const [xBusy, setXBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [tip, setTip] = useState(() => { try { return !localStorage.getItem(TIP_KEY) } catch { return false } })
  const campaignId = job?.campaign_id ?? null
  useEffect(() => {
    if (campaignId == null) { setCampaign(null); return }
    api.campaign(campaignId).then(setCampaign).catch(() => setCampaign(null))
  }, [api, campaignId, tick])
  const rules = campaign?.rules ?? null
  const targets = targetsOf(rules)
  const [tab, setTab] = useState<Platform>(targets[0])
  const cur = targets.includes(tab) ? tab : targets[0]

  const saved = JSON.stringify(clip.post ?? EMPTY)
  // The server's texts come back after every save (and after "Write with AI"). Take them only
  // when nothing typed here is still unsaved, so letters typed while a save runs aren't undone.
  const postRef = useRef(post)
  postRef.current = post
  const synced = useRef({ id: clip.id, text: saved })
  useEffect(() => {
    const local = JSON.stringify(postRef.current)
    if (synced.current.id !== clip.id || local === synced.current.text) setPost(clip.post ?? EMPTY)
    synced.current = { id: clip.id, text: saved }
  }, [clip.id, saved]) // eslint-disable-line react-hooks/exhaustive-deps
  // moving to another clip saves what is still unsaved on this one
  useEffect(() => {
    const id = clip.id
    return () => {
      if (synced.current.id === id && JSON.stringify(postRef.current) !== synced.current.text)
        api.setPost(id, postRef.current).catch(() => {})
    }
  }, [api, clip.id])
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

  const strict = (p: Platform) => rules?.platform_rules?.[p]?.strictness === 'strict'
  const isOff = (p: Platform) => (post.off ?? []).includes(p)
  const unsafe = (p: Platform) => strict(p) && post.sfw === false && !(post.allow ?? []).includes(p)
  const checksOf = (p: Platform) => (clip.checks ?? []).filter((c) => c.platform === p)
  const toggleIn = (key: 'off' | 'allow', p: Platform, on: boolean) => {
    const list = new Set(post[key] ?? [])
    if (on) list.add(p); else list.delete(p)
    setPost({ ...post, [key]: ALL_PLATFORMS.filter((x) => list.has(x)) })
  }
  const headline = cur === 'x' && rules?.x_style === 'headline'
  const blocked = isOff(cur) ? `This clip doesn't go to ${PLATFORM_LABEL[cur]} (ticked off above)`
    : unsafe(cur) ? `Held back: not safe for ${PLATFORM_LABEL[cur]}` : undefined

  return (
    <div className="space-y-4">
      {tip && (
        <div className="flex gap-2 rounded-lg border border-accent/40 bg-accent/10 p-3 text-xs">
          <Lightbulb size={14} className="mt-0.5 shrink-0 text-accent" />
          <div className="space-y-1">
            <p className="font-medium text-ink">Each platform has its own tab</p>
            <p className="text-muted">Pick where a campaign's clips go in the campaign's Platforms card (step 3). Every clip then gets
              its own text, rule checks and Post button per platform here. Untick a platform to skip it for this clip only.</p>
          </div>
          <button className="ml-auto self-start text-muted hover:text-ink cursor-pointer" title="Got it"
            onClick={() => { setTip(false); try { localStorage.setItem(TIP_KEY, '1') } catch { /* private mode */ } }}><X size={14} /></button>
        </div>
      )}

      {job && <KeyNames api={api} jobId={job.id} required={!!rules?.key_names} />}

      <div className="flex items-center gap-2">
        <Button size="sm" variant={clip.post ? 'secondary' : 'primary'} disabled={!!busy} onClick={() => run('write', () => api.writePosts(clip.job_id, [clip.id]))}>
          {busy === 'write' ? <Loader2 size={13} className="animate-spin" /> : <Sparkles size={13} />} {clip.post ? 'Rewrite all with AI' : 'Write all with AI'}
        </Button>
        <span className="text-[11px] text-muted">{busy === 'save' ? 'Saving…' : dirty ? 'Unsaved changes' : clip.post ? 'Saved' : 'Follows each platform\'s rules'}</span>
      </div>

      <div className="rounded-lg border border-line">
        <div className="flex border-b border-line">
          {targets.map((p) => {
            const bad = !isOff(p) && (unsafe(p) || checksOf(p).some((c) => !c.ok))
            return (
              <button key={p} onClick={() => setTab(p)}
                className={cn('flex items-center gap-1.5 px-3 py-2 text-xs cursor-pointer', p === cur ? 'border-b-2 border-accent text-ink' : 'text-muted hover:text-ink',
                  isOff(p) && 'line-through opacity-60')}>
                <span className={cn('h-2 w-2 rounded-full', PLATFORM_DOT[p])} /> {PLATFORM_LABEL[p]}
                {!isOff(p) && (bad ? <AlertTriangle size={11} className="text-warn" /> : checksOf(p).length > 0 && <CheckCircle2 size={11} className="text-good" />)}
              </button>
            )
          })}
        </div>
        <div className="space-y-3 p-3">
          <label className="flex items-center gap-2 text-sm cursor-pointer">
            <input type="checkbox" className="accent-[var(--color-accent)]" checked={!isOff(cur)} onChange={(e) => toggleIn('off', cur, !e.target.checked)} />
            This clip goes to {PLATFORM_LABEL[cur]}
          </label>
          {!isOff(cur) && <>
            {strict(cur) && post.sfw === false && (
              <div className={cn('rounded-md border p-2.5 text-xs', unsafe(cur) ? 'border-warn/40 bg-warn/10' : 'border-line')}>
                <p className="flex items-center gap-1.5 font-medium text-warn"><ShieldAlert size={13} /> {PLATFORM_LABEL[cur]} is strict for this campaign and the AI thinks this clip isn't safe for work</p>
                {post.sfw_reason && <p className="mt-1 text-muted">{post.sfw_reason}</p>}
                <label className="mt-2 flex items-center gap-2 cursor-pointer">
                  <input type="checkbox" className="accent-[var(--color-accent)]" checked={(post.allow ?? []).includes(cur)} onChange={(e) => toggleIn('allow', cur, e.target.checked)} />
                  It's fine, allow it on {PLATFORM_LABEL[cur]}
                </label>
              </div>
            )}
            {FIELDS[cur].map((f) => {
              const v = String(post[f.key] ?? '')
              return (
                <div key={f.key}>
                  <div className="flex items-center justify-between"><Label>{PLATFORM_LABEL[cur]} {f.label.toLowerCase()}</Label>
                    <span className="flex items-center gap-3">
                      {f.max && <span className={cn('text-[11px]', v.length > f.max ? 'text-bad' : 'text-muted')}>{v.length}/{f.max}</span>}
                      <CopyBtn text={v} />
                    </span></div>
                  <Textarea rows={f.rows} value={v} placeholder={f.key === 'x' && !post.x ? post.tiktok : 'Write all with AI, or type it here'}
                    onChange={(e) => setPost({ ...post, [f.key]: e.target.value })} />
                  <AltPicker post={post} field={f.key} onPick={setPost} />
                </div>
              )
            })}
            <RuleChecks checks={checksOf(cur)} />
            <div className="flex items-center gap-2 rounded-md bg-panel-2 px-2.5 py-2 text-[11px] text-muted">
              <Film size={13} className="shrink-0" />
              {headline ? <span>X gets the 4:5 headline version (campaign setting).</span>
                : <span>{PLATFORM_LABEL[cur]} gets the vertical clip in the preview.</span>}
              {cur === 'x' && (
                <Button size="sm" variant="ghost" className="ml-auto" disabled={xBusy}
                  title={headline ? 'Make and open the 4:5 version' : 'Try the 4:5 headline layout (switch it on in the campaign\'s Platforms card)'}
                  onClick={async () => {
                    setXBusy(true)
                    try { const { path } = await api.xVersion(clip.id, true); window.desktop.openPath(path) } catch (e) { toast.error(e) } finally { setXBusy(false) }
                  }}>
                  {xBusy ? <Loader2 size={13} className="animate-spin" /> : <Film size={13} />} {headline ? 'Open X version' : 'Preview 4:5'}
                </Button>
              )}
            </div>
          </>}
          <div className="border-t border-line pt-3">
            <ClipPosts api={api} clipId={clip.id} campaignId={campaignId} tick={tick} canPost={!!clip.path} platform={cur} blocked={blocked} />
          </div>
        </div>
      </div>
      {err && <p className="text-xs text-bad">{err}</p>}
    </div>
  )
}

/** "Export approved clips" for a campaign (campaignId, null = No campaign) or one project (jobId). */
export function ExportButton({ api, campaignId, jobId, size = 'sm', primary }: { api: Api; campaignId?: number | null; jobId?: number; size?: 'sm' | 'md'; primary?: boolean }) {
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
    <Button size={size} variant={primary ? 'primary' : 'secondary'} disabled={busy} onClick={go} title="Copy approved clips and their post texts into the export folder (edited clips are built first)">
      {busy ? <Loader2 size={14} className="animate-spin" /> : <PackageCheck size={14} />} {busy ? 'Exporting…' : 'Export approved'}
    </Button>
  )
}
