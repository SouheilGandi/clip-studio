import { useCallback, useEffect, useRef, useState } from 'react'
import { toast } from '@/lib/toast'

export type JobStatus =
  | 'queued' | 'downloading' | 'transcribing' | 'picking' | 'rendering' | 'done' | 'failed' | 'cancelled'

export interface RenderOptions {
  mode: LayoutMode
  font: string
  font_size: number
  words: number
  pad: number
  preset: string
  title: boolean
  captions: boolean
  highlight: boolean
}

export interface Job {
  id: number
  source: string
  title: string | null
  status: JobStatus
  progress: number
  message: string
  workdir: string | null
  options: Record<string, unknown>
  provider: string | null
  duration: number | null
  error: string | null
  created_at: number
  campaign_id: number | null
  clip_counts?: { total: number; ready: number; approved: number; rejected: number }
  best_score?: number | null
  best_clip_id?: number | null
}

export type LogoPos = 'tl' | 'tr' | 'bl' | 'br'

/** Settings read from a campaign's rules. null = the campaign says nothing (app settings apply). */
export interface CampaignRules {
  summary: string
  min_len: number | null
  max_len: number | null
  num_picks: number | null
  language: string | null
  captions: boolean | null
  hook_title: boolean | null
  x_style?: 'headline' | 'vertical'
  /** default transition between an edit's moments (null = fade) */
  transition?: Transition | null
  logo_required: boolean
  logo_position: LogoPos
  logo_scale: number
  logo_opacity: number
  /** logo centre as 0-1 of the frame, set by dragging (null = logo_position corner) */
  logo_x?: number | null
  logo_y?: number | null
  required_mentions: string[]
  hashtags: string[]
  banned: string[]
  picking_guidance: string
  other_rules: string[]
  /** where the campaign's clips go ([] = every platform) */
  platforms?: Platform[]
  /** extra caption rules per platform, on top of the ones for every platform */
  platform_rules?: Partial<Record<Platform, PlatformRules>>
  /** post texts must name the people / show of the video (the project's names) */
  key_names?: boolean
  watermark_text?: string
  watermark_opacity?: number
  watermark_size?: number
  watermark_position?: 'bottom' | 'top'
  /** hook titles start with 1-2 emojis + a short topic */
  hook_emoji?: boolean | null
  /** background music level the rules ask for, 0-100 (null = the style's) */
  music_volume?: number | null
  /** the rules ask for dynamic editing: zoom punches + sound effects by default */
  dynamic?: boolean | null
}

export type Strictness = 'relaxed' | 'normal' | 'strict'
export interface PlatformRules { mentions: string[]; hashtags: string[]; banned: string[]; notes: string[]; strictness: Strictness }
export const EMPTY_PLATFORM_RULES: PlatformRules = { mentions: [], hashtags: [], banned: [], notes: [], strictness: 'normal' }

export type Platform = 'tiktok' | 'instagram' | 'youtube' | 'x'
export const ALL_PLATFORMS: Platform[] = ['tiktok', 'instagram', 'youtube', 'x']
/** The platforms a campaign's clips go to (every platform when it doesn't say). */
export const targetsOf = (rules?: CampaignRules | null): Platform[] => (rules?.platforms?.length ? rules.platforms : ALL_PLATFORMS)
export const PLATFORMS: { id: Platform; label: string }[] = [
  { id: 'tiktok', label: 'TikTok' },
  { id: 'instagram', label: 'Instagram Reels' },
  { id: 'youtube', label: 'YouTube Shorts' },
  { id: 'x', label: 'X' }
]
export interface Account {
  id: number; platform: Platform; name: string; login_url: string; upload_url: string; created_at: number
  /** posts through the platform's official API by itself */
  connected: boolean; mode: 'api' | 'window'; api_available: boolean
  remote: { channel_title?: string; username?: string } | null
}
export interface Post {
  id: number
  clip_id: number
  account_id: number | null
  account_name: string | null
  platform: Platform
  status: 'scheduled' | 'posting' | 'posted' | 'failed' | 'skipped'
  due_at: number
  error: string | null
  /** goes out by itself through the API (no posting window) */
  auto: boolean
  posted_at: number | null
  url: string | null
  clip_title: string | null
  job_id: number
  score: number | null
  job_title: string | null
  campaign_id: number | null
  campaign_name: string | null
}
/** Who a campaign's clips are posted to by default, and its own posting times ([] = the app's). */
export interface CampaignPosting { account_ids: number[]; slots: string[] }

export interface Campaign {
  id: number
  name: string
  rules_text: string
  rules: CampaignRules
  logo_path: string | null
  posting: CampaignPosting
  created_at: number
  updated_at: number
  projects?: number
  clips?: number
}

export interface Clip {
  id: number
  job_id: number
  idx: number
  start: number
  end: number
  title: string
  why: string
  status: 'pending' | 'rendering' | 'ready' | 'failed' | 'approved' | 'rejected'
  path: string | null
  error: string | null
  score: number | null
  /** the AI's marks (0-10) per criterion with reasons, viewer signals (0-1) and the critic's note */
  scorecard?: { marks?: Record<string, number>; reasons?: Record<string, string>; signals?: Record<string, number>; critic?: string } | null
  updated_at?: number
  checks?: RuleCheck[]
  post?: PostTexts | null
  exported_at?: number | null
  needs_render?: number | null
  job_title?: string | null
  job_source?: string
  /** set when this clip is an edit: moments stitched with transitions. Its start/end are then
   *  seconds of the edit's own timeline (0 .. total), not of the source video. */
  edit?: ClipEdit | null
}

export type EditKind = 'compilation' | 'story'
export type Transition = 'fade' | 'dip' | 'swipe' | 'zoom' | 'flash'
export const TRANSITIONS: { id: Transition; label: string }[] = [
  { id: 'fade', label: 'Fade' }, { id: 'dip', label: 'Dip to black' }, { id: 'swipe', label: 'Swipe' },
  { id: 'zoom', label: 'Zoom blur' }, { id: 'flash', label: 'Flash' }
]
/** One moment of an edit: source seconds, the transition INTO it (unused on the first), and the project
 *  (video) it comes from when that isn't the edit's own. */
export interface EditPart { s: number; e: number; tr: Transition; job?: number }
export interface ClipEdit { kind: EditKind; parts: EditPart[]; total?: number }
export const EDIT_LIMITS = { tr: 0.4, minPart: 3, maxPart: 15, minParts: 2, maxParts: 6, minTotal: 15, maxTotal: 60 }
/** Length of an edit: the moments back to back, each transition overlapping its neighbours. */
export const editTotal = (parts: { s: number; e: number }[]) =>
  parts.reduce((t, p) => t + (p.e - p.s), 0) - Math.max(0, parts.length - 1) * EDIT_LIMITS.tr

/** A short stable hash of a text (cache-busting URLs). */
export function hashText(t: string): string {
  let h = 5381
  for (let i = 0; i < t.length; i++) h = ((h * 33) ^ t.charCodeAt(i)) >>> 0
  return h.toString(36)
}

/** The video a clip is cut from, as the editor plays it: the project's source, or for an edit its
 *  stitched working video (a new one whenever the moments change, hence the key). */
export interface Media {
  key: string
  source: string
  preview: (start: number, end: number) => Promise<{ url: string; from: number; to: number }>
  transcript: () => Promise<Segment[]>
}

export interface RuleCheck { rule: string; ok: boolean; detail: string; platform?: Platform | null }
export interface PostTexts {
  tiktok: string; instagram: string; youtube_title: string; youtube: string; x?: string
  /** the AI's safe-for-work call on the clip (null = not judged yet) */
  sfw?: boolean | null
  sfw_reason?: string
  /** platforms this clip does not go to */
  off?: Platform[]
  /** strict platforms you allowed although the AI flagged the clip */
  allow?: Platform[]
  /** other versions of each text written by the AI, to pick from */
  alts?: Partial<Record<'tiktok' | 'instagram' | 'youtube_title' | 'x', string[]>>
}

/** Best AI score first; clips without a score keep their original order at the end. */
export function byScore(a: Clip, b: Clip) {
  return (b.score ?? -1) - (a.score ?? -1) || a.idx - b.idx
}

export interface Segment { s: number; e: number; text: string }

export interface CaptionStyle {
  preset: string
  font: string
  size: number
  color: string
  highlight: string
  highlight_mode: 'color' | 'none'
  outline_color: string
  outline: number
  shadow: number
  box: boolean
  uppercase: boolean
  words: number
  position: number
  animation: 'pop' | 'none'
  title_font: string
  title_size: number
  title_color: string
  title_bg: string
  title_position: number
  title_duration: number
  progress: 'none' | 'top' | 'bottom'
  progress_color: string
  progress_height: number
  cut_silence: boolean
  cut_fillers: boolean
  motion: MotionMode
  sfx: SfxName
  sfx_volume: number
  music: string
  music_volume: number
  music_duck: boolean
}
export type MotionMode = 'off' | 'subtle' | 'strong'
export type SfxName = 'off' | 'whoosh' | 'impact' | 'pop'

export interface CaptionLine { s: number; e: number; text: string; words?: { w: string; s: number; e: number }[] }

export interface CamBox { x: number; y: number; w: number; h: number }
export type LayoutMode = 'auto' | 'face' | 'center' | 'blur' | 'split' | 'duo' | 'pip' | 'action'
export type ShotMode = Exclude<LayoutMode, 'auto'>
/** Manual framing from the preview. face/center: centre of the 9:16 window in the source (0-1) + zoom.
 *  blur: x = part of the video shown, y = its height on screen, zoom = its width. split: the gameplay window. */
export interface Frame { x: number | null; y: number | null; zoom: number }
export interface Subject { t: number; x: number; y: number }
export type Background = 'blur' | 'color' | 'black'
export interface ClipLayout {
  mode: LayoutMode; cam: CamBox | null; split: number
  frame?: Frame | null; subject?: Subject | null
  bg?: Background; bg_color?: string; seam?: boolean
  /** per shot (id from the framing analysis): the user's layout / framing for that shot */
  shots?: Record<string, { mode?: ShotMode; frame?: Frame }>
  pip?: { shape: 'rounded' | 'circle'; pos: 'tl' | 'tr' | 'bl' | 'br'; size: number }
  upscale?: boolean
  /** zoom punch times (source seconds) set by hand; null / missing = automatic */
  punches?: number[] | null
}
export interface Shot { id: string; a: number; b: number; auto: ShotMode; duo: [number, number, number, number][] | null }
/** Framing analysis for the live preview: bars, shot cuts, tracked faces and the camera path. */
export interface Framing {
  W: number; H: number; fps: number; a: number
  bars: CamBox
  cuts: number[]
  cam: CamBox | null
  cam_kind: 'cam' | 'fullcam' | 'none'
  path: [number, number, number, number][]  // [t, cx, cy, snap]
  action_path: [number, number, number, number][]  // same, following the action instead of faces
  shots: Shot[]
  tracks: { id: number; f: [number, number, number, number, number][] }[]  // [t, x, y, w, h]
}
export interface Overlay { file: string; x: number; y: number; w: number; opacity: number; s: number | null; e: number | null }

export interface ClipLook {
  /** the campaign's default transition for new moments of an edit */
  transition?: Transition
  layout: ClipLayout
  source_height: number
  overlays: Overlay[]
  channel: string | null
  style: CaptionStyle
  own_style: Partial<CaptionStyle>
  edited: boolean
  captions: CaptionLine[]
  words?: { w: string; s: number; e: number }[]
  campaign_id: number | null
  pad: number
  mode: LayoutMode
  show_captions: boolean
  show_title: boolean
  logo: { pos: LogoPos; scale: number; opacity: number; x?: number | null; y?: number | null } | null
  /** the campaign's text watermark (rules), burned on every clip */
  watermark?: { text: string; opacity: number; size: number; pos: 'bottom' | 'top' } | null
  /** the background music file this clip uses (style.music resolved, "random" picks one per clip) */
  music_file?: string | null
  /** an edit's number cards (#3, #2, #1), edit-timeline seconds */
  cards?: { t: number; text: string }[]
}

export interface StylePreset { id: string; label: string; style: CaptionStyle }
export interface FontInfo { name: string; file: string }

export interface Settings {
  work_dir: string
  whisper_model: string
  language: string | null
  device: 'auto' | 'cuda' | 'cpu'
  ai_order: string[]
  claude_path: string
  claude_model: string
  picker: 'smart' | 'classic'
  claude_scan_model: string
  claude_final_model: string
  gemini_api_key: string
  gemini_models: string[]
  ai_timeout_s: number
  num_picks: number
  min_len: number
  max_len: number
  parallel_jobs: number
  export_dir: string
  cleanup_days: number
  post_slots: string[]
  youtube_client_id: string
  youtube_client_secret: string
  render: RenderOptions
}

export interface ProviderStatus { name: string; available: boolean; detail: string }

export const ACTIVE: JobStatus[] = ['downloading', 'transcribing', 'picking', 'rendering']

/** Something that went wrong: a caught error (with traceback) or a failed video, clip or post. */
export interface Problem {
  kind: 'error' | 'video' | 'clip' | 'post'
  time: number
  source: string
  message: string
  detail: string
  ref: { job_id?: number; clip_id?: number; post_id?: number }
}

export class Api {
  constructor(public base: string) {}

  private async req<T>(path: string, init?: RequestInit): Promise<T> {
    const r = await fetch(this.base + path, {
      ...init,
      headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) }
    })
    if (!r.ok) {
      let msg = `${r.status}`
      try {
        msg = (await r.json()).detail ?? msg
      } catch { /* not json */ }
      throw new Error(typeof msg === 'string' ? msg : JSON.stringify(msg))
    }
    return r.json() as Promise<T>
  }

  jobs = () => this.req<Job[]>('/jobs')
  job = (id: number) => this.req<Job & { clips: Clip[] }>(`/jobs/${id}`)
  addJobs = (sources: string[], options: Record<string, unknown>, campaignId: number | null = null) =>
    this.req<{ ids: number[] }>('/jobs', { method: 'POST', body: JSON.stringify({ sources, options, campaign_id: campaignId }) })
  moveJob = (id: number, campaignId: number | null) =>
    this.req<Job>(`/jobs/${id}`, { method: 'PATCH', body: JSON.stringify({ campaign_id: campaignId }) })
  campaigns = () => this.req<Campaign[]>('/campaigns')
  campaign = (id: number) => this.req<Campaign>(`/campaigns/${id}`)
  addCampaign = (name: string) => this.req<Campaign>('/campaigns', { method: 'POST', body: JSON.stringify({ name }) })
  editCampaign = (id: number, patch: { name?: string; rules_text?: string; rules?: CampaignRules; posting?: CampaignPosting }) =>
    this.req<Campaign>(`/campaigns/${id}`, { method: 'PATCH', body: JSON.stringify(patch) })
  deleteCampaign = (id: number, withProjects = true) =>
    this.req<{ ok: boolean; projects_deleted: number; bytes_freed: number }>(
      `/campaigns/${id}?with_projects=${withProjects}`, { method: 'DELETE' })
  readRules = (id: number, text: string, pdfPath = '') =>
    this.req<{ rules_text: string; rules: CampaignRules }>(`/campaigns/${id}/read-rules`,
      { method: 'POST', body: JSON.stringify({ text, pdf_path: pdfPath }) })
  setLogo = (id: number, path: string) =>
    this.req<Campaign>(`/campaigns/${id}/logo`, { method: 'POST', body: JSON.stringify({ path }) })
  removeLogo = (id: number) => this.req<Campaign>(`/campaigns/${id}/logo`, { method: 'DELETE' })
  campaignFrameUrl = (id: number) => `${this.base}/campaigns/${id}/frame`
  logoUrl = (id: number, v?: number) => `${this.base}/campaigns/${id}/logo${v ? `?v=${v}` : ''}`
  cancel = (id: number) => this.req(`/jobs/${id}/cancel`, { method: 'POST' })
  retry = (id: number) => this.req(`/jobs/${id}/retry`, { method: 'POST' })
  remove = (id: number) => this.req(`/jobs/${id}`, { method: 'DELETE' })
  settings = () => this.req<Settings>('/settings')
  saveSettings = (s: Partial<Settings>) => this.req<Settings>('/settings', { method: 'PUT', body: JSON.stringify(s) })
  status = () => this.req<{ providers: ProviderStatus[]; ffmpeg: boolean; work_dir: string }>('/status')
  clipUrl = (id: number, v?: number | string) => `${this.base}/clips/${id}/video${v ? `?v=${v}` : ''}`
  sourceUrl = (jobId: number) => `${this.base}/jobs/${jobId}/source`
  /** A light 720p copy of [start, end] for the editor; times in it start at `from`. */
  previewRange = (jobId: number, start: number, end: number) =>
    this.req<{ url: string; from: number; to: number }>(`/jobs/${jobId}/preview?start=${start.toFixed(2)}&end=${end.toFixed(2)}`)
  fileUrl = (path: string) => `${this.base}${path}`
  transcript = (jobId: number) => this.req<Segment[]>(`/jobs/${jobId}/transcript`)
  media = (clip: Pick<Clip, 'id' | 'job_id' | 'edit'>): Media => clip.edit
    ? {
        key: `edit:${clip.id}:${JSON.stringify(clip.edit.parts)}`,
        source: `${this.base}/clips/${clip.id}/source?v=${hashText(JSON.stringify(clip.edit.parts))}`,
        preview: (start, end) => this.req<{ url: string; from: number; to: number }>(
          `/clips/${clip.id}/preview?start=${start.toFixed(2)}&end=${end.toFixed(2)}`),
        transcript: () => this.req<Segment[]>(`/clips/${clip.id}/transcript`)
      }
    : {
        key: `job:${clip.job_id}`,
        source: this.sourceUrl(clip.job_id),
        preview: (start, end) => this.previewRange(clip.job_id, start, end),
        transcript: () => this.transcript(clip.job_id)
      }
  makeEdit = (jobId: number, parts: EditPart[], kind: EditKind = 'compilation', title = '') =>
    this.req<Clip>(`/jobs/${jobId}/edits`, { method: 'POST', body: JSON.stringify({ parts, kind, title }) })
  /** the AI drafts one edit from a campaign's videos (or ticked clips) in the background; "edit_draft" events follow */
  draftEdit = (body: { campaign_id: number | null; theme?: string; kind?: 'auto' | EditKind; clip_ids?: number[] | null; sources?: string[] }) =>
    this.req<{ id: string }>('/edits/draft', { method: 'POST', body: JSON.stringify(body) })
  editsAllowed = (jobId: number) => this.req<{ allowed: boolean; rule: string | null }>(`/jobs/${jobId}/edits-allowed`)
  review = (clipId: number, action: 'approve' | 'reject' | 'reset') =>
    this.req(`/clips/${clipId}/${action}`, { method: 'POST' })
  editClip = (clipId: number, patch: {
    start?: number; end?: number; title?: string; style?: Partial<CaptionStyle>; captions?: CaptionLine[]
    reset_style?: boolean; reset_captions?: boolean; layout?: ClipLayout; overlays?: Overlay[]; render?: boolean
    edit?: { kind?: EditKind; parts?: EditPart[] }
  }) =>
    this.req<Clip>(`/clips/${clipId}`, { method: 'PATCH', body: JSON.stringify(patch) })
  addClip = (jobId: number, start: number, end: number, title = '') =>
    this.req<Clip>(`/jobs/${jobId}/clips`, { method: 'POST', body: JSON.stringify({ start, end, title }) })
  detectCam = (clipId: number) =>
    this.req<{ cam: CamBox | null; split: number; source: 'saved' | 'auto' | 'none' | 'moved' | 'fullcam' | 'clip' }>(`/clips/${clipId}/detect-cam`, { method: 'POST' })
  framing = (clipId: number, subject: Subject | null = null) =>
    this.req<Framing>(`/clips/${clipId}/framing`, { method: 'POST', body: JSON.stringify({ subject }) })
  upscalePreview = (clipId: number, t: number, win: [number, number, number, number]) =>
    this.req<{ before: string; after: string; v: number }>(`/clips/${clipId}/upscale-preview`, { method: 'POST', body: JSON.stringify({ t, win }) })
  upscalePreviewUrl = (clipId: number, name: string, v: number) => `${this.base}/clips/${clipId}/upscale-preview/${name}?v=${v}`
  applyLayout = (clipId: number) => this.req<{ updated: number }>(`/clips/${clipId}/apply-layout`, { method: 'POST' })
  addAsset = (path: string) => this.req<{ file: string }>('/assets', { method: 'POST', body: JSON.stringify({ path }) })
  addAssetData = (pngDataUrl: string) =>
    this.req<{ file: string }>('/assets/data', { method: 'POST', body: JSON.stringify({ png_base64: pngDataUrl }) })
  punches = (clipId: number, mode: string, start: number, end: number) =>
    this.req<{ punches: number[] }>(`/clips/${clipId}/punches`, { method: 'POST', body: JSON.stringify({ mode, start, end }) })
  music = () => this.req<{ folder: string; files: string[] }>('/music')
  addMusic = (path: string) => this.req<{ file: string }>('/music', { method: 'POST', body: JSON.stringify({ path }) })
  musicUrl = (file: string) => `${this.base}/music/file/${encodeURIComponent(file)}`
  sfxUrl = (name: string) => `${this.base}/sfx/${name}.wav`
  assetUrl = (file: string) => `${this.base}/assets/${encodeURIComponent(file)}`
  setPost = (clipId: number, post: PostTexts) =>
    this.req<Clip>(`/clips/${clipId}/post`, { method: 'PUT', body: JSON.stringify(post) })
  xVersion = (clipId: number, headline = false) =>
    this.req<{ path: string }>(`/clips/${clipId}/x-version${headline ? '?headline=true' : ''}`, { method: 'POST' })
  keyNames = (jobId: number) => this.req<{ names: string[] }>(`/jobs/${jobId}/key-names`)
  setKeyNames = (jobId: number, names: string[]) =>
    this.req<{ names: string[] }>(`/jobs/${jobId}/key-names`, { method: 'PUT', body: JSON.stringify({ names }) })
  detectKeyNames = (jobId: number) => this.req<{ names: string[] }>(`/jobs/${jobId}/key-names/detect`, { method: 'POST' })
  writePosts = (jobId: number, clipIds?: number[]) =>
    this.req<{ written: number }>(`/jobs/${jobId}/post-texts`, { method: 'POST', body: JSON.stringify({ clip_ids: clipIds ?? null }) })
  exportClips = (target: { campaign_id?: number | null; job_id?: number; clip_ids?: number[] }) =>
    this.req<{ folder: string; count: number; posts_failed: number; rendered: number }>('/export', { method: 'POST', body: JSON.stringify(target) })
  look = (clipId: number) => this.req<ClipLook>(`/clips/${clipId}/look`)
  applyStyle = (clipId: number) => this.req<{ updated: number }>(`/clips/${clipId}/apply-style`, { method: 'POST' })
  styles = () => this.req<{ default: CaptionStyle; presets: StylePreset[] }>('/styles')
  fonts = () => this.req<FontInfo[]>('/fonts')
  fontUrl = (file: string) => `${this.base}/fonts/file/${encodeURIComponent(file)}`
  /** every clip of a campaign (null = projects without a campaign), best score first */
  campaignClips = (campaignId: number | null) =>
    this.req<Clip[]>(`/clips${campaignId != null ? `?campaign_id=${campaignId}` : ''}`)
  clip = (id: number) => this.req<Clip>(`/clips/${id}`)
  thumbUrl = (id: number, v?: number | string) => `${this.base}/clips/${id}/thumb${v ? `?v=${v}` : ''}`
  suggestTitles = (clipId: number) =>
    this.req<{ titles: string[] }>(`/clips/${clipId}/suggest-titles`, { method: 'POST' })
  cleanCaptions = (clipId: number, captions: CaptionLine[]) =>
    this.req<{ captions: CaptionLine[] }>(`/clips/${clipId}/clean-captions`,
      { method: 'POST', body: JSON.stringify({ captions: captions.map(({ s, e, text }) => ({ s, e, text })) }) })
  accounts = () => this.req<Account[]>('/accounts')
  addAccount = (platform: Platform, name: string) =>
    this.req<Account>('/accounts', { method: 'POST', body: JSON.stringify({ platform, name }) })
  renameAccount = (id: number, name: string) =>
    this.req<Account>(`/accounts/${id}`, { method: 'PATCH', body: JSON.stringify({ name }) })
  deleteAccount = (id: number) => this.req(`/accounts/${id}`, { method: 'DELETE' })
  /** queue clips for accounts (next free time slots), or make them due right away with now */
  addPosts = (clipIds: number[], accountIds: number[], now = false) =>
    this.req<Post[]>('/posts', { method: 'POST', body: JSON.stringify({ clip_ids: clipIds, account_ids: accountIds, now }) })
  posts = (q: { campaign_id?: number; clip_id?: number; status?: Post['status']; no_campaign?: boolean } = {}) =>
    this.req<Post[]>('/posts?' + new URLSearchParams(Object.entries(q).filter(([, v]) => v != null).map(([k, v]) => [k, String(v)])))
  editPost = (id: number, patch: { status?: Post['status']; url?: string; due_at?: number }) =>
    this.req<Post>(`/posts/${id}`, { method: 'PATCH', body: JSON.stringify(patch) })
  deletePost = (id: number) => this.req(`/posts/${id}`, { method: 'DELETE' })
  /** post now through the API (also retries a failed post) */
  publishPost = (id: number) => this.req<Post>(`/posts/${id}/publish`, { method: 'POST' })
  youtubeConnectUrl = (accountId: number) => this.req<{ url: string }>(`/oauth/youtube/start?account_id=${accountId}`)
  instagramToken = (accountId: number, token: string, igUserId = '') =>
    this.req<Account & { connected_count?: number }>(`/accounts/${accountId}/instagram-token`, { method: 'POST', body: JSON.stringify({ token, ig_user_id: igUserId }) })
  disconnectAccount = (accountId: number) => this.req<Account>(`/accounts/${accountId}/disconnect`, { method: 'POST' })
  problems = () => this.req<{ items: Problem[]; count: number; log_file: string }>('/problems')
  clearProblems = () => this.req('/problems/clear', { method: 'POST' })
  reportProblem = (message: string, detail = '', source = 'window') =>
    this.req('/problems/report', { method: 'POST', body: JSON.stringify({ message: message.slice(0, 2000), detail: detail.slice(0, 20000), source }) })
  pickMore = (jobId: number, count: number) =>
    this.req(`/jobs/${jobId}/pick-more`, { method: 'POST', body: JSON.stringify({ count }) })
}

/** Connects to the backend through Electron, then keeps the job list live over a websocket. */
export function useBackend() {
  const [api, setApi] = useState<Api | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [jobs, setJobs] = useState<Job[]>([])
  const [campaigns, setCampaigns] = useState<Campaign[]>([])
  const [clipsTick, setClipsTick] = useState(0)
  const [postsTick, setPostsTick] = useState(0)
  const wsRef = useRef<WebSocket | null>(null)

  const connect = useCallback(async (restart = false) => {
    setError(null)
    const r = restart ? await window.desktop.restartBackend() : await window.desktop.connect()
    if (r.error) {
      setError(r.error)
      return
    }
    setApi(new Api(r.url))
  }, [])

  useEffect(() => {
    connect()
  }, [connect])

  const refresh = useCallback(async () => {
    if (api) setJobs(await api.jobs())
  }, [api])

  const refreshCampaigns = useCallback(async () => {
    if (api) setCampaigns(await api.campaigns())
  }, [api])

  useEffect(() => {
    if (!api) return
    refresh().catch((e) => setError(String(e)))
    refreshCampaigns().catch(() => {})
    let closed = false
    let timer: ReturnType<typeof setTimeout>
    const open = () => {
      const ws = new WebSocket(api.base.replace('http', 'ws') + '/ws')
      wsRef.current = ws
      ws.onmessage = (m) => {
        const ev = JSON.parse(m.data)
        if (ev.type === 'job') {
          setJobs((prev) => {
            const i = prev.findIndex((j) => j.id === ev.job.id)
            if (i < 0) return [{ ...ev.job, clip_counts: { total: 0, ready: 0, approved: 0, rejected: 0 } }, ...prev]
            const next = [...prev]
            next[i] = { ...prev[i], ...ev.job }
            return next
          })
          if (['done', 'failed', 'cancelled'].includes(ev.job.status)) refresh()
          refreshCampaigns()
        } else if (ev.type === 'job_deleted') {
          setJobs((prev) => prev.filter((j) => j.id !== ev.job_id))
          refreshCampaigns()
        } else if (ev.type === 'campaign') {
          refreshCampaigns()
        } else if (ev.type === 'posts') {
          setPostsTick((t) => t + 1)
        } else if (ev.type === 'edit_draft') {
          if (ev.status === 'failed') toast(ev.message, { tone: 'bad', ms: 12000 })
          else if (ev.status === 'done') toast(ev.message, { tone: 'good', ms: 8000 })
        } else if (ev.type === 'clips') {
          setClipsTick((t) => t + 1)
          refresh()
        }
      }
      ws.onclose = () => {
        if (!closed) timer = setTimeout(open, 1500) // backend restarted: reconnect
      }
    }
    open()
    return () => {
      closed = true
      clearTimeout(timer)
      wsRef.current?.close()
    }
  }, [api, refresh, refreshCampaigns])

  return { api, error, jobs, campaigns, refresh, refreshCampaigns, connect, clipsTick, postsTick }
}
