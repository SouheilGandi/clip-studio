import { useCallback, useEffect, useRef, useState } from 'react'

export type JobStatus =
  | 'queued' | 'downloading' | 'transcribing' | 'picking' | 'rendering' | 'done' | 'failed' | 'cancelled'

export interface RenderOptions {
  mode: 'face' | 'blur' | 'center'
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
  clip_counts?: { total: number; ready: number; approved: number; rejected: number }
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
  updated_at?: number
}

export interface Segment { s: number; e: number; text: string }

export interface Settings {
  work_dir: string
  whisper_model: string
  language: string | null
  device: 'auto' | 'cuda' | 'cpu'
  ai_order: string[]
  claude_path: string
  claude_model: string
  gemini_api_key: string
  gemini_models: string[]
  ai_timeout_s: number
  num_picks: number
  min_len: number
  max_len: number
  parallel_jobs: number
  render: RenderOptions
}

export interface ProviderStatus { name: string; available: boolean; detail: string }

export const ACTIVE: JobStatus[] = ['downloading', 'transcribing', 'picking', 'rendering']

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
  addJobs = (sources: string[], options: Record<string, unknown>) =>
    this.req<{ ids: number[] }>('/jobs', { method: 'POST', body: JSON.stringify({ sources, options }) })
  cancel = (id: number) => this.req(`/jobs/${id}/cancel`, { method: 'POST' })
  retry = (id: number) => this.req(`/jobs/${id}/retry`, { method: 'POST' })
  remove = (id: number) => this.req(`/jobs/${id}`, { method: 'DELETE' })
  settings = () => this.req<Settings>('/settings')
  saveSettings = (s: Partial<Settings>) => this.req<Settings>('/settings', { method: 'PUT', body: JSON.stringify(s) })
  status = () => this.req<{ providers: ProviderStatus[]; ffmpeg: boolean; work_dir: string }>('/status')
  clipUrl = (id: number, v?: number | string) => `${this.base}/clips/${id}/video${v ? `?v=${v}` : ''}`
  sourceUrl = (jobId: number) => `${this.base}/jobs/${jobId}/source`
  transcript = (jobId: number) => this.req<Segment[]>(`/jobs/${jobId}/transcript`)
  review = (clipId: number, action: 'approve' | 'reject' | 'reset') =>
    this.req(`/clips/${clipId}/${action}`, { method: 'POST' })
  editClip = (clipId: number, patch: { start?: number; end?: number; title?: string }) =>
    this.req<Clip>(`/clips/${clipId}`, { method: 'PATCH', body: JSON.stringify(patch) })
  addClip = (jobId: number, start: number, end: number, title = '') =>
    this.req<Clip>(`/jobs/${jobId}/clips`, { method: 'POST', body: JSON.stringify({ start, end, title }) })
  pickMore = (jobId: number, count: number) =>
    this.req(`/jobs/${jobId}/pick-more`, { method: 'POST', body: JSON.stringify({ count }) })
}

/** Connects to the backend through Electron, then keeps the job list live over a websocket. */
export function useBackend() {
  const [api, setApi] = useState<Api | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [jobs, setJobs] = useState<Job[]>([])
  const [clipsTick, setClipsTick] = useState(0)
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

  useEffect(() => {
    if (!api) return
    refresh().catch((e) => setError(String(e)))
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
        } else if (ev.type === 'job_deleted') {
          setJobs((prev) => prev.filter((j) => j.id !== ev.job_id))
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
  }, [api, refresh])

  return { api, error, jobs, refresh, connect, clipsTick }
}
