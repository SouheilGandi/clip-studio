/** Platform names, shared by the main process (reminders) and the app. */
export type Platform = 'tiktok' | 'instagram' | 'youtube' | 'x'
export const ALL_PLATFORMS: Platform[] = ['tiktok', 'instagram', 'youtube', 'x']
export const PLATFORM_LABEL: Record<Platform, string> = { tiktok: 'TikTok', instagram: 'Instagram', youtube: 'YouTube', x: 'X' }
/** The name with the video format, where accounts are picked. */
export const PLATFORM_FORMAT_LABEL: Record<Platform, string> = {
  tiktok: 'TikTok', instagram: 'Instagram Reels', youtube: 'YouTube Shorts', x: 'X'
}
