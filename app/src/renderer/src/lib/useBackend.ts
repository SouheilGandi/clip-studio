import { useCallback, useEffect, useRef, useState } from 'react'
import { toast } from '@/lib/toast'
import { Api } from '@/lib/api'
import { Campaign, Job } from '@/lib/types'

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
        } else if (ev.type === 'live_clips') {
          const text = `${ev.count} new clip${ev.count === 1 ? '' : 's'} from ${ev.title || 'the live'}`
          toast(text, { tone: 'good', ms: 10000 })
          try { new Notification('Clip Studio', { body: text }) } catch { /* notifications unavailable */ }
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
