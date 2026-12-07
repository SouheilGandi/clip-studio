import { contextBridge, ipcRenderer, webUtils } from 'electron'

const desktop = {
  connect: (): Promise<{ url: string; error?: string }> => ipcRenderer.invoke('backend:connect'),
  restartBackend: (): Promise<{ url: string; error?: string }> => ipcRenderer.invoke('backend:restart'),
  getConfig: () => ipcRenderer.invoke('config:get'),
  setConfig: (cfg: Record<string, unknown>) => ipcRenderer.invoke('config:set', cfg),
  openPath: (p: string): Promise<string> => ipcRenderer.invoke('shell:open', p),
  openLog: (): Promise<string> => ipcRenderer.invoke('shell:log'),
  pickFiles: (kind: 'video' | 'python' | 'folder' | 'pdf' | 'image' | 'audio' | 'broll'): Promise<string[]> => ipcRenderer.invoke('dialog:file', kind),
  /** Full path of a file dropped onto the window. */
  pathForFile: (file: File): string => webUtils.getPathForFile(file),
  /** Posting window for a queued post: upload page with the clip attached and the caption typed. */
  openPoster: (postId: number): Promise<{ ok: boolean; error?: string }> => ipcRenderer.invoke('poster:open', postId),
  /** Window to log in to a social account once (its own saved login). */
  openLogin: (account: { id: number; platform: string; name: string; login_url: string; upload_url: string }): Promise<void> =>
    ipcRenderer.invoke('poster:login', account),
  getAutostart: (): Promise<boolean> => ipcRenderer.invoke('autostart:get'),
  setAutostart: (on: boolean): Promise<boolean> => ipcRenderer.invoke('autostart:set', on),
  /** the tray menu asks to show a screen (e.g. 'posts') */
  onNav: (cb: (view: string) => void): (() => void) => {
    const fn = (_e: Electron.IpcRendererEvent, v: string): void => cb(v)
    ipcRenderer.on('nav', fn)
    return () => { ipcRenderer.removeListener('nav', fn) }
  }
}

contextBridge.exposeInMainWorld('desktop', desktop)
export type Desktop = typeof desktop
