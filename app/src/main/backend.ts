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
  autostartSet?: boolean // "start with Windows" was turned on once by default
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
      port: saved.port || defaults.port,
      autostartSet: !!saved.autostartSet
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

const QUIT_CODE = 75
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
    env: { ...process.env, PYTHONUTF8: '1', PYTHONUNBUFFERED: '1' },
    windowsHide: true
  })
  let spawnError = ''
  child.on('error', (e) => (spawnError = e.message))
  child.stdout?.on('data', (d) => appendFileSync(logFile(), d))
  child.stderr?.on('data', (d) => appendFileSync(logFile(), d))
  const me = child
  me.on('exit', (code) => {
    if (child === me) child = null // a restart may already have started a newer backend
    if (code === QUIT_CODE) app.quit() // asked to close via POST /app/quit (used to restart after updates)
  })
  for (let i = 0; i < 60; i++) {
    if (await healthy(cfg.port)) return { url }
    if (spawnError || child !== me) break
    await new Promise((r) => setTimeout(r, 500))
  }
  return { url, error: spawnError || `Backend did not start. See log: ${logFile()}` }
}

/** Stop the backend we started; resolves once it has exited (so a restart doesn't find the
 * old one still answering /health and connect to a backend that is about to go away). */
export async function stopBackend(): Promise<void> {
  const old = child
  if (!old) return
  child = null
  const gone = new Promise<void>((resolve) => {
    if (old.exitCode != null || old.signalCode != null) resolve()
    else old.once('exit', () => resolve())
  })
  if (process.platform === 'win32' && old.pid) {
    spawn('taskkill', ['/pid', String(old.pid), '/T', '/F'], { windowsHide: true })
  } else {
    old.kill()
  }
  await Promise.race([gone, new Promise((r) => setTimeout(r, 5000))])
}
