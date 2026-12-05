import { useState } from 'react'
import { AlertTriangle, Loader2, Trash2 } from 'lucide-react'
import { Api, Campaign } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { errorText } from '@/lib/utils'

/** Confirm deleting a campaign. By default its projects and their video files go too. */
export function DeleteCampaignDialog({ api, campaign, projects, onClose, onDeleted }: {
  api: Api; campaign: Campaign; projects: number; onClose: () => void; onDeleted: () => void
}) {
  const [withProjects, setWithProjects] = useState(true)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)

  async function confirm() {
    setBusy(true)
    setErr(null)
    try {
      await api.deleteCampaign(campaign.id, withProjects)
      onDeleted()
    } catch (e) {
      setErr(errorText(e))
      setBusy(false)
    }
  }

  return (
    <div className="fixed inset-0 z-50 grid place-items-center bg-black/70 p-4 backdrop-blur-sm" onClick={() => !busy && onClose()}>
      <div className="w-full max-w-md rounded-3xl border border-line bg-panel p-6 shadow-2xl" onClick={(e) => e.stopPropagation()}>
        <div className="mb-3 flex items-center gap-2 font-semibold"><AlertTriangle size={18} className="text-bad" /> Delete “{campaign.name}”?</div>
        <p className="mb-4 text-sm text-muted">
          The campaign, its rules and its logo are removed from this computer. This can't be undone.
        </p>
        {projects > 0 && (
          <label className="mb-4 flex items-start gap-2.5 rounded-lg bg-panel-2 p-3 text-sm cursor-pointer">
            <input type="checkbox" checked={withProjects} onChange={(e) => setWithProjects(e.target.checked)} className="mt-0.5 accent-[var(--color-bad)]" />
            <span>
              Also delete its {projects} project{projects === 1 ? '' : 's'}: clips, downloaded videos and transcripts
              <span className="block text-xs text-muted">Videos you added from your own folders stay where they are. Untick to keep the projects under "No campaign".</span>
            </span>
          </label>
        )}
        {err && <p className="mb-3 text-xs text-bad">{err}</p>}
        <div className="flex justify-end gap-2">
          <Button variant="ghost" disabled={busy} onClick={onClose}>Cancel</Button>
          <Button variant="danger" disabled={busy} onClick={confirm}>
            {busy ? <Loader2 size={15} className="animate-spin" /> : <Trash2 size={15} />} Delete
          </Button>
        </div>
      </div>
    </div>
  )
}
