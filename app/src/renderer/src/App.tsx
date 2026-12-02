import { useEffect, useState } from 'react'
import { AlertTriangle, Clapperboard, Loader2, RefreshCw, Send, Settings as SettingsIcon, Sparkles, UploadCloud } from 'lucide-react'
import { Post, ProviderStatus, Settings, useBackend } from '@/lib/api'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Toaster } from '@/lib/toast'
import { UploadView } from '@/views/UploadView'
import { SettingsView } from '@/views/SettingsView'
import { MediaView } from '@/views/MediaView'
import { PostsView } from '@/views/PostsView'

type View = 'upload' | 'media' | 'posts' | 'settings'

const NAV: { id: View; label: string; icon: typeof UploadCloud; soon?: boolean }[] = [
  { id: 'upload', label: 'Upload', icon: UploadCloud },
  { id: 'media', label: 'Media', icon: Clapperboard },
  { id: 'posts', label: 'Posts', icon: Send },
  { id: 'settings', label: 'Settings', icon: SettingsIcon }
]

export default function App() {
  const { api, error, jobs, campaigns, connect, clipsTick, postsTick } = useBackend()
  const [view, setView] = useState<View>('upload')
  const [settings, setSettings] = useState<Settings | null>(null)
  const [providers, setProviders] = useState<ProviderStatus[]>([])
  const [scheduled, setScheduled] = useState<Post[]>([])
  const [, setClock] = useState(0)

  useEffect(() => { window.desktop.onNav((v) => setView(v as View)) }, [])
  useEffect(() => {
    if (api) api.posts({ status: 'scheduled' }).then(setScheduled).catch(() => {})
  }, [api, postsTick])
  useEffect(() => { const t = setInterval(() => setClock((x) => x + 1), 30_000); return () => clearInterval(t) }, [])
  const postsDue = scheduled.filter((p) => p.due_at <= Date.now() / 1000).length

  useEffect(() => {
    if (!api) return
    api.settings().then(setSettings).catch(() => {})
    api.status().then((s) => setProviders(s.providers)).catch(() => {})
  }, [api])

  const toReview = jobs.reduce((n, j) => n + (j.clip_counts?.ready ?? 0), 0)

  const aiReady = providers.some((p) => p.available)
  return (
    <div className="flex h-full">
      <aside className="flex w-16 shrink-0 flex-col items-center border-r border-line bg-panel py-3">
        <div className="mb-4 grid h-9 w-9 place-items-center rounded-xl bg-accent" title="Clip Studio"><Sparkles size={17} className="text-accent-ink" /></div>
        <nav className="flex flex-1 flex-col items-center gap-1.5">
          {NAV.map((n) => (
            <button key={n.id} onClick={() => setView(n.id)} title={n.label}
              className={cn('group relative flex w-12 flex-col items-center gap-1 rounded-xl py-2 text-[10px] transition-colors cursor-pointer',
                view === n.id ? 'bg-panel-2 text-ink' : 'text-muted hover:bg-panel-2/60 hover:text-ink')}>
              <n.icon size={19} className={view === n.id ? 'text-accent' : ''} />
              {n.label}
              {n.id === 'media' && toReview > 0 && (
                <span className="absolute right-1 top-1 min-w-4 rounded-full bg-accent px-1 text-center text-[9px] font-bold leading-4 text-accent-ink">{toReview > 99 ? '99+' : toReview}</span>
              )}
              {n.id === 'posts' && postsDue > 0 && (
                <span className="absolute right-1 top-1 min-w-4 rounded-full bg-warn px-1 text-center text-[9px] font-bold leading-4 text-black" title="Posts due now">{postsDue}</span>
              )}
            </button>
          ))}
        </nav>
        <div className="group relative mb-1">
          <span className={cn('block h-2.5 w-2.5 rounded-full', !providers.length ? 'bg-muted' : aiReady ? 'bg-good' : 'bg-warn')} />
          <div className="pointer-events-none absolute bottom-0 left-6 z-50 hidden w-56 space-y-1.5 rounded-lg border border-line bg-panel p-3 text-xs shadow-xl group-hover:block">
            <div className="text-[10px] uppercase tracking-wide text-muted">AI pickers</div>
            {providers.map((p) => (
              <div key={p.name} className="flex items-center gap-2">
                <span className={cn('h-2 w-2 rounded-full', p.available ? 'bg-good' : 'bg-warn')} />
                <span className="capitalize">{p.name}</span>
                <span className="truncate text-muted">{p.available ? 'ready' : 'not set up'}</span>
              </div>
            ))}
            {!providers.length && <div className="text-muted">connecting…</div>}
          </div>
        </div>
      </aside>

      <main className="min-w-0 flex-1 overflow-y-auto">
        <div className={cn('mx-auto px-6 py-5', view === 'media' ? 'max-w-[1600px]' : 'max-w-5xl')}>
          {view !== 'media' && <h1 className="mb-5 text-lg font-semibold">{NAV.find((n) => n.id === view)?.label}</h1>}
          {error ? (
            <div className="rounded-xl border border-bad/40 bg-bad/10 p-5 text-sm">
              <div className="mb-2 flex items-center gap-2 font-medium text-bad"><AlertTriangle size={16} /> Backend not running</div>
              <p className="mb-4 text-muted whitespace-pre-wrap">{error}</p>
              <div className="flex gap-2">
                <Button onClick={() => connect(true)}><RefreshCw size={16} /> Try again</Button>
                <Button variant="ghost" onClick={() => window.desktop.openLog()}>Open log</Button>
              </div>
            </div>
          ) : !api ? (
            <div className="flex items-center gap-2 text-sm text-muted"><Loader2 size={16} className="animate-spin" /> Starting backend…</div>
          ) : view === 'upload' ? (
            <UploadView api={api} jobs={jobs} campaigns={campaigns} tick={clipsTick}
              defaults={{ picks: settings?.num_picks ?? 5, mode: settings?.render.mode ?? 'face' }} />
          ) : view === 'media' ? (
            <MediaView api={api} jobs={jobs} campaigns={campaigns} tick={clipsTick} />
          ) : view === 'posts' ? (
            <PostsView api={api} campaigns={campaigns} tick={postsTick} />
          ) : view === 'settings' ? (
            <SettingsView api={api} postsTick={postsTick} onSaved={(s) => { setSettings(s); api.status().then((x) => setProviders(x.providers)) }}
              onRestart={() => connect(true)} />
          ) : null}
        </div>
      </main>
      <Toaster />
    </div>
  )
}
