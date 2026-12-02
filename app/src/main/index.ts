import { app, BrowserWindow, ipcMain, shell, dialog } from 'electron'
import { join } from 'path'
import { loadConfig, saveConfig, startBackend, stopBackend, logFile, AppConfig } from './backend'

let win: BrowserWindow | null = null
let backend: Promise<{ url: string; error?: string }> | null = null

function createWindow(): void {
  win = new BrowserWindow({
    width: 1280,
    height: 820,
    minWidth: 960,
    minHeight: 640,
    title: 'Clip Studio',
    backgroundColor: '#0b0d12',
    autoHideMenuBar: true,
    webPreferences: { preload: join(__dirname, '../preload/index.js'), sandbox: false }
  })
  win.webContents.setWindowOpenHandler(({ url }) => {
    shell.openExternal(url)
    return { action: 'deny' }
  })
  if (process.env['ELECTRON_RENDERER_URL']) win.loadURL(process.env['ELECTRON_RENDERER_URL'])
  else win.loadFile(join(__dirname, '../renderer/index.html'))
}

ipcMain.handle('backend:connect', () => (backend ??= startBackend()))
ipcMain.handle('backend:restart', () => {
  stopBackend()
  backend = startBackend()
  return backend
})
ipcMain.handle('config:get', () => loadConfig())
ipcMain.handle('config:set', (_e, cfg: Partial<AppConfig>) => saveConfig(cfg))
ipcMain.handle('shell:open', (_e, p: string) => shell.openPath(p))
ipcMain.handle('shell:log', () => shell.openPath(logFile()))
const FILTERS: Record<string, Electron.FileFilter[]> = {
  video: [{ name: 'Videos', extensions: ['mp4', 'mov', 'mkv', 'webm', 'm4v', 'avi', 'flv', 'ts'] }],
  python: [{ name: 'Python', extensions: ['exe', '*'] }],
  pdf: [{ name: 'PDF', extensions: ['pdf'] }],
  image: [{ name: 'Images', extensions: ['png', 'jpg', 'jpeg', 'webp'] }]
}

ipcMain.handle('dialog:file', async (_e, kind: 'video' | 'python' | 'folder' | 'pdf' | 'image') => {
  const r = await dialog.showOpenDialog(win!, {
    properties: kind === 'folder' ? ['openDirectory'] : kind === 'video' ? ['openFile', 'multiSelections'] : ['openFile'],
    filters: FILTERS[kind] ?? []
  })
  return r.canceled ? [] : r.filePaths
})

app.whenReady().then(() => {
  backend = startBackend()
  createWindow()
  app.on('activate', () => BrowserWindow.getAllWindows().length === 0 && createWindow())
})
app.on('window-all-closed', () => {
  stopBackend()
  if (process.platform !== 'darwin') app.quit()
})
app.on('before-quit', stopBackend)
