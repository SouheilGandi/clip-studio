// Starts and stops the Python backend (FastAPI sidecar in the conda env `clip`).
import { app } from 'electron'
import { spawn, ChildProcess } from 'child_process'
import { existsSync, readFileSync, writeFileSync, mkdirSync, appendFileSync } from 'fs'
import { join, dirname } from 'path'
import { homedir } from 'os'

export interface AppConfig {
  pythonPath: string
  backendDir: string
  port: number
}

const configFile = (): string => join(app.getPath('userData'), 'app-config.json')
export const logFile = (): string => join(app.getPath('userData'), 'backend.log')

function defaultBackendDir(): string {
  // packaged: resources/backend ; dev: <repo>/backend next to <repo>/app
  const packaged = join(process.resourcesPath, 'backend')
  if (app.isPackaged && existsSync(packaged)) return packaged
  return join(app.getAppPath(), '..', 'backend')
}

function defaultPython(): string {
  if (process.platform === 'win32') {
    const conda = [
      join(homedir(), 'miniconda3', 'envs', 'clip', 'python.exe'),
      join(homedir(), 'anaconda3', 'envs', 'clip', 'python.exe')
    ].find((p) => existsSync(p))
    return conda ?? 'python'
  }
  return 'python3'
}

export function loadConfig(): AppConfig {
  const defaults: AppConfig = { pythonPath: defaultPython(), backendDir: defaultBackendDir(), port: 8765 }
  try {
    const saved = JSON.parse(readFileSync(configFile(), 'utf-8')) as Partial<AppConfig>
    return {
      pythonPath: saved.pythonPath || defaults.pythonPath,
      backendDir: saved.backendDir || defaults.backendDir,
      port: saved.port || defaults.port
    }
  } catch {
    return defaults
  }
}

export function saveConfig(cfg: Partial<AppConfig>): AppConfig {
  const next = { ...loadConfig(), ...cfg }
  mkdirSync(dirname(configFile()), { recursive: true })
  writeFileSync(configFile(), JSON.stringify(next, null, 2))
  return next
}

/**
 * Where the backend keeps its database and settings. Taken from Windows itself (not the APPDATA
 * variable), so the app opens the same campaigns and clips however it was launched.
 */
function dataHome(): string {
  return process.env.CLIPSTUDIO_HOME || join(app.getPath('appData'), 'ClipStudio')
}

let child: ChildProcess | null = null

async function healthy(port: number): Promise<boolean> {
  try {
    const r = await fetch(`http://127.0.0.1:${port}/health`, { signal: AbortSignal.timeout(1500) })
    return r.ok
  } catch {
    return false
  }
}

export async function startBackend(): Promise<{ url: string; error?: string }> {
  const cfg = loadConfig()
  const url = `http://127.0.0.1:${cfg.port}`
  if (await healthy(cfg.port)) return { url } // already running (e.g. started by hand)
  if (!existsSync(join(cfg.backendDir, 'clipstudio'))) {
    return { url, error: `Backend folder not found: ${cfg.backendDir}` }
  }
  appendFileSync(logFile(), `\n--- ${new Date().toISOString()} starting ${cfg.pythonPath}\n`)
  child = spawn(cfg.pythonPath, ['-m', 'clipstudio', '--port', String(cfg.port)], {
    cwd: cfg.backendDir,
    env: { ...process.env, CLIPSTUDIO_HOME: dataHome(), PYTHONUTF8: '1', PYTHONUNBUFFERED: '1' },
    windowsHide: true
  })
  let spawnError = ''
  child.on('error', (e) => (spawnError = e.message))
  child.stdout?.on('data', (d) => appendFileSync(logFile(), d))
  child.stderr?.on('data', (d) => appendFileSync(logFile(), d))
  child.on('exit', () => (child = null))
  for (let i = 0; i < 60; i++) {
    if (await healthy(cfg.port)) return { url }
    if (spawnError || !child) break
    await new Promise((r) => setTimeout(r, 500))
  }
  return { url, error: spawnError || `Backend did not start. See log: ${logFile()}` }
}

export function stopBackend(): void {
  if (!child) return
  if (process.platform === 'win32' && child.pid) {
    spawn('taskkill', ['/pid', String(child.pid), '/T', '/F'], { windowsHide: true })
  } else {
    child.kill()
  }
  child = null
}
