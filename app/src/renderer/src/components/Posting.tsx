import { useEffect, useMemo, useState } from 'react'
import { CalendarClock, Check, ExternalLink, Link2, Loader2, LogIn, Plus, Send, Trash2, X } from 'lucide-react'
import { Account, Api, Campaign, CampaignPosting, Platform, PLATFORMS, Post } from '@/lib/api'
import { cn } from '@/lib/utils'
import { toast } from '@/lib/toast'
import { Button } from '@/components/ui/button'
import { Card, CardBody, CardHeader, CardTitle } from '@/components/ui/card'
import { Input, Label, Select } from '@/components/ui/field'

export const PLATFORM_LABEL: Record<Platform, string> = { tiktok: 'TikTok', instagram: 'Instagram', youtube: 'YouTube', x: 'X' }
export const PLATFORM_DOT: Record<Platform, string> = { tiktok: 'bg-[#25F4EE]', instagram: 'bg-[#E1306C]', youtube: 'bg-[#FF0000]', x: 'bg-[#E7E9EA]' }

export function PlatformTag({ platform, name }: { platform: Platform; name?: string | null }) {
  return (
    <span className="inline-flex min-w-0 items-center gap-1.5 text-xs">
      <span className={cn('h-2 w-2 shrink-0 rounded-full', PLATFORM_DOT[platform])} />
      <span className="font-medium">{PLATFORM_LABEL[platform]}</span>
      {name && <span className="truncate text-muted">{name}</span>}
    </span>
  )
}

export function useAccounts(api: Api, tick = 0) {
  const [accounts, setAccounts] = useState<Account[] | null>(null)
  useEffect(() => { api.accounts().then(setAccounts).catch(() => setAccounts([])) }, [api, tick])
  return accounts
}

export function whenText(t: number): string {
  const d = new Date(t * 1000)
  const now = new Date()
  const day = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime()
  const diff = Math.round((day(d) - day(now)) / 86400000)
  const time = d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
  if (diff === 0) return `Today ${time}`
  if (diff === 1) return `Tomorrow ${time}`
  if (diff === -1) return `Yesterday ${time}`
  return `${d.toLocaleDateString([], { weekday: 'short', day: 'numeric', month: 'short' })} ${time}`
}

/** Posts now: accounts connected by API post by themselves, the others open the posting window. */
export async function openPosters(posts: Post[], api?: Api) {
  for (const p of posts) {
    if (p.auto) {
      if (api && p.status !== 'posting') await api.publishPost(p.id).catch((e) => toast.error(e))
      continue
    }
    const r = await window.desktop.openPoster(p.id)
    if (!r.ok) toast.error(r.error ?? 'Could not open the posting window')
  }
}

/** Account picker grouped by platform: ticking a platform ticks all its accounts. */
function AccountPicker({ accounts, picked, onChange }: { accounts: Account[]; picked: Set<number>; onChange: (s: Set<number>) => void }) {
  return (
    <div className="space-y-2">
      {PLATFORMS.map(({ id, label }) => {
        const mine = accounts.filter((a) => a.platform === id)
        const on = mine.filter((a) => picked.has(a.id)).length
        const toggleAll = () => {
          const n = new Set(picked)
          if (on === mine.length) mine.forEach((a) => n.delete(a.id)); else mine.forEach((a) => n.add(a.id))
          onChange(n)
        }
        return (
          <div key={id} className={cn('rounded-lg border p-2.5', on ? 'border-accent/50 bg-accent/5' : 'border-line')}>
            <label className={cn('flex items-center gap-2 text-sm', mine.length ? 'cursor-pointer' : 'opacity-50')}>
              <input type="checkbox" className="accent-[var(--color-accent)]" disabled={!mine.length}
                checked={!!mine.length && on === mine.length} ref={(el) => { if (el) el.indeterminate = on > 0 && on < mine.length }}
                onChange={toggleAll} />
              <span className={cn('h-2 w-2 rounded-full', PLATFORM_DOT[id])} /> <span className="font-medium">{label}</span>
              {!mine.length && <span className="text-xs text-muted">no account yet (add it in Settings)</span>}
            </label>
            {mine.length > 0 && (
              <div className="mt-1.5 flex flex-wrap gap-1.5 pl-6">
                {mine.map((a) => (
                  <button key={a.id} type="button"
                    onClick={() => { const n = new Set(picked); if (n.has(a.id)) n.delete(a.id); else n.add(a.id); onChange(n) }}
                    className={cn('flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs cursor-pointer',
                      picked.has(a.id) ? 'border-accent bg-accent/15 text-ink' : 'border-line text-muted hover:text-ink')}>
                    {picked.has(a.id) && <Check size={11} />} {a.name}
                    {a.connected && <span className="text-[10px] text-good" title="Posts by itself through the official API">auto</span>}
                  </button>
                ))}
              </div>
            )}
          </div>
        )
      })}
    </div>
  )
}

/**
 * "Post" for one or more clips: pick the platforms and accounts (ticked from the campaign's
 * defaults), then add them to the posting queue or post right away.
 */
export function PostDialog({ api, clipIds, campaignId, platform, onClose }: {
  api: Api; clipIds: number[]; campaignId: number | null; platform?: Platform; onClose: () => void
}) {
  const accounts = useAccounts(api)
  const [picked, setPicked] = useState<Set<number> | null>(null)
  const [busy, setBusy] = useState<'queue' | 'now' | null>(null)

  useEffect(() => {
    if (!accounts || picked) return
    // one platform (its tab in the editor): its accounts only, the campaign's defaults first
    const mine = platform ? accounts.filter((a) => a.platform === platform) : accounts
    const fill = (ids: number[]) => {
      const ok = ids.filter((i) => mine.some((a) => a.id === i))
      setPicked(new Set(ok.length ? ok : mine.map((a) => a.id)))
    }
    if (campaignId == null) { fill(mine.map((a) => a.id)); return }
    api.campaign(campaignId).then((c) => fill(c.posting?.account_ids?.length ? c.posting.account_ids : accounts.map((a) => a.id)))
      .catch(() => fill(accounts.map((a) => a.id)))
  }, [accounts]) // eslint-disable-line react-hooks/exhaustive-deps

  async function go(now: boolean) {
    if (!picked?.size) return
    setBusy(now ? 'now' : 'queue')
    try {
      const made = await api.addPosts(clipIds, [...picked], now)
      if (now) {
        const auto = made.filter((p) => p.auto)
        if (auto.length) toast(`Posting to ${auto.map((p) => PLATFORM_LABEL[p.platform]).join(', ')} by itself. You'll see the links in the Posts tab.`)
        await openPosters(made.filter((p) => !p.auto))
      } else {
        const first = made.reduce((m, p) => Math.min(m, p.due_at), Infinity)
        toast(made.length
          ? `${made.length} post${made.length === 1 ? '' : 's'} queued${isFinite(first) ? `, first one ${whenText(first).toLowerCase()}` : ''}. You'll get a reminder when each is due.`
          : 'Already queued or posted on those accounts.')
      }
      onClose()
    } catch (e) {
      toast.error(e)
    } finally {
      setBusy(null)
    }
  }

  const n = picked?.size ?? 0
  return (
    <div className="fixed inset-0 z-50 grid place-items-center bg-black/60 p-4" onClick={onClose}>
      <div className="w-full max-w-lg rounded-xl border border-line bg-panel shadow-2xl" onClick={(e) => e.stopPropagation()}>
        <div className="flex items-center gap-2 border-b border-line px-5 py-3.5">
          <Send size={16} className="text-accent" />
          <h2 className="text-sm font-semibold">Post {clipIds.length === 1 ? 'this clip' : `${clipIds.length} clips`}</h2>
          <button className="ml-auto text-muted hover:text-ink cursor-pointer" onClick={onClose}><X size={16} /></button>
        </div>
        <div className="space-y-4 p-5">
          <div>
            <Label hint="Ticked from the campaign's default accounts. Each clip goes to every ticked account.">Where to post</Label>
            {!accounts || !picked ? <Loader2 size={16} className="animate-spin text-muted" />
              : accounts.length ? <AccountPicker accounts={accounts} picked={picked} onChange={setPicked} />
                : <p className="rounded-lg border border-line p-4 text-sm text-muted">No accounts yet. Add your TikTok, Instagram, YouTube and X accounts in <b className="text-ink">Settings → Social accounts</b> first.</p>}
          </div>
          <p className="text-xs text-muted">
            <b className="text-ink">Add to queue</b> spreads the posts over your posting times (one clip never goes out on two accounts at the same time).
            {clipIds.length === 1 && <> <b className="text-ink">Post now</b> posts right away. Accounts marked <span className="text-good">auto</span> post by themselves; the others open the upload page with the video and caption filled in, and you press Post.</>}
          </p>
        </div>
        <div className="flex justify-end gap-2 border-t border-line px-5 py-3">
          <Button size="sm" variant="ghost" onClick={onClose}>Cancel</Button>
          <Button size="sm" disabled={!n || !!busy} onClick={() => go(false)}>
            {busy === 'queue' ? <Loader2 size={13} className="animate-spin" /> : <CalendarClock size={13} />} Add to queue
          </Button>
          {clipIds.length === 1 && (
            <Button size="sm" variant="primary" disabled={!n || !!busy} onClick={() => go(true)}>
              {busy === 'now' ? <Loader2 size={13} className="animate-spin" /> : <Send size={13} />} Post now
            </Button>
          )}
        </div>
      </div>
    </div>
  )
}

/** One post row: where, when / link, and its actions. */
export function PostRow({ api, post, showClip = false, onChanged }: { api: Api; post: Post; showClip?: boolean; onChanged?: () => void }) {
  const [link, setLink] = useState(post.url ?? '')
  const due = post.status === 'scheduled' && post.due_at <= Date.now() / 1000
  useEffect(() => setLink(post.url ?? ''), [post.url])
  const act = (fn: () => Promise<unknown>) => fn().then(() => onChanged?.()).catch((e) => toast.error(e))
  const when = post.status === 'posted' ? `posted ${post.posted_at ? whenText(post.posted_at).toLowerCase() : ''}`
    : post.status === 'posting' ? 'posting…' : post.status === 'failed' ? 'failed'
      : post.status === 'skipped' ? 'skipped' : due ? (post.auto ? 'posting soon' : 'due now') : whenText(post.due_at)
  return (
    <div className={cn('flex flex-wrap items-center gap-x-3 gap-y-1.5 rounded-lg border bg-panel-2/40 px-3 py-2',
      post.status === 'failed' ? 'border-bad/40' : 'border-line')}>
      {showClip && (
        <img src={api.thumbUrl(post.clip_id)} className="h-12 w-[27px] shrink-0 rounded object-cover bg-black" alt="" />
      )}
      <div className="min-w-0 flex-1">
        {showClip && <div className="truncate text-sm">{post.clip_title || 'Clip'} <span className="text-xs text-muted">{post.campaign_name ? `· ${post.campaign_name}` : ''}</span></div>}
        <div className="flex min-w-0 items-center gap-2">
          <PlatformTag platform={post.platform} name={post.account_name} />
          {post.auto && post.status === 'scheduled' && <span className="text-[10px] text-good" title="Posts by itself through the official API">auto</span>}
          <span className={cn('flex items-center gap-1 text-xs', post.status === 'failed' ? 'font-medium text-bad' : due && !post.auto ? 'font-medium text-warn' : 'text-muted')}>
            {post.status === 'posting' && <Loader2 size={11} className="animate-spin" />}{when}
          </span>
        </div>
        {post.status === 'failed' && post.error && <div className="mt-0.5 text-[11px] text-bad/90">{post.error}</div>}
      </div>
      {post.status === 'posted' ? (
        <div className="flex w-full items-center gap-1.5 sm:w-auto">
          <Input className="h-8 text-xs sm:w-72" value={link} placeholder="Paste the post link" onChange={(e) => setLink(e.target.value)}
            onBlur={() => link !== (post.url ?? '') && act(() => api.editPost(post.id, { url: link }))} />
          {post.url && <Button size="sm" variant="ghost" title="Copy link" onClick={() => { navigator.clipboard.writeText(post.url!); toast('Link copied') }}><Link2 size={13} /></Button>}
          {post.url && <Button size="sm" variant="ghost" title="Open" onClick={() => window.open(post.url!, '_blank')}><ExternalLink size={13} /></Button>}
        </div>
      ) : post.status === 'scheduled' || post.status === 'failed' ? (
        <div className="flex items-center gap-1">
          <Button size="sm" variant={due || post.status === 'failed' ? 'primary' : 'secondary'} onClick={() => act(() => openPosters([post], api))}>
            <Send size={13} /> {post.status === 'failed' ? 'Retry' : 'Post now'}
          </Button>
          {!post.auto && <Button size="sm" variant="ghost" title="Mark as posted (posted it some other way)" onClick={() => act(() => api.editPost(post.id, { status: 'posted' }))}><Check size={13} /></Button>}
          <Button size="sm" variant="ghost" title="Remove from the queue" onClick={() => act(() => api.deletePost(post.id))}><Trash2 size={13} /></Button>
        </div>
      ) : post.status === 'posting' ? null : (
        <Button size="sm" variant="ghost" onClick={() => act(() => api.deletePost(post.id))}><Trash2 size={13} /></Button>
      )}
    </div>
  )
}

/** The posts of one clip, under its post texts in the editor. */
export function ClipPosts({ api, clipId, campaignId, tick, canPost, platform, blocked }: {
  api: Api; clipId: number; campaignId: number | null; tick: number; canPost: boolean
  /** only this platform's posts, and Post… ticks only its accounts */
  platform?: Platform
  /** why this clip can't be posted here (unticked / not safe for work), shown on the button */
  blocked?: string
}) {
  const [posts, setPosts] = useState<Post[]>([])
  const [dialog, setDialog] = useState(false)
  const load = () => { api.posts({ clip_id: clipId }).then((ps) => setPosts(platform ? ps.filter((p) => p.platform === platform) : ps)).catch(() => {}) }
  useEffect(load, [api, clipId, tick, dialog, platform]) // eslint-disable-line react-hooks/exhaustive-deps
  // automatic posts in progress: check again until they finish
  useEffect(() => {
    if (!posts.some((p) => p.status === 'posting' || (p.auto && p.status === 'scheduled' && p.due_at <= Date.now() / 1000))) return
    const t = setTimeout(load, 3000)
    return () => clearTimeout(t)
  }, [posts]) // eslint-disable-line react-hooks/exhaustive-deps
  // the posting window was closed (posted or not): show the new state
  useEffect(() => { window.addEventListener('focus', load); return () => window.removeEventListener('focus', load) }) // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <div className="space-y-2">
      <div className="flex items-center gap-2">
        <Label>{platform ? `Posting on ${PLATFORM_LABEL[platform]}` : 'Posting'}</Label>
        <Button size="sm" variant="primary" className="ml-auto" disabled={!canPost || !!blocked} onClick={() => setDialog(true)}
          title={blocked || (canPost ? '' : 'The clip has no video yet')}><Send size={13} /> {platform ? `Post on ${PLATFORM_LABEL[platform]}…` : 'Post…'}</Button>
      </div>
      {posts.length ? posts.map((p) => <PostRow key={p.id} api={api} post={p} onChanged={load} />)
        : <p className="text-xs text-muted">Not posted or queued anywhere yet.</p>}
      {dialog && <PostDialog api={api} clipIds={[clipId]} campaignId={campaignId} platform={platform} onClose={() => setDialog(false)} />}
    </div>
  )
}

/** One-time setup steps, shown folded under the accounts. */
function Guide({ title, steps }: { title: string; steps: React.ReactNode[] }) {
  return (
    <details className="rounded-lg border border-line px-3 py-2 text-xs">
      <summary className="cursor-pointer select-none font-medium text-ink">{title}</summary>
      <ol className="mt-2 list-decimal space-y-1.5 pl-5 text-muted">{steps.map((x, i) => <li key={i}>{x}</li>)}</ol>
    </details>
  )
}

const ext = (url: string) => (e: React.MouseEvent) => { e.preventDefault(); window.open(url, '_blank') }
const A = ({ href, children }: { href: string; children: React.ReactNode }) =>
  <a href={href} onClick={ext(href)} className="text-accent underline">{children}</a>

/** Settings: your social accounts. YouTube and Instagram post by themselves through the
 *  official APIs once connected; TikTok and X use the posting window with its own saved login. */
export function AccountsCard({ api, tick }: { api: Api; tick: number }) {
  const [n, setN] = useState(0)
  const accounts = useAccounts(api, tick + n)
  const [platform, setPlatform] = useState<Platform>('youtube')
  const [name, setName] = useState('')
  const [editing, setEditing] = useState<{ id: number; name: string } | null>(null)
  const [tokenFor, setTokenFor] = useState<{ id: number; token: string; igId?: string } | null>(null)
  const [google, setGoogle] = useState<{ id: string; secret: string } | null>(null)
  const [busy, setBusy] = useState<number | null>(null)
  const refresh = () => setN((x) => x + 1)

  useEffect(() => { api.settings().then((s) => setGoogle({ id: s.youtube_client_id ?? '', secret: s.youtube_client_secret ?? '' })).catch(() => {}) }, [api])

  async function saveGoogle() {
    if (!google) return
    try {
      const s = await api.saveSettings({ youtube_client_id: google.id.trim(), youtube_client_secret: google.secret.trim() })
      setGoogle({ id: s.youtube_client_id, secret: s.youtube_client_secret })
      toast('Google client saved')
    } catch (e) { toast.error(e) }
  }

  async function connect(a: Account) {
    if (a.platform === 'youtube') {
      try {
        const { url } = await api.youtubeConnectUrl(a.id)
        window.open(url, '_blank') // your normal browser: Google refuses sign-in inside apps
        toast('Sign in with Google in your browser, allow Clip Studio, then come back here.')
      } catch (e) { toast.error(e) }
    } else if (a.platform === 'instagram') {
      setTokenFor({ id: a.id, token: '' })
    } else {
      window.desktop.openLogin(a)
    }
  }

  async function saveToken() {
    if (!tokenFor?.token.trim()) return
    setBusy(tokenFor.id)
    try {
      const a = await api.instagramToken(tokenFor.id, tokenFor.token.trim(), (tokenFor.igId ?? '').replace(/\D/g, ''))
      toast(a.connected_count && a.connected_count > 1
        ? `${a.connected_count} Instagram accounts connected with this token: they post Reels by themselves now`
        : `${a.name} connected: it posts Reels by itself now`)
      setTokenFor(null)
      refresh()
    } catch (e) { toast.error(e) } finally { setBusy(null) }
  }

  async function add() {
    if (!name.trim()) return
    try {
      const a = await api.addAccount(platform, name.trim())
      setName('')
      refresh()
      connect(a)
    } catch (e) {
      toast.error(e)
    }
  }

  return (
    <Card>
      <CardHeader><CardTitle>Social accounts</CardTitle></CardHeader>
      <CardBody className="space-y-4">
        <p className="text-xs text-muted">
          <b className="text-ink">YouTube</b> and <b className="text-ink">Instagram</b> post by themselves through the platforms' official APIs, like clipping websites:
          connect each account once. <b className="text-ink">TikTok</b> only allows public API posts for apps it has reviewed, so for now it opens the upload page with the
          video and caption filled in and you press Post (log in there with email or phone, not "Continue with Google").
          <b className="text-ink">X</b> charges for every API post, so it works the same way as TikTok: log in once with your X username and password.
        </p>
        <div className="space-y-2">
          {accounts?.map((a) => (
            <div key={a.id} className="rounded-lg bg-panel-2 px-3 py-2">
              <div className="flex items-center gap-3">
                <span className={cn('h-2 w-2 rounded-full', PLATFORM_DOT[a.platform])} />
                <span className="w-20 text-xs text-muted">{PLATFORM_LABEL[a.platform]}</span>
                {editing?.id === a.id ? (
                  <Input autoFocus className="h-8 flex-1" value={editing.name} onChange={(e) => setEditing({ ...editing, name: e.target.value })}
                    onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur(); if (e.key === 'Escape') setEditing(null) }}
                    onBlur={async () => { if (editing.name.trim() && editing.name !== a.name) await api.renameAccount(a.id, editing.name.trim()).catch(toast.error); setEditing(null); refresh() }} />
                ) : (
                  <button className="flex-1 truncate text-left text-sm cursor-text" title="Click to rename" onClick={() => setEditing({ id: a.id, name: a.name })}>{a.name}</button>
                )}
                {a.connected ? (
                  <>
                    <span className="flex items-center gap-1 text-xs text-good"><Check size={12} /> Posts by itself</span>
                    <Button size="sm" variant="ghost" onClick={async () => { await api.disconnectAccount(a.id).catch(toast.error); refresh() }}>Disconnect</Button>
                  </>
                ) : a.api_available ? (
                  <Button size="sm" variant="primary" onClick={() => connect(a)}><Link2 size={13} /> {a.platform === 'youtube' ? 'Connect with Google' : 'Connect (paste token)'}</Button>
                ) : (
                  <Button size="sm" variant="ghost" onClick={() => window.desktop.openLogin(a)}><LogIn size={13} /> Log in / check</Button>
                )}
                <Button size="sm" variant="danger" title="Remove (its queued posts go too, posted links stay)"
                  onClick={async () => { await api.deleteAccount(a.id).catch(toast.error); refresh() }}><Trash2 size={13} /></Button>
              </div>
              {tokenFor?.id === a.id && (
                <div className="mt-2 flex gap-2 pl-[108px]">
                  <Input autoFocus type="password" className="h-8" placeholder="Paste the token from your Meta app (see the guide below)"
                    value={tokenFor.token} onChange={(e) => setTokenFor({ ...tokenFor, token: e.target.value })} onKeyDown={(e) => e.key === 'Enter' && saveToken()} />
                  <Input className="h-8 w-56 shrink-0" placeholder="Instagram account ID (optional)"
                    title="Only if the token alone doesn't work: the number shown next to the account on Meta's 'Generate access tokens' step"
                    value={tokenFor.igId ?? ''} onChange={(e) => setTokenFor({ ...tokenFor, igId: e.target.value })} onKeyDown={(e) => e.key === 'Enter' && saveToken()} />
                  <Button size="sm" variant="primary" disabled={busy === a.id || !tokenFor.token.trim()} onClick={saveToken}>
                    {busy === a.id ? <Loader2 size={13} className="animate-spin" /> : <Check size={13} />} Connect
                  </Button>
                  <Button size="sm" variant="ghost" onClick={() => setTokenFor(null)}>Cancel</Button>
                </div>
              )}
            </div>
          ))}
          {accounts && !accounts.length && <p className="text-sm text-muted">No accounts yet.</p>}
        </div>
        <div className="flex gap-2">
          <Select className="w-44" value={platform} onChange={(e) => setPlatform(e.target.value as Platform)}>
            {PLATFORMS.map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}
          </Select>
          <Input placeholder="Name, e.g. @mypage (filled in when you connect)" value={name} onChange={(e) => setName(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && add()} />
          <Button onClick={add} disabled={!name.trim()}><Plus size={16} /> Add</Button>
        </div>

        <div className="space-y-2 border-t border-line pt-4">
          <Label hint="Your own free Google app, needed once so Clip Studio can upload to your channels. Stored only on this computer.">Google client for YouTube</Label>
          {google && (
            <div className="grid grid-cols-[1fr_1fr_auto] gap-2">
              <Input placeholder="Client ID (…apps.googleusercontent.com)" value={google.id} onChange={(e) => setGoogle({ ...google, id: e.target.value })} />
              <Input type="password" placeholder="Client secret" value={google.secret} onChange={(e) => setGoogle({ ...google, secret: e.target.value })} />
              <Button onClick={saveGoogle}>Save</Button>
            </div>
          )}
          <Guide title="How to get the Google client ID (once, about 5 minutes)" steps={[
            <>Open <A href="https://console.cloud.google.com/projectcreate">Google Cloud: new project</A>, name it "Clip Studio", create.</>,
            <>Turn on <A href="https://console.cloud.google.com/apis/library/youtube.googleapis.com">YouTube Data API v3</A> (Enable).</>,
            <>Open <A href="https://console.cloud.google.com/auth/overview">Google Auth Platform</A> → Get started: app name "Clip Studio", your email, audience <b>External</b>, finish.</>,
            <>In <b>Audience</b>, press <b>Publish app</b> (otherwise Google disconnects you every 7 days). Google shows an "unverified app" warning when you sign in: that's normal for your own app, click Advanced → Continue.</>,
            <>In <b>Clients</b> → Create client → type <b>Desktop app</b> → name "Clip Studio" → Create. Copy the Client ID and Client secret into the boxes above and Save.</>,
            <>Add your YouTube account above and press <b>Connect with Google</b>. Pick the channel's Google account and allow access.</>
          ]} />
          <Guide title="How to get an Instagram token (once, about 10 minutes)" steps={[
            <>Your Instagram accounts must be Business or Creator (yours are Business: good).</>,
            <>Open <A href="https://developers.facebook.com/apps/creation/">Meta for Developers: create app</A> → use case <b>Manage messaging & content on Instagram</b> → name "Clip Studio".</>,
            <>In the use case, open <b>API setup with Unified login</b>. Attach a <b>business portfolio</b> (create one if you have none: free, just a name and email).</>,
            <>Press <b>Create a new configuration</b> (General, system user token, never expires) and pick <b>all your Instagram accounts</b> as assets.</>,
            <>Generate the token and copy it. Back here, press <b>Connect (paste token)</b> on one Instagram account and paste it: every account the token covers gets connected.</>
          ]} />
        </div>
      </CardBody>
    </Card>
  )
}

/** Posting times editor ("14:00, 19:00, 01:00"). */
export function SlotsInput({ value, onChange, placeholder }: { value: string[]; onChange: (v: string[]) => void; placeholder?: string }) {
  const [text, setText] = useState(value.join(', '))
  useEffect(() => setText(value.join(', ')), [value.join(',')]) // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <Input value={text} placeholder={placeholder} onChange={(e) => setText(e.target.value)}
      onBlur={() => onChange(text.split(/[,\s]+/).map((s) => s.trim()).filter((s) => /^\d{1,2}:\d{2}$/.test(s))
        .map((s) => s.padStart(5, '0')).filter((s, i, a) => a.indexOf(s) === i).sort())} />
  )
}

/** Campaign page: the accounts its clips go to by default and its own posting times. */
export function CampaignPostingCard({ api, campaign }: { api: Api; campaign: Campaign }) {
  const accounts = useAccounts(api)
  const [posting, setPosting] = useState<CampaignPosting>(campaign.posting ?? { account_ids: [], slots: [] })
  useEffect(() => setPosting(campaign.posting ?? { account_ids: [], slots: [] }), [campaign.id]) // eslint-disable-line react-hooks/exhaustive-deps
  const picked = useMemo(() => new Set(posting.account_ids), [posting.account_ids])

  async function save(next: CampaignPosting) {
    setPosting(next)
    try { await api.editCampaign(campaign.id, { posting: next }) } catch (e) { toast.error(e) }
  }
  return (
    <Card>
      <CardHeader className="flex items-center gap-3">
        <span className="grid h-6 w-6 shrink-0 place-items-center rounded-full bg-accent/20 text-accent"><Send size={12} /></span>
        <CardTitle>Posting</CardTitle>
        <span className="ml-auto text-xs text-muted">Ticked when you post this campaign's clips (you can change it each time)</span>
      </CardHeader>
      <CardBody className="space-y-4">
        {accounts?.length ? <AccountPicker accounts={accounts} picked={picked} onChange={(s) => save({ ...posting, account_ids: [...s] })} />
          : <p className="text-sm text-muted">Add your accounts in Settings → Social accounts first.</p>}
        <div className="max-w-sm">
          <Label hint="Your local time. Empty = the times in Settings.">Posting times for this campaign</Label>
          <SlotsInput value={posting.slots} placeholder="Same as Settings" onChange={(v) => save({ ...posting, slots: v })} />
        </div>
      </CardBody>
    </Card>
  )
}
