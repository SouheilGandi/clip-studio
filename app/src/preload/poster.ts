// Preload of the posting window's top bar (its buttons talk to the main process).
import { contextBridge, ipcRenderer } from 'electron'

contextBridge.exposeInMainWorld('bar', {
  on: (cb: (state: unknown) => void) => ipcRenderer.on('poster:state', (_e, s) => cb(s)),
  act: (action: string, link: string) => ipcRenderer.send('poster:action', action, link)
})
