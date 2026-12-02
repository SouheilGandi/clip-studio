import { useEffect, useState } from 'react'
import { AlertTriangle, Clapperboard, Loader2, RefreshCw, Settings as SettingsIcon, Sparkles, UploadCloud } from 'lucide-react'
import { ProviderStatus, Settings, useBackend } from '@/lib/api'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { UploadView } from '@/views/UploadView'
import { SettingsView } from '@/views/SettingsView'
import { MediaView } from '@/views/MediaView'

type View = 'upload' | 'media' | 'settings'

const NAV: { id: View; label: string; icon: typeof UploadCloud; soon?: boolean }[] = [
  { id: 'upload', label: 'Upload', icon: UploadCloud },
  { id: 'media', label: 'Media', icon: Clapperboard },
  { id: 'settings', label: 'Settings', icon: SettingsIcon }
]

export default function App() {
  const { api, error, jobs, campaigns, connect, clipsTick } = useBackend()
  const [view, setView] = useState<View>('upload')
  const [settings, setSettings] = useState<Settings | null>(null)
  const [providers, setProviders] = useState<ProviderStatus[]>([])

  useEffect(() => {
    if (!api) return
    api.settings().then(setSettings).catch(() => {})
    api.status().then((s) => setProviders(s.providers)).catch(() => {})
  }, [api])

  const toReview = jobs.reduce((n, j) => n + (j.clip_counts?.ready ?? 0), 0)

  return (
    <div className="flex h-full">
      <aside className="flex w-60 shrink-0 flex-col border-r border-line bg-panel">
        <div className="flex items-center gap-2.5 px-5 py-5">
          <div className="grid h-8 w-8 place-items-center rounded-lg bg-accent"><Sparkles size={16} className="text-accent-ink" /></div>
          <div>
            <div className="text-sm font-semibold">Clip Studio</div>
            <div className="text-[11px] text-muted">free clipping, on your PC</div>
          </div>
        </div>
        <nav className="flex-1 space-y-1 px-3">
          {NAV.map((n) => (
            <button
              key={n.id}
              disabled={n.soon}
              onClick={() => setView(n.id)}
              className={cn(
                'flex w-full items-center gap-3 rounded-lg px-3 py-2 text-sm transition-colors cursor-pointer disabled:cursor-default',
                view === n.id ? 'bg-panel-2 text-ink' : 'text-muted hover:text-ink hover:bg-panel-2/60',
                n.soon && 'opacity-50 hover:bg-transparent hover:text-muted'
              )}
            >
              <n.icon size={16} />
              <span className="flex-1 text-left">{n.label}</span>
              {n.id === 'media' && toReview > 0 && <span className="rounded bg-accent/20 px-1.5 text-[11px] text-accent">{toReview}</span>}
              {n.soon && <span className="text-[10px] uppercase tracking-wide">soon</span>}
            </button>
          ))}
        </nav>
        <div className="space-y-2 border-t border-line px-5 py-4 text-xs">
          <div className="text-[11px] uppercase tracking-wide text-muted">AI pickers</div>
          {providers.map((p) => (
            <div key={p.name} className="flex items-center gap-2" title={p.detail}>
              <span className={cn('h-2 w-2 rounded-full', p.available ? 'bg-good' : 'bg-warn')} />
              <span className="capitalize">{p.name}</span>
              <span className="truncate text-muted">{p.available ? 'ready' : 'not set up'}</span>
            </div>
          ))}
          {!providers.length && <div className="text-muted">connecting…</div>}
        </div>
      </aside>

      <main className="flex-1 overflow-y-auto">
        <div className={cn('mx-auto px-8 py-8', view === 'media' ? 'max-w-7xl' : 'max-w-5xl')}>
          <h1 className="mb-6 text-xl font-semibold">{NAV.find((n) => n.id === view)?.label}</h1>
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
          ) : view === 'settings' ? (
            <SettingsView api={api} onSaved={(s) => { setSettings(s); api.status().then((x) => setProviders(x.providers)) }}
              onRestart={() => connect(true)} />
          ) : null}
        </div>
      </main>
    </div>
  )
}
