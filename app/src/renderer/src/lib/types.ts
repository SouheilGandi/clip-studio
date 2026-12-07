/** Shapes of what the backend sends and accepts, and the constants that go with them. */
export type JobStatus =
  | 'queued' | 'waiting' | 'live' | 'downloading' | 'transcribing' | 'picking' | 'rendering' | 'done' | 'failed' | 'cancelled'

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

import { ALL_PLATFORMS, type Platform } from '../../../shared/platforms'
export { ALL_PLATFORMS, PLATFORM_FORMAT_LABEL, PLATFORM_LABEL, type Platform } from '../../../shared/platforms'
/** The platforms a campaign's clips go to (every platform when it doesn't say). */
export const targetsOf = (rules?: CampaignRules | null): Platform[] => (rules?.platforms?.length ? rules.platforms : ALL_PLATFORMS)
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
export type Transition = 'fade' | 'dip' | 'swipe' | 'zoom' | 'flash' | 'whip' | 'glitch' | 'blur'
/** A join's transition in a clip: a plain cut or one of the edit transitions. */
export type JoinTransition = 'cut' | Transition
export const TRANSITIONS: { id: Transition; label: string }[] = [
  { id: 'fade', label: 'Fade' }, { id: 'dip', label: 'Dip to black' }, { id: 'swipe', label: 'Swipe' },
  { id: 'zoom', label: 'Zoom blur' }, { id: 'flash', label: 'Flash' }, { id: 'whip', label: 'Whip pan' },
  { id: 'glitch', label: 'Glitch' }, { id: 'blur', label: 'Blur' }
]
/** One moment of an edit: source seconds, the transition INTO it (unused on the first), and the project
 *  (video) it comes from when that isn't the edit's own. */
/** `d`: length of the transition into this part (default EDIT_LIMITS.tr) */
export interface EditPart { s: number; e: number; tr: Transition; job?: number; d?: number }
export interface ClipEdit { kind: EditKind; parts: EditPart[]; total?: number }
export const EDIT_LIMITS = { tr: 0.4, minPart: 3, maxPart: 15, minParts: 2, maxParts: 6, minTotal: 15, maxTotal: 60 }
/** Length of an edit: the moments back to back, each transition overlapping its neighbours. */
export const editTotal = (parts: { s: number; e: number; d?: number }[]) =>
  parts.reduce((t, p, i) => t + (p.e - p.s) - (i > 0 ? p.d ?? EDIT_LIMITS.tr : 0), 0)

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
  /** which pauses the pause cutter removes: gentle (over 1 s), normal (0.6 s), tight (0.4 s) */
  silence_strength?: SilenceStrength
  /** how pause / filler cuts look: zoom (switch zoom at each), cut, fade */
  jump_style?: 'zoom' | 'cut' | 'fade'
  /** transition on the joins of parts you delete */
  join_transition?: JoinTransition
  /** colour (-100..100) and filter, sound clean-up (finishing.py) */
  brightness?: number
  contrast?: number
  saturation?: number
  color_filter?: 'none' | 'warm' | 'cool' | 'bw' | 'vivid' | 'vintage'
  voice_clean?: boolean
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
export type SilenceStrength = 'gentle' | 'normal' | 'tight'
/** Loudness envelope of a stretch of the video: db[i] is the level of [t0 + i*hop, t0 + (i+1)*hop). */
export interface Loudness { t0: number; hop: number; db: number[] }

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
  /** parts deleted by hand [[a, b]] (source seconds) */
  cuts?: [number, number][]
  /** split points on the clip timeline (source seconds) */
  splits?: number[]
  /** automatic clean-up cuts you restored: a time inside each */
  keep?: number[]
  /** transitions set by hand on joins: t = a time inside the cut */
  joins?: { t: number; tr: JoinTransition; d: number }[]
  /** per piece (t = a time inside it): speed 0.5-2, original sound volume 0-2 */
  speeds?: { t: number; k: number }[]
  volumes?: { t: number; k: number }[]
  /** freeze frames: hold the picture d seconds at source time t */
  freezes?: { t: number; d: number }[]
  /** no original sound (music and effects stay) */
  mute?: boolean
  /** text boxes: x, y centre 0-1, size px on 1080x1920, s / e seconds from the clip start */
  texts?: { text: string; x: number; y: number; size: number; color: string; bg: string; font: string; s: number | null; e: number | null }[]
  /** b-roll over the clip (finishing.clean_broll): s / e = seconds from the clip start */
  broll?: BRoll[]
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
/** A video or picture laid over part of a clip: the whole frame, or a small window (centre x, y, width w as 0-1). */
export interface BRoll { file: string; s: number; e: number; mode: 'full' | 'window'; x: number; y: number; w: number; from: number }

export interface FontInfo {
  name: string; file: string
  /** CSS px per .ass font size point: libass draws a font's whole line at the .ass size (styles.ass_scale) */
  scale?: number
}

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
  live_chunk_min: number
  live_clips_per_chunk: number
  live_min_score: number
  live_max_hours: number
  live_check_min: number
  live_max_height: number
  export_dir: string
  cleanup_days: number
  post_slots: string[]
  youtube_client_id: string
  youtube_client_secret: string
  render: RenderOptions
}

export interface ProviderStatus { name: string; available: boolean; detail: string }

export const ACTIVE: JobStatus[] = ['waiting', 'live', 'downloading', 'transcribing', 'picking', 'rendering']

/** A live stream project (pasted channel link): what the backend reports while it records. */
export interface LiveInfo {
  platform: 'twitch' | 'kick'
  channel: string
  state?: 'waiting' | 'recording' | 'ended'
  recorded?: number       // seconds recorded so far
  next_in?: number        // seconds until the next part is clipped
  chunks?: number         // parts clipped so far
  chat?: boolean          // live chat is being read
  drops?: number          // times recording picked up again after a drop
}

export const liveOf = (job: Job): LiveInfo | null => (job.options?.live as LiveInfo | undefined) ?? null

/** Something that went wrong: a caught error (with traceback) or a failed video, clip or post. */
export interface Problem {
  kind: 'error' | 'video' | 'clip' | 'post'
  time: number
  source: string
  message: string
  detail: string
  ref: { job_id?: number; clip_id?: number; post_id?: number }
}
