/** The HTTP client for the local backend (one method per endpoint). Types live in lib/types.ts
 * and are re-exported here, so `import { Clip, Api } from '@/lib/api'` keeps working. */
import { Account, CamBox, Campaign, CampaignPosting, CampaignRules, CaptionLine, CaptionStyle, Clip, ClipLayout, ClipLook, EditKind, EditPart, FontInfo, Framing, Job, Loudness, Media, Overlay, Platform, Post, PostTexts, Problem, ProviderStatus, Segment, Settings, StylePreset, Subject, hashText } from '@/lib/types'

export * from '@/lib/types'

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
  stopLive = (id: number) => this.req(`/jobs/${id}/live/stop`, { method: 'POST' })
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
  loudness = (clipId: number, a: number, b: number) =>
    this.req<Loudness>(`/clips/${clipId}/loudness?a=${a.toFixed(2)}&b=${b.toFixed(2)}`)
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
