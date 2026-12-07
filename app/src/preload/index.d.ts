export interface AppConfig {
  pythonPath: string
  backendDir: string
  port: number
  autostartSet?: boolean
}

declare global {
  interface Window {
    desktop: {
      connect: () => Promise<{ url: string; error?: string }>
      restartBackend: () => Promise<{ url: string; error?: string }>
      getConfig: () => Promise<AppConfig>
      setConfig: (cfg: Partial<AppConfig>) => Promise<AppConfig>
      openPath: (p: string) => Promise<string>
      openLog: () => Promise<string>
      pickFiles: (kind: 'video' | 'python' | 'folder' | 'pdf' | 'image' | 'audio' | 'broll') => Promise<string[]>
      pathForFile: (file: File) => string
      openPoster: (postId: number) => Promise<{ ok: boolean; error?: string }>
      openLogin: (account: { id: number; platform: string; name: string; login_url: string; upload_url: string }) => Promise<void>
      getAutostart: () => Promise<boolean>
      setAutostart: (on: boolean) => Promise<boolean>
      onNav: (cb: (view: string) => void) => () => void
    }
  }
}
