import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle, ArrowLeft, Blend, Captions, Clapperboard, Check, ChevronDown, ChevronLeft, ChevronRight, CloudCheck, Copy, Film,
  Image as ImageIcon, Layers, LayoutPanelTop, Loader2, MessageSquareText, Music, Palette, Redo2, RotateCcw, Scissors, Sparkles, Type, Undo2, Wand2, X
} from 'lucide-react'
import { ACTIVE, Api, CaptionLine, CaptionStyle, Clip, ClipEdit, ClipLayout, ClipLook, EditKind, EditPart, Framing, Job, JoinTransition, Loudness, Overlay, Segment, SilenceStrength, Transition, editTotal } from '@/lib/api'
import { cn } from '@/lib/utils'
import { CLIP_STATUS } from '@/lib/status'
import { toast } from '@/lib/toast'
import { Skeleton } from '@/components/ui/skeleton'
import { Badge } from '@/components/ui/badge'
import { Scorecard } from '@/components/Scorecard'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/field'
import { Timeline } from '@/components/Timeline'
import { ClipTimeline, isCut, piecesOf, uncut } from '@/components/ClipTimeline'
import { PlatformsPanel, RuleChecks } from '@/components/Publish'
import { KindToggle, MomentStrip, editProblem, newPart } from '@/components/MomentStrip'
import { CaptionsPanel } from '@/components/editor/CaptionsPanel'
import { Choice } from '@/components/editor/controls'
import { CutTextPanel, wordCut } from '@/components/editor/CutTextPanel'
import { TransitionsPanel } from '@/components/editor/TransitionsPanel'
import { Join, joinPlan, keepRanges } from '@/lib/transitions'
import { useFonts, usePresets } from '@/components/editor/hooks'
import { ImagesPanel } from '@/components/editor/ImagesPanel'
import { LayoutPanel } from '@/components/editor/LayoutPanel'
import { LivePreview } from '@/components/editor/LivePreview'
import { MotionPanel } from '@/components/editor/MotionPanel'
import { StylePanel } from '@/components/editor/StylePanel'
import { ColorPanel, PiecePanel, SoundPanel, TextPanel } from '@/components/editor/FinishingPanels'
import { BRollPanel } from '@/components/editor/BRollPanel'
import { outLength } from '@/lib/finishing'
import { autoCuts, clipCuts, isRestored, paddedRange, rechunk, SILENCE } from '@/lib/captions'
import { MotionPreview, pickMusic } from '@/lib/motion'

/** Everything you can change on a clip. Edited live, saved on its own, built into a video on export. */
interface Doc {
  start: number; end: number; title: string
  style: CaptionStyle; lines: CaptionLine[]; layout: ClipLayout; overlays: Overlay[]
}
type Tab = 'clip' | 'transitions' | 'style' | 'captions' | 'text' | 'layout' | 'images' | 'broll' | 'motion' | 'post'

const TABS: { id: Tab; label: string; icon: typeof Film }[] = [
  { id: 'clip', label: 'Clip', icon: Scissors },
  { id: 'transitions', label: 'Transitions', icon: Blend },
  { id: 'style', label: 'Style', icon: Palette },
  { id: 'captions', label: 'Captions', icon: Captions },
  { id: 'text', label: 'Text', icon: Type },
  { id: 'layout', label: 'Layout', icon: LayoutPanelTop },
  { id: 'images', label: 'Images', icon: ImageIcon },
  { id: 'broll', label: 'B-roll', icon: Clapperboard },
  { id: 'motion', label: 'Motion', icon: Music },
  { id: 'post', label: 'Platforms', icon: MessageSquareText }
]

/** True until the Post tab's "each platform has its own tab" tip is dismissed. */
function newPlatformTabs() {
  try { return !localStorage.getItem('cs.tip.platform-tabs') } catch { return false }
}


type Range = [number, number]
/** True while typing in a field (a ticked checkbox or a button still lets the editor's shortcuts work). */
const typing = (t: EventTarget | null) => !!(t as HTMLElement | null)?.closest?.(
  'textarea, select, [contenteditable="true"], input:not([type="checkbox"]):not([type="radio"]):not([type="range"]):not([type="color"])')
const STRENGTH_LABEL: Record<SilenceStrength, string> = { gentle: 'Gentle', normal: 'Normal', tight: 'Tight' }

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b)
const texts = (l: CaptionLine[]) => l.map((x) => x.text)

function docOf(c: Clip, l: ClipLook): Doc {
  return { start: c.start, end: c.end, title: c.title, style: l.style, lines: l.captions, layout: l.layout, overlays: l.overlays }
}

/** The changes between what is saved and what is on screen, as a PATCH body. */
function patchOf(saved: Doc, now: Doc) {
  const p: Parameters<Api['editClip']>[1] = {}
  if (Math.abs(saved.start - now.start) > 0.04 || Math.abs(saved.end - now.end) > 0.04) { p.start = now.start; p.end = now.end }
  if (saved.title !== now.title) p.title = now.title
  if (!same(saved.style, now.style)) p.style = now.style
  if (!same(texts(saved.lines), texts(now.lines))) p.captions = now.lines.map(({ s, e, text }) => ({ s, e, text }))
  if (!same(saved.layout, now.layout)) p.layout = now.layout
  if (!same(saved.overlays, now.overlays)) p.overlays = now.overlays
  return Object.keys(p).length ? p : null
}

/** Preview width that fits the column it sits in: as tall as the window allows, never wider than the column. */
function usePreviewWidth() {
  const [el, ref] = useState<HTMLDivElement | null>(null) // callback ref: the box appears after the clip loads
  const [w, setW] = useState(300)
  useEffect(() => {
    if (!el) return
    const ro = new ResizeObserver(() => {
      const r = el.getBoundingClientRect()
      // room left for the stage padding, the play bar (~28px) and the trim bar (~90px) under the preview
      setW(Math.max(200, Math.min(r.width - 56, Math.floor((r.height - 190) * 9 / 16))))
    })
    ro.observe(el)
    return () => ro.disconnect()
  }, [el])
  return [ref, w] as const
}

/**
 * Full-screen editor for one clip, with ◀ ▶ through the clips you opened it from (ranked by score).
 * Every change shows in the preview at once and is saved by itself; Undo steps back.
 */
export function ClipEditorView({ api, jobs, list, clipId, logoVersion, tick, onOpen, onBack }: {
  api: Api; jobs: Job[]; list: number[]; clipId: number; logoVersion?: number; tick: number
  onOpen: (clipId: number, list: number[]) => void; onBack: () => void
}) {
  const [clip, setClip] = useState<Clip | null>(null)
  const [jobClips, setJobClips] = useState<Clip[]>([])
  const [look, setLook] = useState<ClipLook | null>(null)
  const [doc, setDocState] = useState<Doc | null>(null)
  const saved = useRef<Doc | null>(null)
  const docOwner = useRef<number | null>(null) // the clip `saved` and the doc belong to
  const history = useRef<{ stack: Doc[]; redo: Doc[]; at: number; key: string }>({ stack: [], redo: [], at: 0, key: '' })
  const [, bump] = useState(0)
  const [saving, setSaving] = useState<'idle' | 'saving' | 'saved' | 'error'>('idle')
  const [busy, setBusy] = useState<string | null>(null)
  const [tab, setTab] = useState<Tab>('clip')
  const [titles, setTitles] = useState<string[]>([])
  const [selOverlay, setSelOverlay] = useState<number | null>(null)
  const [source, setSource] = useState(false)
  const [segments, setSegments] = useState<Segment[]>([])
  const [more, setMore] = useState(3)
  const [playhead, setPlayhead] = useState(0)
  const srcVideo = useRef<HTMLVideoElement>(null)
  const fonts = useFonts(api)
  const presets = usePresets(api)
  const [previewBox, width] = usePreviewWidth()

  const job = jobs.find((j) => j.id === clip?.job_id) ?? null
  // the video this clip is cut from: the project's source, or an edit's own stitched video
  const media = useMemo(() => (clip ? api.media(clip) : null),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [api, clip?.id, clip?.job_id, JSON.stringify(clip?.edit?.parts ?? null)])
  // edits: the moments being changed (applied together), and picking moments on the original video
  const [editDraft, setEditDraft] = useState<ClipEdit | null>(null)
  const [collect, setCollect] = useState<null | 'new' | 'add'>(null) // a drag on the timeline adds a moment
  const [picked, setPicked] = useState<EditPart[]>([])                 // moments of a new edit
  const [newKind, setNewKind] = useState<EditKind>('compilation')
  const [editBan, setEditBan] = useState<string | null>(null)
  // the Original video panel can show another video of the same campaign (moments for an edit)
  const [srcJobId, setSrcJobId] = useState<number | null>(null)
  const siblings = useMemo(() => (job ? jobs.filter((j) => j.campaign_id === job.campaign_id && j.status === 'done' && (j.duration ?? 0) > 0) : []), [jobs, job])
  const sj = (srcJobId != null && jobs.find((j) => j.id === srcJobId)) || job
  const [srcClips, setSrcClips] = useState<Clip[]>([])
  const shortName = (jid: number) => { const t = jobs.find((j) => j.id === jid)?.title || 'other video'; return t.length > 18 ? t.slice(0, 17) + '…' : t }
  const pos = list.indexOf(clipId)
  const editable = !!clip && !['pending', 'rendering'].includes(clip.status)

  // ------------------------------------------------------------------ loading
  const loadJob = useCallback(async (jobId: number) => {
    const j = await api.job(jobId)
    setJobClips(j.clips)
    const c = j.clips.find((x) => x.id === clipId)
    if (c) setClip(c)
    return c
  }, [api, clipId])

  useEffect(() => {
    let stale = false
    setClip(null); setLook(null); setDocState(null); saved.current = null; docOwner.current = null
    history.current = { stack: [], redo: [], at: 0, key: '' }
    setTitles([]); setSelOverlay(null); setSaving('idle')
    ;(async () => {
      const c = await loadJob((await api.clip(clipId)).job_id)
      if (stale || !c || ['pending', 'rendering'].includes(c.status)) return
      const l = await api.look(clipId)
      if (stale) return
      setLook(l)
      const d = docOf(c, l)
      saved.current = d; docOwner.current = c.id
      setDocState(d)
    })().catch((e) => !stale && toast.error(e))
    return () => { stale = true }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, clipId])

  // live updates from the backend (status, rule checks, post texts); the doc on screen stays as it is
  useEffect(() => {
    if (!clip) return
    loadJob(clip.job_id).then(async (c) => {
      if (c && !look && !['pending', 'rendering'].includes(c.status)) { // finished processing while open
        const l = await api.look(c.id)
        setLook(l); const d = docOf(c, l); saved.current = d; docOwner.current = c.id; setDocState(d)
      }
    }).catch(() => {})
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tick])

  // ------------------------------------------------------------------ editing + undo
  const change = useCallback((p: Partial<Doc>, key = Object.keys(p).join()) => {
    setDocState((d) => {
      if (!d) return d
      const h = history.current
      const now = Date.now()
      if (now - h.at > 800 || h.key !== key) { h.stack.push(d); if (h.stack.length > 100) h.stack.shift() }
      h.at = now; h.key = key
      h.redo = []
      return { ...d, ...p }
    })
    bump((n) => n + 1)
  }, [])

  // words per line regroups the caption lines at once, so the preview shows it straight away.
  // Automatic captions stay automatic (the export regroups them the same way); edited ones are saved regrouped.
  const changeStyle = (st: CaptionStyle) => {
    if (!doc || st.words === doc.style.words) { change({ style: st }); return }
    const lines = rechunk(doc.lines, st.words)
    if (look && !look.edited && saved.current) saved.current = { ...saved.current, lines }
    change({ style: st, lines }, 'style')
  }

  const undo = useCallback(() => {
    const h = history.current
    const prev = h.stack.pop()
    if (prev && docRef.current) { h.redo.push(docRef.current); h.key = ''; setDocState(prev); bump((n) => n + 1) }
  }, [])
  const redo = useCallback(() => {
    const h = history.current
    const next = h.redo.pop()
    if (next && docRef.current) { h.stack.push(docRef.current); h.key = ''; setDocState(next); bump((n) => n + 1) }
  }, [])

  // ------------------------------------------------------------------ auto-save
  const docRef = useRef(doc)
  docRef.current = doc
  const inFlight = useRef<Promise<void> | null>(null)

  const save = useCallback(async () => {
    // Take the doc now, with the clip it belongs to: after waiting for an earlier save the
    // refs may already hold the next clip (you moved on), and its doc must not be sent here.
    const id = docOwner.current
    const now = docRef.current
    let base = saved.current
    if (inFlight.current) await inFlight.current
    if (id == null || !now || !base) return
    const mine = () => docOwner.current === id
    if (mine() && saved.current) base = saved.current // the earlier save may have stored part of it
    const patch = patchOf(base, now)
    if (!patch) return
    const run = (async () => {
      if (mine()) setSaving('saving')
      try {
        const c = await api.editClip(id, patch)
        if (!mine()) return // saved; the editor already shows another clip
        saved.current = now
        setClip((old) => (old && old.id === c.id ? { ...old, ...c, checks: old.checks } : old))
        setSaving('saved')
        // a new range brings new automatic caption lines (unless you typed your own)
        if (patch.start != null && !patch.captions && look && !look.edited) {
          const l = await api.look(id)
          if (!mine()) return
          setLook(l)
          saved.current = { ...saved.current!, lines: l.captions }
          setDocState((d) => (d ? { ...d, lines: l.captions } : d))
        } else if (patch.captions && look && !look.edited) {
          setLook({ ...look, edited: true })
        }
      } catch (e) {
        if (mine()) setSaving('error')
        toast.error(e)
      }
    })()
    inFlight.current = run
    await run
    if (inFlight.current === run) inFlight.current = null
  }, [api, look])

  useEffect(() => {
    if (!doc || !saved.current || !patchOf(saved.current, doc)) return
    const t = setTimeout(() => { save() }, 600)
    return () => clearTimeout(t)
  }, [doc, save])

  // save what is left when leaving this clip
  useEffect(() => () => { save() }, [save])

  // ------------------------------------------------------------------ actions
  async function act(kind: string, fn: () => Promise<unknown>) {
    setBusy(kind)
    try { await fn() } catch (e) { toast.error(e) } finally { setBusy(null) }
  }

  const go = (dir: number) => {
    const n = list[pos + dir]
    if (n != null) onOpen(n, list)
  }

  const review = (action: 'approve' | 'reject' | 'reset') => clip && act(action, async () => {
    await save()
    await api.review(clip.id, action)
    setClip({ ...clip, status: action === 'approve' ? 'approved' : action === 'reject' ? 'rejected' : 'ready' })
    const last = pos >= list.length - 1
    if (action !== 'reset') toast(`${action === 'approve' ? 'Approved' : 'Rejected'}${last ? '. That was the last clip.' : ', next clip'}`,
      { action: { label: 'Undo', run: () => { api.review(clip.id, 'reset').then(() => onOpen(clip.id, list)).catch(toast.error) } } })
    if (action !== 'reset') go(1)
  })

  const reloadLook = async () => {
    const [l, c] = await Promise.all([api.look(clipId), loadJob(clip!.job_id)])
    setLook(l)
    if (c) { const d = docOf(c, l); saved.current = d; setDocState(d) }
  }

  const suggest = () => act('titles', async () => setTitles((await api.suggestTitles(clipId)).titles))
  const cleanCaptions = () => doc && act('clean', async () => {
    const r = await api.cleanCaptions(clipId, doc.lines)
    change({ lines: r.captions }, 'ai-lines')
  })
  const applyEverywhere = () => act('apply', async () => {
    await save()
    const r = await api.applyStyle(clipId)
    toast(`This look now applies to ${r.updated} clip${r.updated === 1 ? '' : 's'} and to future ones.`)
  })

  // speech of the video, for the trim bar (an edit: its own words) and the source timeline
  const [srcSegments, setSrcSegments] = useState<Segment[]>([])
  useEffect(() => {
    setSegments([])
    if (media) media.transcript().then(setSegments).catch(() => {})
  }, [media?.key]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    setSrcSegments([])
    if (sj) api.transcript(sj.id).then(setSrcSegments).catch(() => {})
    setSrcClips([])
    if (sj && job && sj.id !== job.id) api.job(sj.id).then((j) => setSrcClips(j.clips.filter((c) => !c.edit))).catch(() => {})
  }, [sj?.id, api]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (!collect) setSrcJobId(null) }, [clipId]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    setEditDraft(clip?.edit ? { kind: clip.edit.kind, parts: clip.edit.parts } : null)
    if (!clip?.edit && collect === 'add') setCollect(null)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [clip?.id, clip?.edit?.kind, JSON.stringify(clip?.edit?.parts ?? null)])
  useEffect(() => {
    if (!job || !collect) return
    api.editsAllowed(job.id).then((r) => setEditBan(r.rule)).catch(() => setEditBan(null))
  }, [job?.id, collect, api]) // eslint-disable-line react-hooks/exhaustive-deps
  const applyMoments = () => editDraft && act('moments', async () => {
    await save()
    await api.editClip(clipId, { edit: editDraft })
    setCollect(null)
    await reloadLook()
    toast('Moments applied. The preview shows the new edit.')
  })
  const makeEdit = () => job && act('make-edit', async () => {
    const own = picked[0].job ?? job.id
    const c = await api.makeEdit(own, picked.map((p) => (p.job === own ? { ...p, job: undefined } : p)), newKind)
    setPicked([]); setCollect(null); setSource(false)
    toast('New edit added. It opens here when it is stitched.')
    onOpen(c.id, [...list, c.id])
  })
  const addMoment = (s: number, e: number) => {
    if (!sj) return
    const p = newPart(s, e, sj.duration ?? 0, look?.transition)
    if (e - s > p.e - p.s + 0.05) toast('Moments are at most 15 s, so this one was shortened.', { tone: 'info' })
    if (collect === 'add') setEditDraft((d) => (d ? { ...d, parts: [...d.parts, sj.id === clip?.job_id ? p : { ...p, job: sj.id }] } : d))
    else setPicked((x) => [...x, { ...p, job: sj.id }])
  }
  useEffect(() => {
    if (source && srcVideo.current && doc) { srcVideo.current.currentTime = doc.start; setPlayhead(doc.start) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [source, clipId])

  // keyboard: A approve, R reject, Shift+← → previous/next, Ctrl+Z undo, Ctrl+Shift+Z / Ctrl+Y redo,
  // S split, Delete delete the selected piece or words (Space, K, J, L, arrows belong to the preview)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const k = e.key.toLowerCase()
      if ((e.ctrlKey || e.metaKey) && (k === 'z' || k === 'y')) {
        if ((e.target as HTMLElement)?.closest('input, textarea')) return // let the field undo its own typing
        e.preventDefault()
        if (k === 'y' || e.shiftKey) redo(); else undo()
        return
      }
      if (typing(e.target) || e.ctrlKey || e.metaKey || e.altKey) return
      const key = e.key.toLowerCase() // Caps Lock on still counts
      if (key === 's' && doc) { e.preventDefault(); splitAtPlayhead(); return }
      if ((e.key === 'Delete' || e.key === 'Backspace') && doc) {
        e.preventDefault()
        if (wordSel) cutWords()
        else if (selPiece) { if (isCut(doc.layout.cuts ?? [], ...selPiece)) restoreRange(selPiece); else deletePiece() }
        return
      }
      if (key === 'a' && clip?.status === 'ready' && !busy) review('approve')
      else if (key === 'r' && clip?.status === 'ready' && !busy) review('reject')
      else if (e.key === 'ArrowRight' && e.shiftKey) go(1)
      else if (e.key === 'ArrowLeft' && e.shiftKey) go(-1)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })

  const timelineClips = useMemo(() => jobClips.filter((c) => !c.edit), [jobClips]) // edits have no single range in the source
  // clean-up cuts, computed the same way as the export so the preview skips exactly those parts
  // framing analysis (faces, speakers, shots, bars) for the live preview; the first time takes a few seconds
  const [framing, setFraming] = useState<Framing | null>(null)
  const [framingBusy, setFramingBusy] = useState(false)
  const [pickFace, setPickFace] = useState(false)
  const [previewTime, setPreviewTime] = useState(0)
  const seekPreview = useRef<((t: number) => void) | null>(null)
  const subjectKey = JSON.stringify(doc?.layout.subject ?? null)
  const range = doc ? `${Math.floor(doc.start)}:${Math.ceil(doc.end)}` : ''
  const framingFor = useRef<{ f: Framing | null; subject: string }>({ f: null, subject: 'null' })
  useEffect(() => { setFraming(null); setPickFace(false) }, [clipId])
  useEffect(() => {
    if (!doc || !look) return
    if (framing && framing.path.length) {
      const a = framing.a, b = framing.a + framing.path.length / framing.fps
      const [ps, pe] = paddedRange(doc.start, doc.end, look.pad)
      if (ps >= a - 0.1 && pe <= b + 0.1 && framingFor.current.subject === subjectKey) return
    }
    let stale = false
    const timer = setTimeout(() => {
      setFramingBusy(true)
      // the analysis covers the saved range, so save a trim first
      save().catch(() => {}).then(() => api.framing(clipId, doc.layout.subject ?? null))
        .then((f) => { if (!stale && f) { framingFor.current = { f, subject: subjectKey }; setFraming(f) } })
        .catch((e) => !stale && toast.error(e))
        .finally(() => !stale && setFramingBusy(false))
    }, framing ? 600 : 0)
    return () => { stale = true; clearTimeout(timer) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [clipId, subjectKey, range, !!look])
  // the webcam box found by the analysis counts until one is set by hand (the export uses it too)
  const viewLayout = useMemo(() => (doc ? (doc.layout.cam || !framing?.cam ? doc.layout : { ...doc.layout, cam: framing.cam }) : null),
    [doc?.layout, framing?.cam]) // eslint-disable-line react-hooks/exhaustive-deps
  const applyLayout = () => act('apply-layout', async () => {
    await save()
    const r = await api.applyLayout(clipId)
    toast(`This layout now applies to ${r.updated} clip${r.updated === 1 ? '' : 's'} and to future ones.`)
  })

  // ------------------------------------------------------------------ cutting
  // the audio's loudness around the clip, so pauses are only cut where it is really quiet (as the export)
  const [loud, setLoud] = useState<{ clip: number; l: Loudness } | null>(null)
  const silenceOn = !!doc?.style.cut_silence
  const loudRange = doc && look ? paddedRange(doc.start, doc.end, look.pad) : null
  const loudOk = !!loud && loud.clip === clipId && !!loudRange && loud.l.t0 <= loudRange[0] + 0.05 &&
    loud.l.t0 + loud.l.db.length * loud.l.hop >= loudRange[1] - 0.05
  useEffect(() => {
    if (!silenceOn || !loudRange || loudOk) return
    let stale = false
    const t = setTimeout(() => {
      api.loudness(clipId, Math.max(0, loudRange[0] - 30), loudRange[1] + 30)
        .then((l) => { if (!stale) setLoud({ clip: clipId, l }) }).catch(() => {})
    }, 300)
    return () => { stale = true; clearTimeout(t) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [clipId, silenceOn, loudOk, range])
  const loudness = loud && loud.clip === clipId ? loud.l : null
  // clean-up cuts and the parts deleted by hand, computed the same way as the export so the
  // preview skips exactly those parts
  const auto = useMemo(() => (doc && look?.words
    ? autoCuts(look.words, ...paddedRange(doc.start, doc.end, look.pad), doc.style, silenceOn ? loudness : null)
    : []), [doc?.start, doc?.end, doc?.style, look, loudness, silenceOn]) // eslint-disable-line react-hooks/exhaustive-deps
  const cuts = useMemo(() => (doc && look
    ? clipCuts(auto, ...paddedRange(doc.start, doc.end, look.pad), doc.layout.cuts ?? [], doc.layout.keep ?? [])
    : []), [auto, doc?.layout.cuts, doc?.layout.keep, doc?.start, doc?.end, look]) // eslint-disable-line react-hooks/exhaustive-deps
  // the joins between kept pieces, each with its transition (transitions.plan)
  const keeps = useMemo(() => (doc && look ? keepRanges(...paddedRange(doc.start, doc.end, look.pad), cuts) : []),
    [cuts, doc?.start, doc?.end, look]) // eslint-disable-line react-hooks/exhaustive-deps
  const joins = useMemo(() => (doc ? joinPlan(keeps, doc.layout.cuts ?? [], doc.style, doc.layout.joins ?? []) : []),
    [keeps, doc?.layout.cuts, doc?.style, doc?.layout.joins]) // eslint-disable-line react-hooks/exhaustive-deps
  const [selJoin, setSelJoin] = useState<number | null>(null)
  useEffect(() => { setSelJoin(null) }, [clipId])
  const setJoin = (j: Join, tr: JoinTransition, d: number) => {
    if (!doc) return
    const rest = (doc.layout.joins ?? []).filter((x) => !(j.a - 0.05 <= x.t && x.t <= j.b + 0.05))
    setCuts({ joins: [...rest, { t: Math.round((j.a + j.b) / 2 * 1000) / 1000, tr, d: Math.round(d * 100) / 100 }].sort((a, b) => a.t - b.t) }, 'join')
  }
  const setAllJoins = (tr: JoinTransition, d: number) =>
    setCuts({ joins: joins.map((j) => ({ t: Math.round((j.a + j.b) / 2 * 1000) / 1000, tr, d })) }, 'join')
  const setEditTransition = (i: number, tr: Transition, d: number) => clip?.edit && act('edit-tr', async () => {
    await save()
    const parts = clip.edit!.parts.map((p, k) => (k === i ? { ...p, tr, d } : p))
    await api.editClip(clipId, { edit: { kind: clip.edit!.kind, parts } })
    await loadJob(clip.job_id)
  })
  const autoShown = auto.filter((c) => !isRestored(c, doc?.layout.keep))
  const autoLen = autoShown.reduce((n, [a, b]) => n + b - a, 0)
  const span = doc && look ? (([a, b]) => b - a)(paddedRange(doc.start, doc.end, look.pad)) : 0
  const clipWords = useMemo(() => {
    if (!doc || !look?.words) return []
    const [a, b] = paddedRange(doc.start, doc.end, look.pad)
    return look.words.filter((w) => (w.s + w.e) / 2 >= a && (w.s + w.e) / 2 <= b).sort((x, y) => x.s - y.s)
  }, [doc?.start, doc?.end, look]) // eslint-disable-line react-hooks/exhaustive-deps
  const playheadRef = useRef(0)
  const [selPiece, setSelPiece] = useState<Range | null>(null)
  const [wordSel, setWordSel] = useState<[number, number] | null>(null)
  const [selText, setSelText] = useState<number | null>(null)
  const [selBroll, setSelBroll] = useState<number | null>(null)
  useEffect(() => { setSelPiece(null); setWordSel(null); setSelText(null); setSelBroll(null) }, [clipId])
  const setFinish = (p: Partial<ClipLayout>, key: string) => doc && change({ layout: { ...doc.layout, ...p } }, key)
  const setCuts = (p: Partial<Pick<ClipLayout, 'cuts' | 'splits' | 'keep' | 'joins'>>, key = 'cuts') => {
    if (!doc) return
    change({ layout: { ...doc.layout, ...p } }, key)
  }
  // a pause or the clip's edges: kept in the export after the cut, so it must leave at least 1 s
  const tooMuch = (manual: Range[]) => {
    if (!doc || !look) return false
    const [a, b] = paddedRange(doc.start, doc.end, look.pad)
    return clipCuts(auto, a, b, manual, doc.layout.keep ?? []).length === 0 && manual.length > 0
  }
  function splitAtPlayhead() {
    if (!doc) return
    let t = playheadRef.current
    if (t <= doc.start + 0.1 || t >= doc.end - 0.1) { toast('Move the playhead inside the clip to split it.', { tone: 'info' }); return }
    // never split in the middle of a word: snap to its nearest edge when that is close
    const w = clipWords.find((x) => x.s < t && t < x.e)
    if (w) { const edge = t - w.s < w.e - t ? w.s : w.e; if (Math.abs(edge - t) <= 0.15) t = edge }
    t = Math.round(t * 1000) / 1000
    const splits = doc.layout.splits ?? []
    if (splits.some((x) => Math.abs(x - t) < 0.1)) return
    setCuts({ splits: [...splits, t].sort((a, b) => a - b) }, 'split')
    setSelPiece(null)
  }
  function deletePiece() {
    if (!doc || !selPiece) { toast('Split the clip, click a piece, then delete it.', { tone: 'info' }); return }
    const manual = [...(doc.layout.cuts ?? []), selPiece]
    if (tooMuch(manual)) { toast("That would cut the whole clip. Keep at least 1 second.", { tone: 'info' }); return }
    setCuts({ cuts: manual }, 'delete-piece')
  }
  function restoreRange([a, b]: Range) {
    if (!doc) return
    setCuts({ cuts: uncut(doc.layout.cuts ?? [], a, b) }, 'restore')
  }
  function toggleAuto(c: Range) {
    if (!doc) return
    const keep = doc.layout.keep ?? []
    setCuts({ keep: isRestored(c, keep) ? keep.filter((t) => !(c[0] - 0.05 <= t && t <= c[1] + 0.05)) : [...keep, Math.round((c[0] + c[1]) / 2 * 1000) / 1000] }, 'keep')
  }
  function cutWords() {
    if (!doc || !wordSel) return
    const [i, j] = [Math.min(...wordSel), Math.max(...wordSel)]
    const manual = [...(doc.layout.cuts ?? []), wordCut(clipWords, i, j)]
    if (tooMuch(manual)) { toast("That would cut the whole clip. Keep at least 1 second.", { tone: 'info' }); return }
    setCuts({ cuts: manual }, 'cut-words')
    setWordSel(null)
  }
  function restoreWord(w: { s: number; e: number }) {
    if (!doc) return
    const mid = (w.s + w.e) / 2
    const hand = (doc.layout.cuts ?? []).find(([a, b]) => a <= mid && mid <= b)
    if (hand) { restoreRange(hand); return }
    const a = auto.find(([x, y]) => x <= mid && mid <= y)
    if (a) toggleAuto(a)
  }

  // motion & sound: automatic zoom punches for the range on screen (unless set by hand), music files
  const motionMode = doc?.style.motion ?? 'off'
  const [autoPunches, setAutoPunches] = useState<number[]>([])
  const [musicFiles, setMusicFiles] = useState<{ folder: string; files: string[] }>({ folder: '', files: [] })
  const loadMusic = useCallback(() => { api.music().then(setMusicFiles).catch(() => {}) }, [api])
  useEffect(() => { loadMusic() }, [loadMusic])
  const rangeExact = doc ? `${doc.start.toFixed(2)}:${doc.end.toFixed(2)}` : ''
  useEffect(() => {
    if (!doc || motionMode === 'off') { setAutoPunches([]); return }
    let stale = false
    const t = setTimeout(() => {
      api.punches(clipId, motionMode, doc.start, doc.end).then((r) => !stale && setAutoPunches(r.punches)).catch(() => {})
    }, 400)
    return () => { stale = true; clearTimeout(t) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [clipId, motionMode, rangeExact])
  const punches = doc?.layout.punches ?? autoPunches
  const musicFile = doc ? pickMusic(doc.style.music ?? '', musicFiles.files, clipId) : null
  const motion: MotionPreview | undefined = doc ? {
    mode: motionMode, punches, sfx: doc.style.sfx ?? 'whoosh', sfxVolume: doc.style.sfx_volume ?? 60,
    music: musicFile, musicVolume: doc.style.music_volume ?? 25, duck: doc.style.music_duck !== false
  } : undefined
  const status = clip ? CLIP_STATUS[clip.status] : null
  const canUndo = history.current.stack.length > 0
  const canRedo = history.current.redo.length > 0

  return (
    <div className="relative flex h-[calc(100vh-108px)] flex-col gap-3 overflow-hidden">
      {/* top bar */}
      <div className="flex shrink-0 items-center gap-3">
        <button onClick={() => { save(); onBack() }} title="All clips" aria-label="Back to all clips"
          className="grid h-10 w-10 shrink-0 place-items-center rounded-full bg-panel text-ink transition-colors hover:bg-panel-2 cursor-pointer"><ArrowLeft size={16} /></button>
        <div className="min-w-0 flex-1">
          <div className="truncate font-display text-lg font-bold leading-tight">{doc?.title || clip?.title || 'Untitled clip'}</div>
          <div className="flex items-center gap-1 text-xs text-dim">
            <button disabled={pos <= 0} onClick={() => go(-1)} title="Previous clip (Shift+←)" aria-label="Previous clip" className="rounded-full p-0.5 hover:text-ink disabled:opacity-30 cursor-pointer"><ChevronLeft size={14} /></button>
            <span className="tabular-nums">Clip {pos + 1} of {list.length}</span>
            <button disabled={pos < 0 || pos >= list.length - 1} onClick={() => go(1)} title="Next clip (Shift+→)" aria-label="Next clip" className="rounded-full p-0.5 hover:text-ink disabled:opacity-30 cursor-pointer"><ChevronRight size={14} /></button>
            <span className="truncate">· {job?.title || job?.source}</span>
          </div>
        </div>
        <span className="flex items-center gap-1.5 text-xs text-muted">
          {saving === 'saving' ? <><Loader2 size={13} className="animate-spin" /> Saving…</>
            : saving === 'saved' ? <><CloudCheck size={14} className="text-good" /> Saved</>
            : saving === 'error' ? <span className="text-bad">Not saved</span> : null}
        </span>
        <Button size="sm" variant="ghost" disabled={!canUndo} onClick={undo} title="Undo (Ctrl+Z)"><Undo2 size={14} /> Undo</Button>
        <Button size="sm" variant="ghost" disabled={!canRedo} onClick={redo} title="Redo (Ctrl+Shift+Z)" aria-label="Redo"><Redo2 size={14} /></Button>
        {job && <Button size="sm" variant={source ? 'secondary' : 'ghost'} onClick={() => setSource(!source)}
          title="Look around the original video, drag a new range, or ask for more clips"><Film size={14} /> Original video</Button>}
        {status && <Badge tone={status.tone}>{status.label}</Badge>}
        {clip && (clip.status === 'approved' || clip.status === 'rejected') ? (
          <Button size="sm" onClick={() => review('reset')} disabled={!!busy}><RotateCcw size={14} /> Back to review</Button>
        ) : (
          <>
            <Button disabled={!!busy || clip?.status !== 'ready'} onClick={() => review('reject')} title="Reject (R)"><X size={15} /> Reject</Button>
            <Button variant="primary" disabled={!!busy || clip?.status !== 'ready'} onClick={() => review('approve')} title="Approve and open the next clip (A)"><Check size={15} /> Approve &amp; next</Button>
          </>
        )}
      </div>

      {!clip ? (
        <div className="grid min-h-0 flex-1 grid-cols-[400px_1fr] gap-5">
          <Skeleton className="h-full rounded-3xl" />
          <div className="grid place-items-center"><Skeleton className="aspect-[9/16] h-[80%]" /></div>
        </div>
      ) : !editable ? (
        <div className="grid flex-1 place-items-center rounded-3xl bg-stage text-sm text-muted">
          <span className="flex items-center gap-2"><Loader2 size={16} className="animate-spin" /> This clip is still being made. It opens here when it is ready.</span>
        </div>
      ) : (
        <div className="grid min-h-0 flex-1 grid-cols-[minmax(340px,400px)_1fr] gap-5 2xl:grid-cols-[400px_1fr_240px]">
          {/* tools */}
          <div className="flex min-h-0 flex-col overflow-hidden rounded-3xl bg-panel">
            <div role="tablist" aria-label="Editor tools" className="flex shrink-0 flex-wrap gap-1.5 p-4 pb-3">
              {TABS.map((t) => (
                <button key={t.id} role="tab" aria-selected={tab === t.id} onClick={() => setTab(t.id)}
                  className={cn('relative flex h-8 items-center gap-1.5 rounded-full px-3 text-[13px] cursor-pointer transition-colors',
                    tab === t.id ? 'bg-ink font-semibold text-bg' : 'bg-panel-2 text-muted hover:text-ink')}>
                  <t.icon size={14} /> {t.label}
                  {t.id === 'post' && newPlatformTabs() && <span className="absolute -right-0.5 -top-0.5 h-2.5 w-2.5 rounded-full bg-accent ring-2 ring-panel" />}
                </button>
              ))}
            </div>
            <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-4 pb-4 pt-1">
              {!doc || !look ? <div className="space-y-3"><Skeleton className="h-9" /><Skeleton className="h-24" /><Skeleton className="h-16" /></div> : <>
                {tab === 'clip' && <>
                  {clip.edit && editDraft && (
                    <div className="border-b border-line pb-4">
                      <MomentStrip draft={editDraft} saved={clip.edit} duration={job?.duration ?? 0} busy={busy === 'moments'}
                        adding={collect === 'add'} onChange={setEditDraft} onApply={applyMoments}
                        onReset={() => setEditDraft({ kind: clip.edit!.kind, parts: clip.edit!.parts })}
                        onAdd={() => { setCollect(collect === 'add' ? null : 'add'); setSource(true) }}
                        names={Object.fromEntries(jobs.map((j) => [j.id, j.title || j.source]))} ownJob={clip.job_id}
                        onSeek={(t, jid) => { setSource(true); setSrcJobId(jid ?? null); setTimeout(() => { if (srcVideo.current) srcVideo.current.currentTime = t; setPlayhead(t) }, 300) }} />
                    </div>
                  )}
                  <div className="space-y-2">
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-semibold">Hook title</span>
                      <Button size="sm" variant="ghost" disabled={!!busy} onClick={suggest} title="Ask the AI for 3 hook titles">
                        {busy === 'titles' ? <Loader2 size={13} className="animate-spin" /> : <Sparkles size={13} />} Suggest with AI
                      </Button>
                    </div>
                    <Input value={doc.title} onChange={(e) => change({ title: e.target.value })} placeholder="Hook title shown on top" />
                    {titles.length > 0 && (
                      <div className="flex flex-wrap gap-1.5">
                        {titles.map((t) => (
                          <button key={t} onClick={() => change({ title: t }, 'ai-title')}
                            className={cn('rounded-full border px-2.5 py-1 text-xs cursor-pointer',
                              doc.title === t ? 'border-accent bg-accent/15' : 'border-line hover:bg-panel-2')}>{t}</button>
                        ))}
                      </div>
                    )}
                  </div>
                  <div className="space-y-2 border-t border-line pt-4">
                    <span className="text-xs font-semibold">Clean up</span>
                    <label className="flex items-center gap-2 text-sm cursor-pointer">
                      <input type="checkbox" className="accent-[var(--color-accent)]" checked={!!doc.style.cut_silence}
                        onChange={(e) => changeStyle({ ...doc.style, cut_silence: e.target.checked })} />
                      Cut pauses
                    </label>
                    {doc.style.cut_silence && (
                      <div className="space-y-1 pl-6">
                        <Choice value={doc.style.silence_strength ?? 'gentle'} options={['gentle', 'normal', 'tight'] as const}
                          labels={STRENGTH_LABEL} onChange={(v) => changeStyle({ ...doc.style, silence_strength: v })} />
                        <p className="text-[11px] text-muted">
                          Cuts pauses over {SILENCE[doc.style.silence_strength ?? 'gentle'][0]} s, only where the sound is really quiet, and keeps a little breathing room around words.
                          Red marks on the timeline are pause cuts: click one to keep that pause.
                        </p>
                      </div>
                    )}
                    <label className="flex items-center gap-2 text-sm cursor-pointer">
                      <input type="checkbox" className="accent-[var(--color-accent)]" checked={!!doc.style.cut_fillers}
                        onChange={(e) => changeStyle({ ...doc.style, cut_fillers: e.target.checked })} />
                      Cut filler words (um, uh, euh…)
                    </label>
                    {(doc.style.cut_silence || doc.style.cut_fillers) && (
                      <p className="text-xs text-muted">
                        {autoShown.length
                          ? <>{autoShown.length} cut{autoShown.length === 1 ? '' : 's'}: {Math.round(span * 10) / 10}s → <span className="font-medium text-ink">{Math.round((span - autoLen) * 10) / 10}s</span>. The preview skips them, the export removes them.</>
                          : 'Nothing to cut in this clip.'}
                      </p>
                    )}
                  </div>
                  <div className="border-t border-line pt-4">
                    <PiecePanel layout={doc.layout} start={doc.start} end={doc.end} playhead={() => playheadRef.current} onLayout={setFinish}
                      piece={(() => {
                        const ps = piecesOf(doc.start, doc.end, doc.layout.splits)
                        const hit = selPiece && ps.find((p) => Math.abs(p[0] - selPiece[0]) < 0.01 && Math.abs(p[1] - selPiece[1]) < 0.01)
                        return hit ?? (ps.length === 1 ? ps[0] : null)
                      })()} />
                  </div>
                  <div className="space-y-2 border-t border-line pt-4">
                    <span className="text-xs font-semibold">Cut by text</span>
                    <CutTextPanel words={clipWords} cuts={cuts} selection={wordSel} onSelection={setWordSel}
                      onCut={cutWords} onRestoreWord={restoreWord} onSeek={(t) => seekPreview.current?.(t)} />
                  </div>
                  <div className="space-y-1.5 border-t border-line pt-4">
                    <div className="flex items-center gap-2">
                      <span className="text-xs font-semibold">Why the AI picked it</span>
                      {clip.score != null && <Badge tone={clip.score >= 80 ? 'good' : clip.score >= 60 ? 'accent' : 'neutral'}>score {clip.score}</Badge>}
                    </div>
                    <p className="text-xs text-muted">{clip.why || '—'}</p>
                    {clip.scorecard && <Scorecard card={clip.scorecard} />}
                  </div>
                  {!!clip.checks?.length && <div className="space-y-1.5 border-t border-line pt-4">
                    <span className="text-xs font-semibold">Campaign rules</span>
                    <RuleChecks checks={clip.checks.filter((c) => !c.platform)} />
                    {clip.checks.some((c) => c.platform && !c.ok) && (
                      <button className="text-[11px] text-warn underline cursor-pointer" onClick={() => setTab('post')}>
                        Some post texts don't follow a platform's rules yet: open the Post tab
                      </button>
                    )}
                  </div>}
                  {clip.status === 'failed' && (
                    <div className="space-y-2 border-t border-line pt-4 text-xs text-bad">
                      <div className="flex items-center gap-1.5"><AlertTriangle size={13} /> {clip.error || 'This clip failed to render.'}</div>
                      <Button size="sm" disabled={!!busy} onClick={() => act('render', async () => { await save(); await api.editClip(clipId, { render: true }) })}>Try again</Button>
                    </div>
                  )}
                  <p className="border-t border-line pt-4 text-[11px] text-muted">Trim, split and delete on the timeline under the preview. Shortcuts: Space or K play / pause · J L 1 s back / forward · ← → 2 s · , . 0.1 s · S split · Delete delete piece or words · Ctrl+Z undo · Ctrl+Shift+Z redo · Shift+← → previous / next clip · A approve · R reject</p>
                </>}
                {tab === 'transitions' && (
                  <TransitionsPanel joins={joins} style={doc.style} onStyle={changeStyle} onJoin={setJoin}
                    selected={selJoin} onSelect={setSelJoin} onSeek={(t) => seekPreview.current?.(t)} onAllJoins={setAllJoins}
                    onResetJoins={(doc.layout.joins ?? []).length ? () => setCuts({ joins: [] }, 'join') : null}
                    editParts={clip.edit?.parts ?? null} onEditPart={setEditTransition}
                    onApplyAll={applyEverywhere} applying={busy === 'apply'} campaign={!!look.campaign_id} />
                )}
                {tab === 'style' && <>
                  <StylePanel style={doc.style} onChange={changeStyle} presets={presets} fonts={fonts} />
                  <div className="border-t border-line pt-4"><ColorPanel style={doc.style} onChange={changeStyle} /></div>
                  <div className="flex flex-wrap gap-2 border-t border-line pt-4">
                    <Button size="sm" disabled={!!busy} onClick={applyEverywhere} title="Use this look for every clip, including future ones">
                      {busy === 'apply' ? <Loader2 size={13} className="animate-spin" /> : <Copy size={13} />} Apply to all clips in this {look.campaign_id ? 'campaign' : 'project'}
                    </Button>
                    {Object.keys(look.own_style).length > 0 && (
                      <Button size="sm" variant="ghost" disabled={!!busy} onClick={() => act('reset-style', async () => { await save(); await api.editClip(clipId, { reset_style: true }); await reloadLook() })}>
                        <RotateCcw size={13} /> Use the {look.campaign_id ? 'campaign' : 'default'} style
                      </Button>
                    )}
                  </div>
                </>}
                {tab === 'captions' && <>
                  <Button size="sm" variant="primary" disabled={!!busy || !doc.lines.length} onClick={cleanCaptions}
                    title="The AI fixes misheard words, names and punctuation. Undo brings the old lines back.">
                    {busy === 'clean' ? <Loader2 size={13} className="animate-spin" /> : <Wand2 size={13} />} Fix captions with AI
                  </Button>
                  <CaptionsPanel lines={doc.lines} onChange={(l) => change({ lines: l })} edited={look.edited}
                    onSeek={(t) => seekPreview.current?.(t)}
                    onReset={() => act('reset-captions', async () => { await save(); await api.editClip(clipId, { reset_captions: true }); await reloadLook() })} />
                </>}
                {tab === 'layout' && job && (
                  <LayoutPanel api={api} source={media!.source} clipId={clipId} at={previewTime || doc.start + 1} layout={viewLayout ?? doc.layout}
                    channel={look.channel} onChange={(l) => change({ layout: l }, 'layout')}
                    framing={framing} framingBusy={framingBusy} pickFace={pickFace} onPickFace={setPickFace}
                    onApplyAll={applyLayout} applying={busy === 'apply-layout'} sourceHeight={look.source_height}
                    range={paddedRange(doc.start, doc.end, look.pad)} />
                )}
                {tab === 'images' && (
                  <ImagesPanel api={api} overlays={doc.overlays} onChange={(o) => change({ overlays: o })} selected={selOverlay}
                    onSelect={setSelOverlay} clipLength={doc.end - doc.start} />
                )}
                {tab === 'motion' && (
                  <MotionPanel api={api} style={doc.style} onChange={changeStyle} punches={punches} auto={doc.layout.punches == null}
                    onPunches={(p) => change({ layout: { ...doc.layout, punches: p } }, 'punches')}
                    at={previewTime || doc.start} start={paddedRange(doc.start, doc.end, look.pad)[0]}
                    musicFiles={musicFiles} onMusicFiles={loadMusic} musicFile={musicFile}
                    onApplyAll={applyEverywhere} applying={busy === 'apply'} />
                )}
                {tab === 'motion' && <SoundPanel style={doc.style} layout={doc.layout} onStyle={changeStyle} onLayout={setFinish} />}
                {tab === 'text' && (
                  <TextPanel texts={doc.layout.texts ?? []} selected={selText} onSelect={setSelText} fonts={fonts}
                    onChange={(t) => setFinish({ texts: t }, 'texts')} clipLength={doc.end - doc.start}
                    at={() => playheadRef.current - doc.start} />
                )}
                {tab === 'broll' && (
                  <BRollPanel api={api} items={doc.layout.broll ?? []} selected={selBroll} onSelect={setSelBroll}
                    onChange={(b) => setFinish({ broll: b }, 'broll')} clipLength={doc.end - doc.start}
                    at={() => playheadRef.current - doc.start} />
                )}
                {tab === 'post' && <PlatformsPanel api={api} clip={clip} job={job ?? null} tick={tick} />}
              </>}
            </div>
          </div>

          {/* preview + trim */}
          <div ref={previewBox} className="flex min-h-0 flex-col items-center justify-center gap-4 rounded-3xl bg-stage p-5">
            {doc && look && job ? (
              <>
                <LivePreview api={api} media={media!} campaignId={look.campaign_id} logoVersion={logoVersion} width={width}
                  start={doc.start} end={doc.end} title={doc.title} look={look} style={doc.style} captions={doc.lines}
                  layout={viewLayout ?? doc.layout} overlays={doc.overlays}
                  onOverlays={tab === 'images' ? (o) => change({ overlays: o }, 'drag-overlay') : undefined}
                  selectedOverlay={selOverlay} onSelectOverlay={setSelOverlay} cuts={cuts}
                  framing={framing} pickFace={pickFace && tab === 'layout'} motion={motion} seekRef={seekPreview} playheadRef={playheadRef} joins={{ joins, keeps }}
                  onTexts={tab === 'text' ? (t) => change({ layout: { ...doc.layout, texts: t } }, 'drag-text') : undefined}
                  selectedText={selText} onSelectText={setSelText}
                  onBroll={tab === 'broll' ? (b) => change({ layout: { ...doc.layout, broll: b } }, 'drag-broll') : undefined}
                  selectedBroll={selBroll} onSelectBroll={setSelBroll}
                  onTime={tab === 'layout' || tab === 'motion' ? setPreviewTime : undefined}
                  onLayout={tab === 'images' || tab === 'text' || tab === 'broll' ? undefined : (l) => {
                    change({ layout: l }, 'reframe')
                    if (pickFace && l.subject) { setPickFace(false); toast('Following that person.') }
                  }} />
                {framingBusy && <p className="-mt-2 flex items-center gap-1.5 text-[11px] text-muted"><Loader2 size={11} className="animate-spin" /> Finding faces, speakers and shots…</p>}
                <div className="w-full max-w-2xl">
                  <ClipTimeline start={doc.start} end={doc.end} pad={look.pad}
                    duration={clip.edit ? (clip.edit.total ?? editTotal(clip.edit.parts)) : job.duration ?? 0} segments={segments.length ? segments : undefined}
                    auto={auto} keep={doc.layout.keep ?? []} manual={doc.layout.cuts ?? []} splits={doc.layout.splits ?? []}
                    selected={selPiece && piecesOf(doc.start, doc.end, doc.layout.splits).some((p) => Math.abs(p[0] - selPiece[0]) < 0.01 && Math.abs(p[1] - selPiece[1]) < 0.01) ? selPiece : null}
                    playheadRef={playheadRef}
                    onTrim={(s, e) => change({ start: s, end: e }, 'trim')}
                    onSeek={(t) => seekPreview.current?.(t)}
                    onSelect={setSelPiece} onSplit={splitAtPlayhead} onDelete={deletePiece} onRestore={restoreRange}
                    onRemoveSplit={(t) => setCuts({ splits: (doc.layout.splits ?? []).filter((x) => x !== t) }, 'split')}
                    onToggleAuto={toggleAuto} joins={joins} selectedJoin={tab === 'transitions' ? selJoin : null}
                    onJoin={(i) => { setTab('transitions'); setSelJoin(i) }}
                    speeds={doc.layout.speeds} freezes={doc.layout.freezes}
                    broll={(doc.layout.broll ?? []).map((b): Range => [doc.start + b.s, doc.start + b.e])}
                    onBroll={(i) => { setTab('broll'); setSelBroll(i) }} outLen={outLength(keeps, doc.layout, doc.start, doc.end)}
                    onRestoreAll={() => { setCuts({ cuts: [], splits: [], keep: [], joins: [] }, 'reset-cuts'); setSelPiece(null) }} />
                </div>
              </>
            ) : (
              <Skeleton className="aspect-[9/16]" style={{ width }} />
            )}
          </div>

          {/* why the AI picked it, at a glance (wide windows) */}
          <aside className="hidden min-h-0 flex-col gap-3 overflow-y-auto 2xl:flex">
            <div className="rounded-3xl bg-panel p-5">
              <div className="text-[13px] text-muted">AI score</div>
              <div className={cn('mt-1 font-display text-6xl font-bold leading-none tracking-[-0.04em] tabular-nums',
                (clip.score ?? 0) >= 80 ? 'text-accent' : 'text-ink')}>{clip.score ?? '–'}</div>
              <p className="mt-3 text-[13px] leading-relaxed text-muted">{clip.why || 'No reason given.'}</p>
              {clip.scorecard && <div className="mt-4"><Scorecard card={clip.scorecard} /></div>}
            </div>
            {!!clip.checks?.length && (
              <div className="rounded-3xl bg-panel p-5">
                <div className="mb-2 text-[13px] text-muted">Campaign rules</div>
                <RuleChecks checks={clip.checks.filter((c) => !c.platform)} />
              </div>
            )}
            <div className="rounded-3xl bg-panel p-5 text-[12px] leading-relaxed text-dim">
              <span className="text-muted">Shortcuts</span><br />Space / K play · J L ± 1 s · ← → ± 2 s · , . ± 0.1 s<br />S split · Delete delete piece / words<br />Ctrl+Z undo · Ctrl+Shift+Z redo<br />Shift+← → previous / next clip<br />A approve · R reject
            </div>
          </aside>
        </div>
      )}

      {/* the original video: slides up over the editor only when you want it */}
      {clip && job && sj && (
        <div className={cn('absolute inset-x-0 bottom-0 z-30 flex h-[78%] flex-col rounded-t-3xl border border-line bg-panel shadow-[0_-20px_60px_rgba(0,0,0,0.6)] transition-transform duration-300',
          source ? 'translate-y-0' : 'pointer-events-none invisible translate-y-[105%]')}>
          <div className="flex shrink-0 items-center gap-2 border-b border-line px-4 py-2.5 text-sm">
            <Film size={15} className="text-muted" /> Original video
            <span className="text-xs text-muted">· look around, drag on the timeline for a new clip, or ask for more</span>
            {source && siblings.length > 1 && (
              <select value={sj.id} onChange={(e) => setSrcJobId(Number(e.target.value))} aria-label="Video"
                title="Show another video of this campaign (moments from several videos can go in one edit)"
                className="ml-2 h-7 max-w-[280px] truncate rounded-full border border-line bg-panel-2 px-2.5 text-xs cursor-pointer">
                {siblings.map((j) => <option key={j.id} value={j.id}>{j.title || j.source}</option>)}
              </select>
            )}
            <Button size="sm" variant="ghost" className="ml-auto" onClick={() => setSource(false)}><ChevronDown size={16} /> Close</Button>
          </div>
          {source && (
            <div className="flex min-h-0 flex-1 flex-col gap-3 p-4">
              <div className="mx-auto flex min-h-0 w-full flex-1 justify-center overflow-hidden rounded-lg bg-black">
                <video ref={srcVideo} src={api.sourceUrl(sj.id)} controls className="h-full max-w-full"
                  onTimeUpdate={(e) => setPlayhead(e.currentTarget.currentTime)} />
              </div>
              {(sj.duration ?? 0) > 0 && doc && (
                <Timeline duration={sj.duration!} segments={srcSegments} clips={sj.id === job.id ? timelineClips : srcClips} selectedId={clip.edit || sj.id !== job.id ? null : clipId}
                  draft={clip.edit || sj.id !== job.id ? null : { start: doc.start, end: doc.end }} playhead={playhead}
                  onSelect={(id) => { if (id !== clipId) onOpen(id, list.includes(id) ? list : [...list, id]) }}
                  onDraft={(s, e) => { if (!clip.edit && sj.id === job.id) change({ start: s, end: e }, 'trim') }}
                  onSeek={(t) => { if (srcVideo.current) srcVideo.current.currentTime = t; setPlayhead(t) }}
                  onCreate={(s, e) => collect ? addMoment(s, e)
                    : act('add', async () => { const c = await api.addClip(sj.id, s, e); onOpen(c.id, [...list, c.id]); toast('New clip added') })} />
              )}
              {collect === 'new' && (
                <div className="flex shrink-0 flex-wrap items-center gap-2 rounded-2xl border border-accent/40 bg-accent/[0.06] px-3 py-2">
                  <Layers size={14} className="text-accent" />
                  <span className="text-xs">New edit: drag ranges on the timeline in play order. Switch video above to add moments from another one.</span>
                  <KindToggle kind={newKind} onChange={setNewKind} />
                  <div className="flex flex-wrap gap-1">
                    {picked.map((p, i) => (
                      <button key={i} onClick={() => setPicked(picked.filter((_, j) => j !== i))} title="Remove"
                        className="rounded-full bg-panel-2 px-2 py-0.5 text-[11px] tabular-nums hover:text-bad cursor-pointer">
                        {i + 1}. {p.job != null && p.job !== picked[0].job ? `${shortName(p.job)} · ` : ''}{(p.e - p.s).toFixed(1)} s ×
                      </button>
                    ))}
                  </div>
                  <span className={cn('text-[11px] tabular-nums', editProblem(picked) ? 'text-muted' : 'text-good')}>
                    {Math.max(0, Math.round(editTotal(picked)))} s
                  </span>
                  <div className="ml-auto flex items-center gap-2">
                    <Button size="sm" variant="ghost" onClick={() => { setCollect(null); setPicked([]) }}>Cancel</Button>
                    <Button size="sm" variant="primary" disabled={!!editProblem(picked) || !!busy} onClick={makeEdit}
                      title={editProblem(picked) ?? 'Stitch these moments into a new edit'}>
                      {busy === 'make-edit' ? <Loader2 size={13} className="animate-spin" /> : <Layers size={13} />} Make edit
                    </Button>
                  </div>
                  {picked.length > 0 && editProblem(picked) && <p className="w-full text-[11px] text-muted">{editProblem(picked)}</p>}
                </div>
              )}
              {collect && editBan && (
                <p className="flex shrink-0 items-center gap-1.5 text-[11px] text-warn"><AlertTriangle size={12} /> This campaign's rules may not allow edits: "{editBan}"</p>
              )}
              <div className="flex shrink-0 items-center gap-2">
                <Input type="number" min={1} max={10} value={more} onChange={(e) => setMore(Number(e.target.value))} className="h-8 w-16" />
                <Button size="sm" disabled={ACTIVE.includes(sj.status) || !!busy}
                  onClick={() => act('more', async () => { await api.pickMore(sj.id, more); toast(`Asking the AI for ${more} more clips. They appear in the grid when ready.`, { tone: 'info' }) })}
                  title="Ask the AI for more clips from this video, avoiding the ones you already have">
                  {ACTIVE.includes(sj.status) ? <Loader2 size={14} className="animate-spin" /> : <Sparkles size={14} />} Pick more clips
                </Button>
                <Button size="sm" variant={collect === 'new' ? 'secondary' : 'ghost'} disabled={!!busy}
                  onClick={() => { setCollect(collect === 'new' ? null : 'new'); setPicked([]) }}
                  title="Stitch moments of this video (e.g. something early that links to something later) into one edit">
                  <Layers size={14} /> New edit
                </Button>
                <span className="text-xs text-muted">{ACTIVE.includes(sj.status) ? sj.message
                  : collect === 'add' ? 'Drag on the timeline to add a moment to this edit.'
                  : collect === 'new' ? 'Drag on the timeline to add moments.' : 'Drag on the timeline to make your own clip.'}</span>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
