import { contextBridge, ipcRenderer, webUtils } from 'electron'

const desktop = {
  connect: (): Promise<{ url: string; error?: string }> => ipcRenderer.invoke('backend:connect'),
  restartBackend: (): Promise<{ url: string; error?: string }> => ipcRenderer.invoke('backend:restart'),
  getConfig: () => ipcRenderer.invoke('config:get'),
  setConfig: (cfg: Record<string, unknown>) => ipcRenderer.invoke('config:set', cfg),
  openPath: (p: string): Promise<string> => ipcRenderer.invoke('shell:open', p),
  openLog: (): Promise<string> => ipcRenderer.invoke('shell:log'),
  pickFiles: (kind: 'video' | 'python' | 'folder' | 'pdf' | 'image'): Promise<string[]> => ipcRenderer.invoke('dialog:file', kind),
  /** Full path of a file dropped onto the window. */
  pathForFile: (file: File): string => webUtils.getPathForFile(file)
}

contextBridge.exposeInMainWorld('desktop', desktop)
export type Desktop = typeof desktop
