import { useEffect, useRef, useState } from 'react'
import { AlertTriangle, CloudCheck, FileText, ImagePlus, Loader2, Sparkles, Trash2, X } from 'lucide-react'
import { ALL_PLATFORMS, Api, Campaign, CampaignRules, EMPTY_PLATFORM_RULES, LogoPos, Platform, PlatformRules, Strictness, TRANSITIONS, Transition } from '@/lib/api'
import { cn } from '@/lib/utils'
import { toast } from '@/lib/toast'
import { Button } from '@/components/ui/button'
import { Card, CardBody, CardHeader, CardTitle } from '@/components/ui/card'
import { CampaignPostingCard, PLATFORM_LABEL } from '@/components/Posting'
import { LogoPlacer, LogoPlacerDialog } from '@/components/LogoPlacer'
import { Input, Label, Select, Textarea } from '@/components/ui/field'

const IMAGE_EXT = /\.(png|jpe?g|webp)$/i

/** One item per line. Keeps its own text while typing so new lines aren't eaten. */
function ListInput({ value, onChange, placeholder, rows = 2 }: {
  value: string[]; onChange: (v: string[]) => void; placeholder?: string; rows?: number
}) {
  const [text, setText] = useState(value.join('\n'))
  const focused = useRef(false)
  useEffect(() => { if (!focused.current) setText(value.join('\n')) }, [value])
  return (
    <Textarea rows={rows} value={text} placeholder={placeholder}
      onFocus={() => { focused.current = true }}
      onBlur={() => { focused.current = false; setText(value.join('\n')) }}
      onChange={(e) => {
        setText(e.target.value)
        onChange(e.target.value.split('\n').map((s) => s.trim()).filter(Boolean))
      }} />
  )
}

function TriState({ value, onChange, yes, no }: { value: boolean | null; onChange: (v: boolean | null) => void; yes: string; no: string }) {
  return (
    <Select value={value === null ? '' : value ? 'yes' : 'no'}
      onChange={(e) => onChange(e.target.value === '' ? null : e.target.value === 'yes')}>
      <option value="">Rules don't say (use Settings)</option>
      <option value="yes">{yes}</option>
      <option value="no">{no}</option>
    </Select>
  )
}

const numOrNull = (v: string) => (v === '' ? null : Math.max(1, Math.round(Number(v)) || 1))

const POSITIONS: { id: LogoPos; label: string; cls: string }[] = [
  { id: 'tl', label: 'Top left', cls: 'top-[3%] left-[4%]' },
  { id: 'tr', label: 'Top right', cls: 'top-[3%] right-[4%]' },
  { id: 'bl', label: 'Bottom left', cls: 'bottom-[9%] left-[4%]' },
  { id: 'br', label: 'Bottom right', cls: 'bottom-[9%] right-[4%]' }
]

function LogoCard({ api, campaign, rules, setRules }: {
  api: Api; campaign: Campaign; rules: CampaignRules; setRules: (r: CampaignRules) => void
}) {
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [drag, setDrag] = useState(false)
  const [big, setBig] = useState(false)

  async function upload(path: string | undefined) {
    if (!path) return
    setErr(null)
    setBusy(true)
    try {
      await api.setLogo(campaign.id, path)
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  const custom = rules.logo_x != null && rules.logo_y != null
  const pos = POSITIONS.find((p) => p.id === rules.logo_position) ?? POSITIONS[1]
  return (
    <Card className={cn(drag && 'border-accent ring-2 ring-accent/30')}
      onDragOver={(e) => { e.preventDefault(); setDrag(true) }}
      onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setDrag(false) }}
      onDrop={(e) => {
        e.preventDefault(); setDrag(false)
        const f = Array.from(e.dataTransfer.files).find((x) => IMAGE_EXT.test(x.name))
        if (f) upload(window.desktop.pathForFile(f)); else setErr('Drop a PNG, JPG or WEBP image')
      }}>
      <CardHeader className="flex items-center gap-3">
        <span className="grid h-6 w-6 shrink-0 place-items-center rounded-full bg-accent/20 text-xs font-bold text-accent">4</span>
        <CardTitle>Logo & watermark</CardTitle>
        <span className="ml-auto text-xs text-muted">Shown on every clip of this campaign</span>
      </CardHeader>
      <CardBody className="grid grid-cols-[auto_1fr] gap-5">
        <div className="space-y-1.5">
          <LogoPlacer api={api} campaign={campaign} rules={rules} setRules={setRules} height={300} onExpand={() => setBig(true)} />
          <button onClick={() => setBig(true)} className="w-full text-center text-[11px] text-muted hover:text-ink cursor-pointer">Open large preview</button>
          {big && <LogoPlacerDialog api={api} campaign={campaign} rules={rules} setRules={setRules} onClose={() => setBig(false)} />}
        </div>
        <div className="space-y-4">
          {rules.logo_required && !campaign.logo_path && (
            <p className="flex items-center gap-2 rounded-md bg-warn/10 px-3 py-2 text-xs text-warn">
              <AlertTriangle size={14} /> The rules ask for a logo on every clip. Add it here.
            </p>
          )}
          <div className="flex flex-wrap gap-2">
            <Button size="sm" disabled={busy} onClick={async () => upload((await window.desktop.pickFiles('image'))[0])}>
              {busy ? <Loader2 size={14} className="animate-spin" /> : <ImagePlus size={14} />}
              {campaign.logo_path ? 'Replace' : 'Add logo'}
            </Button>
            {campaign.logo_path && (
              <Button size="sm" variant="ghost" onClick={() => api.removeLogo(campaign.id)}><X size={14} /> Remove</Button>
            )}
            <span className="self-center text-[11px] text-muted">or drop an image here · PNG with transparency looks best</span>
          </div>
          <div>
            <Label hint="Or drag the logo on the frame and pull a corner to resize it">Position{custom ? ' · your own spot' : ''}</Label>
            <div className="grid grid-cols-4 gap-1.5">
              {POSITIONS.map((p) => (
                <button key={p.id} onClick={() => setRules({ ...rules, logo_position: p.id, logo_x: null, logo_y: null })}
                  className={cn('rounded-md border px-2 py-1.5 text-xs cursor-pointer',
                    !custom && p.id === pos.id ? 'border-accent bg-accent/15 text-accent' : 'border-line text-muted hover:text-ink')}>
                  {p.label}
                </button>
              ))}
            </div>
          </div>
          <div className="grid grid-cols-2 gap-4">
            <div>
              <Label>Size · {Math.round(rules.logo_scale * 100)}% of width</Label>
              <input type="range" min={3} max={60} value={Math.round(rules.logo_scale * 100)} className="w-full accent-[var(--color-accent)]"
                onChange={(e) => setRules({ ...rules, logo_scale: Number(e.target.value) / 100 })} />
            </div>
            <div>
              <Label>Opacity · {Math.round(rules.logo_opacity * 100)}%</Label>
              <input type="range" min={20} max={100} value={Math.round(rules.logo_opacity * 100)} className="w-full accent-[var(--color-accent)]"
                onChange={(e) => setRules({ ...rules, logo_opacity: Number(e.target.value) / 100 })} />
            </div>
          </div>
          <div className="space-y-3 border-t border-line pt-4">
            <div>
              <Label hint="Small text burned on every clip, e.g. a username. Leave empty for none.">Text watermark</Label>
              <Input value={rules.watermark_text ?? ''} placeholder="e.g. mybrand" onChange={(e) => setRules({ ...rules, watermark_text: e.target.value })} />
            </div>
            {!!rules.watermark_text && (
              <div className="grid grid-cols-3 gap-4">
                <div>
                  <Label>Opacity · {Math.round((rules.watermark_opacity ?? 0.35) * 100)}%</Label>
                  <input type="range" min={10} max={100} value={Math.round((rules.watermark_opacity ?? 0.35) * 100)} className="w-full accent-[var(--color-accent)]"
                    onChange={(e) => setRules({ ...rules, watermark_opacity: Number(e.target.value) / 100 })} />
                </div>
                <div>
                  <Label>Size · {((rules.watermark_size ?? 0.022) * 100).toFixed(1)}% of height</Label>
                  <input type="range" min={10} max={60} value={Math.round((rules.watermark_size ?? 0.022) * 1000)} className="w-full accent-[var(--color-accent)]"
                    onChange={(e) => setRules({ ...rules, watermark_size: Number(e.target.value) / 1000 })} />
                </div>
                <div>
                  <Label>Position</Label>
                  <Select value={rules.watermark_position ?? 'bottom'} onChange={(e) => setRules({ ...rules, watermark_position: e.target.value as 'bottom' | 'top' })}>
                    <option value="bottom">Bottom</option>
                    <option value="top">Top</option>
                  </Select>
                </div>
              </div>
            )}
          </div>
          {err && <p className="text-xs text-bad">{err}</p>}
        </div>
      </CardBody>
    </Card>
  )
}

const STRICTNESS: { id: Strictness; label: string }[] = [
  { id: 'strict', label: 'Strict: safe for work only' },
  { id: 'normal', label: 'Normal' },
  { id: 'relaxed', label: 'Relaxed: edgier clips are fine' }
]

/** Where the clips go, and the caption rules / strictness of each of those platforms. */
function PlatformsCard({ rules, setRules }: { rules: CampaignRules; setRules: (r: CampaignRules) => void }) {
  const picked = rules.platforms ?? []
  const shown = picked.length ? picked : ALL_PLATFORMS
  const [open, setOpen] = useState<Platform>(shown[0])
  const cur = shown.includes(open) ? open : shown[0]
  const pr: PlatformRules = { ...EMPTY_PLATFORM_RULES, ...(rules.platform_rules?.[cur] ?? {}) }
  const setPr = (patch: Partial<PlatformRules>) =>
    setRules({ ...rules, platform_rules: { ...(rules.platform_rules ?? {}), [cur]: { ...pr, ...patch } } })
  const toggle = (p: Platform) => {
    const on = picked.includes(p)
    const next = ALL_PLATFORMS.filter((x) => (x === p ? !on : picked.includes(x)))
    setRules({ ...rules, platforms: next })
  }
  return (
    <Card>
      <CardHeader className="flex items-center gap-3">
        <span className="grid h-6 w-6 shrink-0 place-items-center rounded-full bg-accent/20 text-xs font-bold text-accent">3</span>
        <CardTitle>Platforms</CardTitle>
        <span className="ml-auto text-xs text-muted">Every clip gets a version and post text for each one</span>
      </CardHeader>
      <CardBody className="space-y-4">
        <div>
          <Label hint={picked.length ? 'Untick a platform on a single clip in its Post tab' : 'None ticked = all platforms'}>Clips go to</Label>
          <div className="flex flex-wrap gap-1.5">
            {ALL_PLATFORMS.map((p) => (
              <button key={p} onClick={() => toggle(p)}
                className={cn('rounded-full border px-3 py-1 text-xs cursor-pointer',
                  picked.includes(p) ? 'border-accent bg-accent/15 text-ink' : 'border-line text-muted hover:text-ink')}>
                {PLATFORM_LABEL[p]}
              </button>
            ))}
          </div>
        </div>
        <label className="flex items-center gap-2 text-sm cursor-pointer">
          <input type="checkbox" checked={!!rules.key_names} onChange={(e) => setRules({ ...rules, key_names: e.target.checked })} className="accent-[var(--color-accent)]" />
          Post texts must name the people / show in the video (found per project, you can edit them)
        </label>
        <div className="rounded-lg border border-line">
          <div className="flex border-b border-line">
            {shown.map((p) => (
              <button key={p} onClick={() => setOpen(p)}
                className={cn('px-3.5 py-2 text-xs cursor-pointer', p === cur ? 'border-b-2 border-accent text-ink' : 'text-muted hover:text-ink')}>
                {PLATFORM_LABEL[p]}
                {(rules.platform_rules?.[p]?.strictness ?? 'normal') === 'strict' && <span className="ml-1 text-warn">●</span>}
              </button>
            ))}
            <span className="ml-auto self-center pr-3 text-[11px] text-muted">Only for {PLATFORM_LABEL[cur]}, on top of step 2</span>
          </div>
          <div className="grid grid-cols-2 gap-3 p-3">
            <div>
              <Label hint="One per line, only in this platform's post text">Must tag</Label>
              <ListInput value={pr.mentions} onChange={(v) => setPr({ mentions: v })} placeholder="@handle" />
            </div>
            <div>
              <Label hint="One per line">Hashtags</Label>
              <ListInput value={pr.hashtags} onChange={(v) => setPr({ hashtags: v })} placeholder="#tag" />
            </div>
            <div>
              <Label hint="One per line, words this platform flags">Words to avoid</Label>
              <ListInput value={pr.banned} onChange={(v) => setPr({ banned: v })} placeholder="link&#10;follow" />
            </div>
            <div>
              <Label hint="One per line">Other rules</Label>
              <ListInput value={pr.notes} onChange={(v) => setPr({ notes: v })} placeholder="Captions required" />
            </div>
            <div>
              <Label hint="Strict: the AI flags clips that aren't safe for work and holds them back here">Content</Label>
              <Select value={pr.strictness} onChange={(e) => setPr({ strictness: e.target.value as Strictness })}>
                {STRICTNESS.map((x) => <option key={x.id} value={x.id}>{x.label}</option>)}
              </Select>
            </div>
            {cur === 'x' && (
              <div>
                <Label hint="What video goes to X">Clip format on X</Label>
                <Select value={rules.x_style ?? 'vertical'} onChange={(e) => setRules({ ...rules, x_style: e.target.value as 'headline' | 'vertical' })}>
                  <option value="vertical">Same vertical 9:16 clip</option>
                  <option value="headline">Headline post (4:5): hook title bar on top, whole video below</option>
                </Select>
              </div>
            )}
          </div>
        </div>
      </CardBody>
    </Card>
  )
}

/** Rules (pasted or PDF, read by the AI into a checklist you confirm) and logo of one campaign. */
export function CampaignSettings({ api, campaign, onDelete }: { api: Api; campaign: Campaign; onDelete: () => void }) {
  const [name, setName] = useState(campaign.name)
  const [rulesText, setRulesText] = useState(campaign.rules_text)
  const [rules, setRules] = useState<CampaignRules>(campaign.rules)
  const [pdf, setPdf] = useState('')
  const [reading, setReading] = useState(false)
  const [saving, setSaving] = useState<'idle' | 'saving' | 'saved'>('idle')
  const [fromAi, setFromAi] = useState(false)

  // the change waiting for its auto-save: sent at once if you open another campaign first
  const pending = useRef<{ id: number; body: Parameters<Api['editCampaign']>[1] } | null>(null)

  // a different campaign was opened: reset the form
  useEffect(() => {
    setName(campaign.name); setRulesText(campaign.rules_text); setRules(campaign.rules)
    setPdf(''); setFromAi(false); setSaving('idle')
    return () => {
      const p = pending.current
      pending.current = null
      if (p) api.editCampaign(p.id, p.body).catch((e) => toast.error(e))
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [campaign.id])

  const dirty = name !== campaign.name || rulesText !== campaign.rules_text || JSON.stringify(rules) !== JSON.stringify(campaign.rules)
  const set = <K extends keyof CampaignRules>(k: K, v: CampaignRules[K]) => setRules({ ...rules, [k]: v })

  async function read() {
    setReading(true)
    try {
      const r = await api.readRules(campaign.id, rulesText, pdf)
      // keep the logo look you already chose unless the rules name a position
      setRules({ ...r.rules, logo_scale: rules.logo_scale, logo_opacity: rules.logo_opacity, logo_x: rules.logo_x, logo_y: rules.logo_y })
      setRulesText(r.rules_text)
      setPdf('')
      setFromAi(true)
      toast('The AI read the rules. Check step 2: it is saved already, change anything that looks wrong.')
    } catch (e) {
      toast.error(e)
    } finally {
      setReading(false)
    }
  }

  // saved by itself a moment after each change, like the clip editor
  useEffect(() => {
    if (!dirty) return
    const job = { id: campaign.id, body: { name: name.trim() || campaign.name, rules_text: rulesText, rules } }
    pending.current = job
    const t = setTimeout(async () => {
      if (pending.current !== job) return
      pending.current = null
      setSaving('saving')
      try {
        await api.editCampaign(job.id, job.body)
        setSaving('saved')
      } catch (e) {
        setSaving('idle')
        toast.error(e)
      }
    }, 800)
    return () => clearTimeout(t)
  }, [name, rulesText, rules]) // eslint-disable-line react-hooks/exhaustive-deps

  const Step = ({ n, title, hint }: { n: number; title: string; hint?: string }) => (
    <CardHeader className="flex items-center gap-3">
      <span className="grid h-6 w-6 shrink-0 place-items-center rounded-full bg-accent/20 text-xs font-bold text-accent">{n}</span>
      <CardTitle>{title}</CardTitle>
      {hint && <span className="ml-auto text-xs text-muted">{hint}</span>}
    </CardHeader>
  )

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-end text-xs text-muted">
        {saving === 'saving' ? <span className="flex items-center gap-1.5"><Loader2 size={12} className="animate-spin" /> Saving…</span>
          : saving === 'saved' ? <span className="flex items-center gap-1.5"><CloudCheck size={13} className="text-good" /> Saved. New clips use it.</span>
          : 'Changes save by themselves'}
      </div>
      <Card>
        <Step n={1} title="Paste the rules" hint="Paste them or attach the PDF, then let the AI read them" />
        <CardBody className="space-y-3">
          <div>
            <Label>Campaign name</Label>
            <Input value={name} onChange={(e) => setName(e.target.value)} />
          </div>
          <Textarea rows={5} value={rulesText} onChange={(e) => setRulesText(e.target.value)}
            placeholder="Paste the campaign rules here (length, logo, captions, what to clip, what's banned…)" />
          <div className="flex flex-wrap items-center gap-2">
            <Button size="sm" onClick={async () => setPdf((await window.desktop.pickFiles('pdf'))[0] ?? pdf)}>
              <FileText size={14} /> {pdf ? 'Change PDF' : 'Attach PDF'}
            </Button>
            {pdf && <span className="flex items-center gap-1 rounded-md bg-panel-2 px-2 py-1 text-xs">{pdf.split(/[\\/]/).pop()}
              <button className="cursor-pointer text-muted hover:text-ink" onClick={() => setPdf('')}><X size={12} /></button></span>}
            <Button size="sm" variant="primary" className="ml-auto" disabled={reading || (!rulesText.trim() && !pdf)} onClick={read}>
              {reading ? <Loader2 size={14} className="animate-spin" /> : <Sparkles size={14} />} {reading ? 'Reading…' : 'Read rules with AI'}
            </Button>
          </div>
        </CardBody>
      </Card>

      <Card className={cn(fromAi && 'border-accent/50')}>
        <Step n={2} title="Check what the AI read" hint={fromAi ? 'Just filled by the AI: check each field' : 'Clips follow these settings'} />
        <CardBody className="space-y-4">
          <div>
            <Label>Summary</Label>
            <Input value={rules.summary} onChange={(e) => set('summary', e.target.value)} placeholder="One line about the campaign" />
          </div>
          <div className="grid grid-cols-4 gap-3">
            <div>
              <Label>Min length (s)</Label>
              <Input type="number" value={rules.min_len ?? ''} placeholder="Settings" onChange={(e) => set('min_len', numOrNull(e.target.value))} />
            </div>
            <div>
              <Label>Max length (s)</Label>
              <Input type="number" value={rules.max_len ?? ''} placeholder="Settings" onChange={(e) => set('max_len', numOrNull(e.target.value))} />
            </div>
            <div>
              <Label>Clips per video</Label>
              <Input type="number" value={rules.num_picks ?? ''} placeholder="Settings" onChange={(e) => set('num_picks', numOrNull(e.target.value))} />
            </div>
            <div>
              <Label>Language</Label>
              <Select value={rules.language ?? ''} onChange={(e) => set('language', e.target.value || null)}>
                <option value="">Any</option>
                <option value="en">English</option>
                <option value="fr">French</option>
                <option value="ar">Arabic</option>
                <option value="es">Spanish</option>
              </Select>
            </div>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <Label>Captions</Label>
              <TriState value={rules.captions} onChange={(v) => set('captions', v)} yes="Required" no="Not allowed" />
            </div>
            <div>
              <Label>Hook title at the top</Label>
              <TriState value={rules.hook_title} onChange={(v) => set('hook_title', v)} yes="Show it" no="Not allowed" />
            </div>
            <div>
              <Label hint="e.g. 🦐⭐ Fitness routine">Emoji hook</Label>
              <TriState value={rules.hook_emoji ?? null} onChange={(v) => set('hook_emoji', v)} yes="Start hooks with 1-2 emojis" no="No emojis" />
            </div>
            <div>
              <Label hint="Between the moments of an edit (the AI may pick others; each cut stays editable)">Edit transitions</Label>
              <Select value={rules.transition ?? 'fade'} onChange={(e) => set('transition', e.target.value as Transition)}>
                {TRANSITIONS.map((t) => <option key={t.id} value={t.id}>{t.label}</option>)}
              </Select>
            </div>
            <div>
              <Label hint="Zoom punches + whoosh sounds by default">Dynamic editing</Label>
              <TriState value={rules.dynamic ?? null} onChange={(v) => set('dynamic', v)} yes="Yes, make it dynamic" no="Keep it plain" />
            </div>
            <div className="col-span-2">
              <Label hint="Tracks from your music folder, quieter while people talk">
                Background music {rules.music_volume != null ? `· ${rules.music_volume}%` : ''}
              </Label>
              <div className="flex items-center gap-3">
                <label className="flex shrink-0 items-center gap-2 text-sm cursor-pointer">
                  <input type="checkbox" className="accent-[var(--color-accent)]" checked={rules.music_volume != null}
                    onChange={(e) => set('music_volume', e.target.checked ? 20 : null)} /> Add music
                </label>
                {rules.music_volume != null && (
                  <input type="range" min={5} max={60} value={rules.music_volume} className="w-full accent-[var(--color-accent)]"
                    onChange={(e) => set('music_volume', Number(e.target.value))} />
                )}
                {rules.music_volume == null && <span className="text-xs text-muted">Rules don't say (each clip's Motion tab decides)</span>}
              </div>
            </div>
          </div>
          <div>
            <Label hint="Told to the AI when it picks moments">What to clip</Label>
            <Textarea rows={2} value={rules.picking_guidance} onChange={(e) => set('picking_guidance', e.target.value)}
              placeholder="e.g. only moments about the product, funny reactions, business advice…" />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <Label hint="One per line, the AI avoids these">Not allowed</Label>
              <ListInput value={rules.banned} onChange={(v) => set('banned', v)} placeholder="politics&#10;competitor names" />
            </div>
            <div>
              <Label hint="One per line, in every post text on every platform">Must mention / tag</Label>
              <ListInput value={rules.required_mentions} onChange={(v) => set('required_mentions', v)} placeholder="@brand" />
            </div>
            <div>
              <Label hint="One per line, used for post captions later">Hashtags</Label>
              <ListInput value={rules.hashtags} onChange={(v) => set('hashtags', v)} placeholder="#brand" />
            </div>
            <div>
              <Label hint="One per line">Other rules</Label>
              <ListInput value={rules.other_rules} onChange={(v) => set('other_rules', v)} placeholder="Post within 24h of the video" />
            </div>
          </div>
          <label className="flex items-center gap-2 text-sm cursor-pointer">
            <input type="checkbox" checked={rules.logo_required} onChange={(e) => set('logo_required', e.target.checked)} className="accent-[var(--color-accent)]" />
            The rules require a logo on every clip
          </label>
        </CardBody>
      </Card>

      <PlatformsCard rules={rules} setRules={setRules} />
      <LogoCard api={api} campaign={campaign} rules={rules} setRules={setRules} />
      <CampaignPostingCard api={api} campaign={campaign} />

      <div className="flex justify-end pb-4">
        <Button variant="danger" onClick={onDelete}><Trash2 size={15} /> Delete campaign</Button>
      </div>
    </div>
  )
}
