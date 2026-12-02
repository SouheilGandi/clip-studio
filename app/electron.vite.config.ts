import { resolve } from 'path'
import { defineConfig } from 'electron-vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

export default defineConfig({
  main: {},
  preload: {
    // index: the app window; poster: the top bar of the posting window
    build: { rollupOptions: { input: { index: resolve('src/preload/index.ts'), poster: resolve('src/preload/poster.ts') } } }
  },
  renderer: {
    resolve: { alias: { '@': resolve('src/renderer/src') } },
    plugins: [react(), tailwindcss()]
  }
})
