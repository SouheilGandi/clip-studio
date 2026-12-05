/** Fonts and caption style presets the editor loads from the backend. */
import { useEffect, useState } from 'react'
import { Api, FontInfo, StylePreset } from '@/lib/api'

/** Loads every app font into the page once, so the preview uses the same fonts as the render. */
let fontsLoaded: Promise<FontInfo[]> | null = null

export function useFonts(api: Api) {
  const [fonts, setFonts] = useState<FontInfo[]>([])
  useEffect(() => {
    if (!fontsLoaded) {
      fontsLoaded = api.fonts().then(async (list) => {
        await Promise.all(list.map(async (f) => {
          try {
            const face = new FontFace(f.name, `url(${api.fontUrl(f.file)})`)
            document.fonts.add(await face.load())
          } catch { /* a broken font file: the preview falls back */ }
        }))
        return list
      }).catch(() => { fontsLoaded = null; return [] })
    }
    fontsLoaded.then(setFonts)
  }, [api])
  return fonts
}

export function usePresets(api: Api) {
  const [presets, setPresets] = useState<StylePreset[]>([])
  useEffect(() => { api.styles().then((s) => setPresets(s.presets)).catch(() => {}) }, [api])
  return presets
}
