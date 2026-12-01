import { contextBridge, ipcRenderer } from 'electron'

const desktop = {
  connect: (): Promise<{ url: string; error?: string }> => ipcRenderer.invoke('backend:connect'),
  restartBackend: (): Promise<{ url: string; error?: string }> => ipcRenderer.invoke('backend:restart'),
  getConfig: () => ipcRenderer.invoke('config:get'),
  setConfig: (cfg: Record<string, unknown>) => ipcRenderer.invoke('config:set', cfg),
  openPath: (p: string): Promise<string> => ipcRenderer.invoke('shell:open', p),
  openLog: (): Promise<string> => ipcRenderer.invoke('shell:log'),
  pickFiles: (kind: 'video' | 'python' | 'folder'): Promise<string[]> => ipcRenderer.invoke('dialog:file', kind)
}

contextBridge.exposeInMainWorld('desktop', desktop)
export type Desktop = typeof desktop
