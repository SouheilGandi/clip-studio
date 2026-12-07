import { app, BrowserWindow, ipcMain, shell, dialog, Tray, Menu, Notification, nativeImage } from 'electron'
import { existsSync } from 'fs'
import { join } from 'path'
import { loadConfig, saveConfig, startBackend, stopBackend, logFile, AppConfig } from './backend'
import { initPoster, openPoster } from './poster'
import { ICON_PNG } from './icon'
import { PLATFORM_LABEL, type Platform } from '../shared/platforms'

let win: BrowserWindow | null = null
let backend: Promise<{ url: string; error?: string }> | null = null
let tray: Tray | null = null
let quitting = false
let toldAboutTray = false

const icon = () => nativeImage.createFromDataURL(ICON_PNG)

function createWindow(show = true): void {
  win = new BrowserWindow({
    width: 1280,
    height: 820,
    minWidth: 960,
    minHeight: 640,
    title: 'Clip Studio',
    icon: icon(),
    show,
    backgroundColor: '#0b0d12',
    autoHideMenuBar: true,
    webPreferences: { preload: join(__dirname, '../preload/index.js'), sandbox: false }
  })
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//i.test(url)) shell.openExternal(url) // web links only, never file: or app protocols
    return { action: 'deny' }
  })
  // closing the window keeps the app in the tray, so the posting queue keeps reminding you
  win.on('close', (e) => {
    if (quitting) return
    e.preventDefault()
    win?.hide()
    if (!toldAboutTray && Notification.isSupported()) {
      toldAboutTray = true
      new Notification({ title: 'Clip Studio is still running', body: 'It stays in the tray to remind you when posts are due. Right-click the tray icon to quit.', icon: icon() }).show()
    }
  })
  if (process.env['ELECTRON_RENDERER_URL']) win.loadURL(process.env['ELECTRON_RENDERER_URL'])
  else win.loadFile(join(__dirname, '../renderer/index.html'))
}

function showWindow(): void {
  if (!win || win.isDestroyed()) createWindow()
  win!.show()
  if (win!.isMinimized()) win!.restore()
  win!.focus()
}

function quitApp(): void {
  quitting = true
  app.quit()
}

async function backendUrl(): Promise<string> {
  return (await (backend ??= startBackend())).url
}

// ------------------------------------------------------------------ start with Windows
// In dev mode the app runs through start.bat (vite + electron), so that is what Windows starts.
function loginItem(): Electron.Settings | null {
  if (process.platform !== 'win32') return null
  if (app.isPackaged) return { path: process.execPath, args: ['--hidden'] }
  const bat = join(app.getAppPath(), '..', 'start.bat')
  if (!existsSync(bat)) return null
  return { path: process.env.ComSpec || 'C:\\Windows\\System32\\cmd.exe', args: ['/c', 'set', 'CLIPSTUDIO_HIDDEN=1&&', bat] }
}

function getAutostart(): boolean {
  const item = loginItem()
  return !!item && app.getLoginItemSettings({ path: item.path, args: item.args }).openAtLogin
}

function setAutostart(on: boolean): boolean {
  const item = loginItem()
  if (!item) return false
  app.setLoginItemSettings({ openAtLogin: on, path: item.path, args: item.args })
  return getAutostart()
}

// ------------------------------------------------------------------ "time to post" reminders
const notified = new Set<number>()
let dueCount = 0

interface DuePost { id: number; platform: string; account_name: string | null; clip_title: string | null }
const platformName = (p: string) => PLATFORM_LABEL[p as Platform] ?? p

async function checkDue(): Promise<void> {
  let due: DuePost[] = []
  try {
    const r = await fetch(`${await backendUrl()}/posts/due`, { signal: AbortSignal.timeout(5000) })
    if (!r.ok) return
    due = await r.json()
  } catch {
    return
  }
  dueCount = due.length
  updateTray()
  // a post that is no longer due (posted, or moved to later) may remind again when it is due again
  for (const id of notified) if (!due.some((d) => d.id === id)) notified.delete(id)
  for (const p of due) {
    if (notified.has(p.id) || !Notification.isSupported()) continue
    notified.add(p.id)
    const n = new Notification({
      title: `Time to post on ${platformName(p.platform)}`,
      body: `${p.clip_title || 'A clip'} → ${p.account_name ?? ''}. Click to open it ready to post.`,
      icon: icon()
    })
    n.on('click', () => { openPoster(p.id).then((r) => { if (!r.ok) showWindow() }) })
    n.show()
  }
}

// automatic (API) posts that finished: tell you, even with the window closed
let updatesSince = Date.now() / 1000
interface DonePost extends DuePost { status: 'posted' | 'failed'; url: string | null; error: string | null; updated_at: number }

async function checkUpdates(): Promise<void> {
  let done: DonePost[] = []
  try {
    const r = await fetch(`${await backendUrl()}/posts/updates?since=${updatesSince}`, { signal: AbortSignal.timeout(5000) })
    if (!r.ok) return
    done = await r.json()
  } catch {
    return
  }
  for (const p of done) {
    updatesSince = Math.max(updatesSince, p.updated_at)
    if (!Notification.isSupported()) continue
    const where = platformName(p.platform)
    const n = new Notification(p.status === 'posted'
      ? { title: `Posted on ${where}`, body: `${p.clip_title || 'Clip'} → ${p.account_name ?? ''}${p.url ? '. Click to open it.' : ''}`, icon: icon() }
      : { title: `${where} post failed`, body: `${p.clip_title || 'Clip'}: ${p.error ?? 'unknown error'}. Open Posts to retry.`, icon: icon() })
    n.on('click', () => {
      if (p.status === 'posted' && p.url) shell.openExternal(p.url)
      else { showWindow(); win?.webContents.send('nav', 'posts') }
    })
    n.show()
  }
}

function updateTray(): void {
  if (!tray) return
  tray.setToolTip(dueCount ? `Clip Studio: ${dueCount} post${dueCount === 1 ? '' : 's'} due` : 'Clip Studio')
  tray.setContextMenu(Menu.buildFromTemplate([
    { label: 'Open Clip Studio', click: showWindow },
    ...(dueCount ? [{ label: `${dueCount} post${dueCount === 1 ? '' : 's'} due: open Posts`, click: () => { showWindow(); win?.webContents.send('nav', 'posts') } }] : []),
    { type: 'separator' },
    { label: 'Start with Windows', type: 'checkbox', checked: getAutostart(), enabled: !!loginItem(), click: (m) => setAutostart(m.checked) },
    { type: 'separator' },
    { label: 'Quit Clip Studio', click: quitApp }
  ]))
}

ipcMain.handle('backend:connect', () => (backend ??= startBackend()))
ipcMain.handle('backend:restart', async () => {
  await stopBackend()
  backend = startBackend()
  return backend
})
ipcMain.handle('config:get', () => loadConfig())
ipcMain.handle('config:set', (_e, cfg: Partial<AppConfig>) => saveConfig(cfg))
// open a folder or a video/text/picture file with its usual app; never run programs or scripts
const RUNNABLE = /\.(exe|com|bat|cmd|ps1|psm1|vbs|vbe|js|jse|wsf|wsh|msi|msp|scr|lnk|hta|cpl|jar|reg|url)$/i
ipcMain.handle('shell:open', (_e, p: string) =>
  typeof p === 'string' && p && !RUNNABLE.test(p.trim()) ? shell.openPath(p) : 'refused: not a file Clip Studio opens')
ipcMain.handle('shell:log', () => shell.openPath(logFile()))
ipcMain.handle('autostart:get', () => getAutostart())
ipcMain.handle('autostart:set', (_e, on: boolean) => { const r = setAutostart(on); updateTray(); return r })
const FILTERS: Record<string, Electron.FileFilter[]> = {
  video: [{ name: 'Videos', extensions: ['mp4', 'mov', 'mkv', 'webm', 'm4v', 'avi', 'flv', 'ts'] }],
  python: [{ name: 'Python', extensions: ['exe', '*'] }],
  pdf: [{ name: 'PDF', extensions: ['pdf'] }],
  image: [{ name: 'Images', extensions: ['png', 'jpg', 'jpeg', 'webp'] }],
  audio: [{ name: 'Music', extensions: ['mp3', 'wav', 'm4a', 'aac', 'ogg', 'flac'] }],
  broll: [{ name: 'Videos and pictures', extensions: ['mp4', 'mov', 'm4v', 'webm', 'mkv', 'png', 'jpg', 'jpeg', 'webp'] }]
}

ipcMain.handle('dialog:file', async (_e, kind: 'video' | 'python' | 'folder' | 'pdf' | 'image' | 'audio' | 'broll') => {
  const r = await dialog.showOpenDialog(win!, {
    properties: kind === 'folder' ? ['openDirectory'] : kind === 'video' || kind === 'audio' || kind === 'broll' ? ['openFile', 'multiSelections'] : ['openFile'],
    filters: FILTERS[kind] ?? []
  })
  return r.canceled ? [] : r.filePaths
})

// one Clip Studio at a time: starting it again just shows the running one
if (!app.requestSingleInstanceLock()) {
  app.quit()
} else {
  app.on('second-instance', showWindow)
  app.whenReady().then(() => {
    if (process.platform === 'win32') app.setAppUserModelId('local.clipstudio') // notification name
    backend = startBackend()
    initPoster(backendUrl)
    const hidden = process.env.CLIPSTUDIO_HIDDEN === '1' || process.argv.includes('--hidden')
    createWindow(!hidden)
    tray = new Tray(icon())
    tray.on('click', showWindow)
    // start with Windows by default, once (can be turned off in Settings or the tray menu)
    const cfg = loadConfig()
    if (!cfg.autostartSet && loginItem()) {
      setAutostart(true)
      saveConfig({ autostartSet: true })
    }
    updateTray()
    setTimeout(checkDue, 8000)
    setInterval(checkDue, 60_000)
    setInterval(checkUpdates, 15_000)
    app.on('activate', showWindow)
  })
}
app.on('window-all-closed', () => {
  // the main window only hides; this runs when quitting
  if (quitting) {
    stopBackend()
    app.quit()
  }
})
app.on('before-quit', () => {
  quitting = true
  stopBackend()
})
