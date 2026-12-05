import { useCallback, useEffect, useRef, useState } from 'react'
import { AlertTriangle, Clapperboard, OctagonAlert, Loader2, RefreshCw, Send, Settings as SettingsIcon, Sparkles, UploadCloud } from 'lucide-react'
import { Post, ProviderStatus, Settings } from '@/lib/api'
import { useBackend } from '@/lib/useBackend'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Toaster } from '@/lib/toast'
import { UploadView } from '@/views/UploadView'
import { SettingsView } from '@/views/SettingsView'
import { MediaView } from '@/views/MediaView'
import { PostsView } from '@/views/PostsView'
import { ProblemsView } from '@/views/ProblemsView'
import { ErrorBoundary } from '@/components/ErrorBoundary'

type View = 'upload' | 'media' | 'posts' | 'settings' | 'problems'

const NAV: { id: View; label: string; icon: typeof UploadCloud; soon?: boolean }[] = [
  { id: 'upload', label: 'Create', icon: UploadCloud },
  { id: 'media', label: 'Campaigns', icon: Clapperboard },
  { id: 'posts', label: 'Posts', icon: Send },
  { id: 'settings', label: 'Settings', icon: SettingsIcon },
  { id: 'problems', label: 'Problems', icon: OctagonAlert }
]

export default function App() {
  const { api, error, jobs, campaigns, connect, clipsTick, postsTick } = useBackend()
  const [view, setView] = useState<View>('upload')
  const [settings, setSettings] = useState<Settings | null>(null)
  const [providers, setProviders] = useState<ProviderStatus[]>([])
  const [scheduled, setScheduled] = useState<Post[]>([])
  const [, setClock] = useState(0)

  useEffect(() => window.desktop.onNav((v) => setView(v as View)), [])
  useEffect(() => {
    if (api) api.posts({ status: 'scheduled' }).then(setScheduled).catch(() => {})
  }, [api, postsTick])
  useEffect(() => { const t = setInterval(() => setClock((x) => x + 1), 30_000); return () => clearInterval(t) }, [])
  const postsDue = scheduled.filter((p) => p.due_at <= Date.now() / 1000).length
  const [problemCount, setProblemCount] = useState(0)
  const failedJobs = jobs.filter((j) => j.status === 'failed').length
  useEffect(() => {
    if (api) api.problems().then((r) => setProblemCount(r.count)).catch(() => {})
  }, [api, failedJobs, postsTick, clipsTick, view])

  // errors in the window itself go to the Problems list too (at most one report per message a minute)
  const reported = useRef(new Map<string, number>())
  const report = useCallback((msg: string, detail = '') => {
    if (!api) return
    const last = reported.current.get(msg) ?? 0
    if (Date.now() - last < 60_000) return
    reported.current.set(msg, Date.now())
    api.reportProblem(msg, detail).then(() => setProblemCount((n) => n + 1)).catch(() => {})
  }, [api])
  useEffect(() => {
    const onErr = (e: ErrorEvent) => report(`Window error: ${e.message}`, e.error?.stack ?? `${e.filename}:${e.lineno}`)
    const onRej = (e: PromiseRejectionEvent) => {
      const r = e.reason as { message?: string; stack?: string } | string
      report(`Unhandled error: ${typeof r === 'string' ? r : r?.message ?? 'unknown'}`, typeof r === 'string' ? '' : r?.stack ?? '')
    }
    window.addEventListener('error', onErr)
    window.addEventListener('unhandledrejection', onRej)
    return () => { window.removeEventListener('error', onErr); window.removeEventListener('unhandledrejection', onRej) }
  }, [report])

  useEffect(() => {
    if (!api) return
    api.settings().then(setSettings).catch(() => {})
    api.status().then((s) => setProviders(s.providers)).catch(() => {})
  }, [api])

  const toReview = jobs.reduce((n, j) => n + (j.clip_counts?.ready ?? 0), 0)

  const aiReady = providers.some((p) => p.available)
  return (
    <div className="flex h-full flex-col">
      <header className="flex h-16 shrink-0 items-center gap-6 px-6">
        <button onClick={() => setView('upload')} className="flex items-center gap-2.5 cursor-pointer" title="Clip Studio">
          <span className="grid h-7 w-7 place-items-center rounded-lg bg-accent"><Sparkles size={15} className="text-accent-ink" /></span>
          <span className="font-display text-lg font-bold tracking-tight">Clip Studio</span>
        </button>
        <nav aria-label="Main" className="flex gap-1 rounded-full bg-panel p-1">
          {NAV.filter((n) => n.id !== 'settings' && n.id !== 'problems').map((n) => (
            <button key={n.id} onClick={() => setView(n.id)} aria-current={view === n.id ? 'page' : undefined}
              className={cn('relative flex h-9 items-center gap-2 rounded-full px-4 text-[13px] font-medium transition-colors cursor-pointer',
                view === n.id ? 'bg-ink text-bg' : 'text-muted hover:text-ink')}>
              <n.icon size={15} />
              {n.label}
              {n.id === 'media' && toReview > 0 && (
                <span className={cn('min-w-5 rounded-full px-1.5 text-center text-[10px] font-bold leading-5', view === n.id ? 'bg-bg text-ink' : 'bg-accent text-accent-ink')}>{toReview > 99 ? '99+' : toReview}</span>
              )}
              {n.id === 'posts' && postsDue > 0 && (
                <span className="min-w-5 rounded-full bg-warn px-1.5 text-center text-[10px] font-bold leading-5 text-black" title="Posts due now">{postsDue}</span>
              )}
            </button>
          ))}
        </nav>
        <div className="flex-1" />
        {problemCount > 0 && (
          <button onClick={() => setView('problems')} title="Errors and failed items"
            className={cn('flex h-9 items-center gap-2 rounded-full px-3.5 text-xs font-medium transition-colors cursor-pointer',
              view === 'problems' ? 'bg-ink text-bg' : 'bg-bad/15 text-bad hover:bg-bad/25')}>
            <OctagonAlert size={14} /> {problemCount} problem{problemCount === 1 ? '' : 's'}
          </button>
        )}
        <div className="group relative">
          <span className="flex h-9 items-center gap-2 rounded-full bg-panel px-3.5 text-xs text-muted">
            <span className={cn('block h-2 w-2 rounded-full', !providers.length ? 'bg-dim' : aiReady ? 'bg-good' : 'bg-warn')} />
            {!providers.length ? 'Connecting' : aiReady ? 'AI ready' : 'AI not set up'}
          </span>
          <div className="pointer-events-none absolute right-0 top-11 z-50 hidden w-60 space-y-1.5 rounded-2xl border border-line bg-panel-2 p-3.5 text-xs shadow-2xl group-hover:block">
            <div className="text-[11px] font-medium text-muted">AI pickers</div>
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
        <button onClick={() => setView('settings')} title="Settings" aria-label="Settings"
          className={cn('grid h-10 w-10 place-items-center rounded-full transition-colors cursor-pointer',
            view === 'settings' ? 'bg-ink text-bg' : 'bg-panel text-muted hover:text-ink')}>
          <SettingsIcon size={17} />
        </button>
      </header>

      <main className="min-w-0 flex-1 overflow-y-auto">
        <div className={cn('mx-auto px-8 pb-8 pt-2', view === 'media' ? 'max-w-[1680px]' : 'max-w-6xl')}>
          {(view === 'posts' || view === 'settings' || view === 'problems') && <h1 className="mb-6 mt-4 text-4xl font-bold">{NAV.find((n) => n.id === view)?.label}</h1>}
          <ErrorBoundary onError={report} resetKey={view}>
          {error ? (
            <div className="rounded-3xl border border-bad/40 bg-bad/10 p-6 text-sm">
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
          ) : view === 'problems' ? (
            <ProblemsView api={api} tick={postsTick + clipsTick + failedJobs} onChange={setProblemCount} />
          ) : view === 'settings' ? (
            <SettingsView api={api} postsTick={postsTick} onSaved={(s) => { setSettings(s); api.status().then((x) => setProviders(x.providers)) }}
              onRestart={() => connect(true)} />
          ) : null}
          </ErrorBoundary>
        </div>
      </main>
      <Toaster />
    </div>
  )
}
