import { useEffect, useState } from 'react'
import { ArrowDown, ArrowUp, FileText, FolderOpen, RefreshCw, Save } from 'lucide-react'
import type { AppConfig } from '../../../preload/index.d'
import { Api, ProviderStatus, Settings } from '@/lib/api'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardBody, CardHeader, CardTitle } from '@/components/ui/card'
import { Input, Label, Select, Toggle } from '@/components/ui/field'
import { AccountsCard, SlotsInput } from '@/components/Posting'

const PROVIDER_NAMES: Record<string, string> = { claude: 'Claude (Claude Code, your plan)', gemini: 'Gemini Flash (free API)' }

export function SettingsView({ api, onSaved, onRestart, postsTick = 0 }: { api: Api; onSaved: (s: Settings) => void; onRestart: () => void; postsTick?: number }) {
  const [s, setS] = useState<Settings | null>(null)
  const [cfg, setCfg] = useState<AppConfig | null>(null)
  const [providers, setProviders] = useState<ProviderStatus[]>([])
  const [saved, setSaved] = useState('')
  const [autostart, setAutostart] = useState<boolean | null>(null)
  useEffect(() => { window.desktop.getAutostart().then(setAutostart).catch(() => setAutostart(null)) }, [])

  const load = async () => {
    setS(await api.settings())
    setCfg(await window.desktop.getConfig())
    setProviders((await api.status()).providers)
  }
  useEffect(() => {
    load()
  }, [api])

  if (!s || !cfg) return <p className="text-sm text-muted">Loading settings…</p>

  const set = <K extends keyof Settings>(k: K, v: Settings[K]) => setS({ ...s, [k]: v })
  const setR = <K extends keyof Settings['render']>(k: K, v: Settings['render'][K]) => setS({ ...s, render: { ...s.render, [k]: v } })
  const move = (i: number, d: number) => {
    const o = [...s.ai_order]
    const j = i + d
    if (j < 0 || j >= o.length) return
    ;[o[i], o[j]] = [o[j], o[i]]
    set('ai_order', o)
  }

  async function save() {
    const next = await api.saveSettings(s!)
    setS(next)
    onSaved(next)
    setProviders((await api.status()).providers)
    setSaved('Saved')
    setTimeout(() => setSaved(''), 2000)
  }

  async function saveApp() {
    setCfg(await window.desktop.setConfig(cfg!))
    onRestart()
  }

  const status = (name: string) => providers.find((p) => p.name === name)

  return (
    <div className="space-y-5 pb-10">
      <Card>
        <CardHeader><CardTitle>AI clip picking</CardTitle></CardHeader>
        <CardBody className="space-y-5">
          <div>
            <Label hint="Tried top to bottom. If one fails or hits a limit, the next one picks.">Order</Label>
            <div className="space-y-2">
              {s.ai_order.map((name, i) => (
                <div key={name} className="flex items-center gap-3 rounded-lg bg-panel-2 px-3 py-2.5">
                  <span className="w-5 text-xs text-muted">{i + 1}</span>
                  <span className="flex-1 text-sm">{PROVIDER_NAMES[name] ?? name}</span>
                  {status(name) && (
                    <Badge tone={status(name)!.available ? 'good' : 'warn'} className="normal-case">
                      {status(name)!.available ? 'ready' : status(name)!.detail}
                    </Badge>
                  )}
                  <Button size="sm" variant="ghost" onClick={() => move(i, -1)} disabled={i === 0}><ArrowUp size={14} /></Button>
                  <Button size="sm" variant="ghost" onClick={() => move(i, 1)} disabled={i === s.ai_order.length - 1}><ArrowDown size={14} /></Button>
                </div>
              ))}
            </div>
          </div>
          <div className="grid grid-cols-2 gap-4">
            <div>
              <Label hint="Leave empty for Claude Code's default, or e.g. opus, sonnet">Claude model</Label>
              <Input value={s.claude_model} onChange={(e) => set('claude_model', e.target.value)} placeholder="default" />
            </div>
            <div>
              <Label hint="Leave empty to find `claude` automatically">Claude Code path</Label>
              <Input value={s.claude_path} onChange={(e) => set('claude_path', e.target.value)} placeholder="auto" />
            </div>
            <div className="col-span-2">
              <Label hint="Smart: viewer signals (most replayed, chat, loud moments), two passes, scorecard and a critic. Classic: one prompt.">Clip picking</Label>
              <Select value={s.picker}
                onChange={(e) => set('picker', e.target.value as Settings['picker'])}>
                <option value="smart">Smart (recommended)</option>
                <option value="classic">Classic</option>
              </Select>
            </div>
            <div>
              <Label hint="Fast model that skims each 15-minute part for candidates">Claude scout model</Label>
              <Input value={s.claude_scan_model} onChange={(e) => set('claude_scan_model', e.target.value)} placeholder="sonnet" />
            </div>
            <div>
              <Label hint="Ranks the candidates, sets exact start/end and double-checks. Opus is a little sharper but uses about 5 times more of your Claude plan.">Claude final model</Label>
              <Select value={['sonnet', 'opus'].includes(s.claude_final_model) ? s.claude_final_model : 'sonnet'}
                onChange={(e) => set('claude_final_model', e.target.value)}>
                <option value="sonnet">Sonnet (recommended, light on your plan)</option>
                <option value="opus">Opus (best, heavy on your plan)</option>
              </Select>
            </div>
            <div className="col-span-2">
              <Label hint="From aistudio.google.com. Stored only on this computer.">Gemini API key</Label>
              <Input type="password" value={s.gemini_api_key} onChange={(e) => set('gemini_api_key', e.target.value)} placeholder="AIza…" />
            </div>
            <div>
              <Label>Clips per video (default)</Label>
              <Input type="number" min={1} max={20} value={s.num_picks} onChange={(e) => set('num_picks', Number(e.target.value))} />
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <Label>Min length (s)</Label>
                <Input type="number" value={s.min_len} onChange={(e) => set('min_len', Number(e.target.value))} />
              </div>
              <div>
                <Label>Max length (s)</Label>
                <Input type="number" value={s.max_len} onChange={(e) => set('max_len', Number(e.target.value))} />
              </div>
            </div>
          </div>
        </CardBody>
      </Card>

      <Card>
        <CardHeader><CardTitle>Transcription and processing</CardTitle></CardHeader>
        <CardBody className="grid grid-cols-2 gap-4">
          <div>
            <Label hint="Bigger is more accurate but slower">Whisper model</Label>
            <Select value={s.whisper_model} onChange={(e) => set('whisper_model', e.target.value)}>
              {['tiny', 'base', 'small', 'medium', 'large-v3'].map((m) => <option key={m}>{m}</option>)}
            </Select>
          </div>
          <div>
            <Label hint="Forcing it avoids accent mix-ups">Language</Label>
            <Select value={s.language ?? ''} onChange={(e) => set('language', e.target.value || null)}>
              <option value="">Auto-detect</option>
              <option value="en">English</option>
              <option value="fr">French</option>
              <option value="ar">Arabic</option>
              <option value="es">Spanish</option>
            </Select>
          </div>
          <div>
            <Label>Device</Label>
            <Select value={s.device} onChange={(e) => set('device', e.target.value as Settings['device'])}>
              <option value="auto">Auto (GPU if available)</option>
              <option value="cuda">GPU only</option>
              <option value="cpu">CPU only</option>
            </Select>
          </div>
          <div>
            <Label hint="Videos processed at the same time (GPU work still runs one at a time). Restart to apply.">Parallel jobs</Label>
            <Input type="number" min={1} max={4} value={s.parallel_jobs} onChange={(e) => set('parallel_jobs', Number(e.target.value))} />
          </div>
          <div className="col-span-2">
            <Label hint="Never inside Videos/Documents if Windows Controlled Folder Access is on">Work folder</Label>
            <div className="flex gap-2">
              <Input value={s.work_dir} onChange={(e) => set('work_dir', e.target.value)} />
              <Button onClick={async () => { const [p] = await window.desktop.pickFiles('folder'); if (p) set('work_dir', p) }}><FolderOpen size={16} /></Button>
            </div>
          </div>
          <div className="col-span-2">
            <Label hint="Approved clips and their post texts land here, one folder per campaign. Empty = work folder\exports">Export folder</Label>
            <div className="flex gap-2">
              <Input value={s.export_dir} placeholder={`${s.work_dir}\\exports`} onChange={(e) => set('export_dir', e.target.value)} />
              <Button onClick={async () => { const [p] = await window.desktop.pickFiles('folder'); if (p) set('export_dir', p) }}><FolderOpen size={16} /></Button>
            </div>
          </div>
          <div>
            <Label hint="Clips are never deleted. 0 = keep sources forever">Delete source videos after export (days)</Label>
            <Input type="number" min={0} max={365} value={s.cleanup_days} onChange={(e) => set('cleanup_days', Math.max(0, Number(e.target.value) || 0))} />
          </div>
        </CardBody>
      </Card>

      <Card>
        <CardHeader><CardTitle>Default clip style</CardTitle></CardHeader>
        <CardBody className="grid grid-cols-3 gap-4">
          <div>
            <Label>Crop</Label>
            <Select value={s.render.mode} onChange={(e) => setR('mode', e.target.value as Settings['render']['mode'])}>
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
            <Label>Caption font</Label>
            <Input value={s.render.font} onChange={(e) => setR('font', e.target.value)} />
          </div>
          <div>
            <Label>Font size</Label>
            <Input type="number" value={s.render.font_size} onChange={(e) => setR('font_size', Number(e.target.value))} />
          </div>
          <div>
            <Label>Words per caption</Label>
            <Input type="number" min={1} max={6} value={s.render.words} onChange={(e) => setR('words', Number(e.target.value))} />
          </div>
          <div>
            <Label hint="veryfast = quicker export, bigger files">Export speed</Label>
            <Select value={s.render.preset} onChange={(e) => setR('preset', e.target.value)}>
              {['ultrafast', 'veryfast', 'fast', 'medium', 'slow'].map((p) => <option key={p}>{p}</option>)}
            </Select>
          </div>
          <div className="flex flex-col justify-end gap-2.5">
            <Toggle checked={s.render.title} onChange={(v) => setR('title', v)} label="Hook title at top" />
            <Toggle checked={s.render.captions} onChange={(v) => setR('captions', v)} label="Captions" />
            <Toggle checked={s.render.highlight} onChange={(v) => setR('highlight', v)} label="Highlight spoken word" />
          </div>
        </CardBody>
      </Card>

      <Card>
        <CardHeader><CardTitle>Live streams</CardTitle></CardHeader>
        <CardBody className="grid grid-cols-3 gap-4">
          <p className="col-span-3 text-[12px] text-muted">Paste a Twitch or Kick channel link (twitch.tv/name, kick.com/name) in Upload. If the channel is offline the app waits for it, then records on this computer and clips the newest part while it is still live.</p>
          <div>
            <Label hint="How often the newest part is picked and rendered">Clip every (minutes)</Label>
            <Input type="number" min={5} max={60} value={s.live_chunk_min} onChange={(e) => set('live_chunk_min', Number(e.target.value))} />
          </div>
          <div>
            <Label>Clips per part (at most)</Label>
            <Input type="number" min={1} max={10} value={s.live_clips_per_chunk} onChange={(e) => set('live_clips_per_chunk', Number(e.target.value))} />
          </div>
          <div>
            <Label hint="Weaker picks are dropped, so a boring part gives no clips">Minimum AI score</Label>
            <Input type="number" min={0} max={100} value={s.live_min_score} onChange={(e) => set('live_min_score', Number(e.target.value))} />
          </div>
          <div>
            <Label hint="Recording stops after this long, so a forgotten stream can't fill the disk (about 1-3 GB per hour)">Stop after (hours)</Label>
            <Input type="number" min={0.25} max={48} step={0.5} value={s.live_max_hours} onChange={(e) => set('live_max_hours', Number(e.target.value))} />
          </div>
          <div>
            <Label hint="While the channel is offline">Check if live every (minutes)</Label>
            <Input type="number" min={0.5} max={30} value={s.live_check_min} onChange={(e) => set('live_check_min', Number(e.target.value))} />
          </div>
          <div>
            <Label>Recording quality</Label>
            <Select value={s.live_max_height} onChange={(e) => set('live_max_height', Number(e.target.value))}>
              <option value={720}>720p</option>
              <option value={1080}>1080p</option>
              <option value={1440}>1440p</option>
            </Select>
          </div>
        </CardBody>
      </Card>

      <AccountsCard api={api} tick={postsTick} />

      <Card>
        <CardHeader><CardTitle>Posting queue</CardTitle></CardHeader>
        <CardBody className="grid grid-cols-2 gap-4">
          <div>
            <Label hint="Your local time, comma separated. Each account gets one clip per time. A campaign can set its own.">Posting times</Label>
            <SlotsInput value={s.post_slots ?? []} placeholder="14:00, 19:00, 01:00" onChange={(v) => set('post_slots', v)} />
          </div>
          <div className="flex flex-col justify-end gap-2">
            <Toggle checked={!!autostart} onChange={async (v) => setAutostart(await window.desktop.setAutostart(v))} label="Start Clip Studio with Windows" />
            <p className="text-[11px] text-muted">Closing the window keeps the app in the tray so reminders still come. Quit from the tray icon.</p>
          </div>
        </CardBody>
      </Card>

      <div className="flex items-center gap-3">
        <Button variant="primary" onClick={save}><Save size={16} /> Save settings</Button>
        {saved && <span className="text-xs text-good">{saved}</span>}
      </div>

      <Card>
        <CardHeader><CardTitle>Backend (advanced)</CardTitle></CardHeader>
        <CardBody className="grid grid-cols-2 gap-4">
          <div className="col-span-2">
            <Label hint="The conda env `clip` from the v1 setup">Python</Label>
            <div className="flex gap-2">
              <Input value={cfg.pythonPath} onChange={(e) => setCfg({ ...cfg, pythonPath: e.target.value })} />
              <Button onClick={async () => { const [p] = await window.desktop.pickFiles('python'); if (p) setCfg({ ...cfg, pythonPath: p }) }}><FolderOpen size={16} /></Button>
            </div>
          </div>
          <div>
            <Label>Backend folder</Label>
            <Input value={cfg.backendDir} onChange={(e) => setCfg({ ...cfg, backendDir: e.target.value })} />
          </div>
          <div>
            <Label>Port</Label>
            <Input type="number" value={cfg.port} onChange={(e) => setCfg({ ...cfg, port: Number(e.target.value) })} />
          </div>
          <div className="col-span-2 flex gap-2">
            <Button onClick={saveApp}><RefreshCw size={16} /> Save and restart backend</Button>
            <Button variant="ghost" onClick={() => window.desktop.openLog()}><FileText size={16} /> Open backend log</Button>
          </div>
        </CardBody>
      </Card>
    </div>
  )
}
