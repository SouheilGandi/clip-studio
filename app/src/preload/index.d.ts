export interface AppConfig {
  pythonPath: string
  backendDir: string
  port: number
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
      pickFiles: (kind: 'video' | 'python' | 'folder' | 'pdf' | 'image') => Promise<string[]>
      pathForFile: (file: File) => string
    }
  }
}
