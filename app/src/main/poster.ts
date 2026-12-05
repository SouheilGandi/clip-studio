// Assisted posting: a window logged in to one social account that opens the platform's
// upload page, attaches the clip, types the caption, and spots the link once it's posted.
// You always press the platform's own Post button yourself.
import { BrowserWindow, WebContentsView, session, clipboard, shell, ipcMain, nativeImage } from 'electron'
import { join } from 'path'
import { ICON_PNG } from './icon'

type Platform = 'tiktok' | 'instagram' | 'youtube' | 'x'
export interface Account { id: number; platform: Platform; name: string; login_url: string; upload_url: string }
interface Prepared {
  post: { id: number; platform: Platform; clip_title: string; campaign_name: string | null; url: string | null }
  file: string
  caption: string
  title: string
  note?: string
  upload_url: string
  link_pattern: string
  account: Account | null
  platform_name: string
}

const BAR_H = 92
const icon = () => nativeImage.createFromDataURL(ICON_PNG)

/** Each account has its own saved login (cookies), like a separate browser profile. */
function accountSession(accountId: number): Electron.Session {
  const s = session.fromPartition(`persist:acct-${accountId}`)
  // a plain Chrome user agent: some sign-in pages refuse anything that says "Electron"
  s.setUserAgent(s.getUserAgent().replace(/\s(Electron|clip-studio)\/\S+/g, ''))
  return s
}

function siteView(accountId: number): WebContentsView {
  const view = new WebContentsView({
    webPreferences: { session: accountSession(accountId), contextIsolation: true, sandbox: true, nodeIntegration: false }
  })
  // sign-in popups (e.g. "Continue with Google") stay in the same account profile
  view.webContents.setWindowOpenHandler(() => ({
    action: 'allow',
    overrideBrowserWindowOptions: { width: 520, height: 720, autoHideMenuBar: true, webPreferences: { session: accountSession(accountId) } }
  }))
  return view
}

/** Window to log in to an account once (also usable any time to check it). */
export function openLogin(acc: Account): void {
  const win = new BrowserWindow({ width: 1100, height: 820, title: `Log in: ${acc.name}`, icon: icon(), autoHideMenuBar: true,
    webPreferences: { session: accountSession(acc.id), contextIsolation: true, sandbox: true } })
  win.webContents.setWindowOpenHandler(() => ({ action: 'allow', overrideBrowserWindowOptions: { webPreferences: { session: accountSession(acc.id) } } }))
  win.loadURL(acc.login_url)
}

// ------------------------------------------------------------------ in-page helpers
// Runs inside the platform page. Finds elements (also inside shadow roots) by role.
const PAGE_HELPERS = `
window.__cs = window.__cs || (() => {
  const visible = (e) => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 }
  const deep = (root, sel, out) => {
    root.querySelectorAll(sel).forEach((e) => out.push(e))
    root.querySelectorAll('*').forEach((e) => { if (e.shadowRoot) deep(e.shadowRoot, sel, out) })
    return out
  }
  const first = (sels, needVisible) => {
    for (const s of sels) {
      let found = Array.from(document.querySelectorAll(s))
      if (!found.length) found = deep(document, s, [])
      const e = found.find((x) => !needVisible || visible(x))
      if (e) return e
    }
    return null
  }
  const SEL = {
    tiktok: {
      file: ['input[type=file][accept*="video"]', 'input[type=file]'],
      caption: ['.public-DraftEditor-content[contenteditable="true"]', '[data-e2e="caption_container"] [contenteditable="true"]', '.caption-editor [contenteditable="true"]'],
      title: []
    },
    instagram: {
      // only the picker inside the "Create" dialog (the page also has image-only pickers, e.g. profile photo)
      file: ['div[role="dialog"] input[type=file][accept*="video"]', 'div[role="dialog"] input[type=file]'],
      caption: ['div[role="dialog"] div[contenteditable="true"][role="textbox"]', 'div[aria-label^="Write a caption"][contenteditable="true"]', 'div[aria-label^="Écrivez une légende"][contenteditable="true"]'],
      title: []
    },
    youtube: {
      file: ['input[type=file][name="Filedata"]', 'input[type=file]'],
      caption: ['#description-textarea #textbox', '[aria-label^="Tell viewers"]'],
      title: ['#title-textarea #textbox', '[aria-label^="Add a title"]']
    },
    x: {
      // the compose box (x.com/compose/post opens it as a dialog over the timeline)
      file: ['div[role="dialog"] input[type=file][data-testid="fileInput"]', 'input[type=file][data-testid="fileInput"]', 'input[type=file][accept*="video"]'],
      caption: ['div[role="dialog"] [data-testid="tweetTextarea_0"][contenteditable="true"]', '[data-testid="tweetTextarea_0"][contenteditable="true"]', '[data-testid="tweetTextarea_0"]'],
      title: []
    }
  }
  return {
    find: (platform, kind) => first(SEL[platform][kind] || [], kind !== 'file'),
    focusAll: (platform, kind) => {
      const e = first(SEL[platform][kind] || [], true)
      if (!e) return false
      e.focus()
      const r = document.createRange(); r.selectNodeContents(e)
      const s = window.getSelection(); s.removeAllRanges(); s.addRange(r)
      return true
    },
    text: (platform, kind) => { const e = first(SEL[platform][kind] || [], true); return e ? e.innerText : null },
    // Instagram: open "Create > Post" so the file picker exists
    igCreate: () => {
      const dlgInput = document.querySelector('div[role="dialog"] input[type=file]')
      if (dlgInput) return 'open'
      // English and French labels (the page follows the account's language)
      const svg = document.querySelector('svg[aria-label="New post"], svg[aria-label="Create"], svg[aria-label="Nouvelle publication"], svg[aria-label="Créer"]')
      const btn = svg && svg.closest('a,[role="link"],[role="button"],div[tabindex]')
      const post = Array.from(document.querySelectorAll('a,[role="link"],[role="button"],div[tabindex] span'))
        .find((e) => visible(e) && /^\\s*(Post|Publication)\\s*$/.test(e.textContent || '') && !e.closest('div[role="dialog"]'))
      if (post) { (post.closest('a,[role="link"],[role="button"],div[tabindex]') || post).click(); return 'menu' }
      if (btn) { btn.click(); return 'create' }
      return 'none'
    },
    // YouTube: answer the required "made for kids?" question with "No"
    ytNotForKids: () => {
      const r = first(['tp-yt-paper-radio-button[name="VIDEO_MADE_FOR_KIDS_NOT_MFK"]'], true)
      if (!r) return false
      if (r.getAttribute('aria-checked') !== 'true') r.click()
      return true
    },
    links: (re, platform) => {
      const rx = new RegExp(re, 'g')
      // X: the timeline behind the compose box is full of other people's posts, so only trust
      // the "Your post was sent · View" toast and the page address
      const pool = platform === 'x'
        ? [location.href, ...Array.from(document.querySelectorAll('[data-testid="toast"] a[href], [role="alert"] a[href]')).map((a) => a.href)]
        : [location.href, ...Array.from(document.querySelectorAll('a[href]')).map((a) => a.href),
          document.body ? document.body.innerText.slice(0, 200000) : '']
      const out = new Set()
      for (const s of pool) for (const m of s.matchAll(rx)) out.add(m[0])
      return Array.from(out)
    },
    needsLogin: () => /\\/login|accounts\\.google\\.com|\\/accounts\\/login|signin/i.test(location.href)
  }
})(); true`

// ------------------------------------------------------------------ posting window
interface Poster {
  win: BrowserWindow
  site: WebContentsView
  prep: Prepared
  attached: boolean
  attachTries: number
  filled: { caption: number; title: number } // time filled (0 = not yet)
  fillTries: { caption: number; title: number }
  seenEditorAt: { caption: number; title: number }
  baseline: Set<string> | null
  link: string
  igStep: number
  kidsDone: boolean
  status: string
  timer?: NodeJS.Timeout
  busy: boolean
}

const posters = new Map<number, Poster>() // by post id
let backendUrl: () => Promise<string> = async () => ''

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch((await backendUrl()) + path, { ...init, headers: { 'Content-Type': 'application/json' } })
  if (!r.ok) {
    let msg = `${r.status}`
    try { msg = (await r.json()).detail ?? msg } catch { /* not json */ }
    throw new Error(String(msg))
  }
  return r.json() as Promise<T>
}

function barHtml(): string {
  return `<!doctype html><html><head><meta charset="utf-8"><style>
  *{box-sizing:border-box;font-family:"Segoe UI",system-ui,sans-serif}
  body{margin:0;background:#12151c;color:#e8eaf0;font-size:13px;height:${BAR_H}px;border-bottom:1px solid #252a36;padding:10px 14px;display:flex;flex-direction:column;gap:8px}
  .row{display:flex;align-items:center;gap:8px;min-width:0}
  .pill{background:#8b5cf6;color:#f5f3ff;border-radius:6px;padding:2px 8px;font-weight:600;font-size:12px;white-space:nowrap}
  .muted{color:#8b92a5}.t{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  #status{flex:1;min-width:0}
  button{background:#181c25;color:#e8eaf0;border:1px solid #252a36;border-radius:8px;height:28px;padding:0 10px;font-size:12px;cursor:pointer;white-space:nowrap}
  button:hover{background:#252a36}
  button.primary{background:#22c55e;border-color:#22c55e;color:#06210f;font-weight:600}
  input{flex:1;min-width:120px;background:#181c25;border:1px solid #252a36;border-radius:8px;height:28px;color:#e8eaf0;padding:0 10px;font-size:12px;outline:none}
  input:focus{border-color:#8b5cf6}
  .ok{color:#22c55e}.warn{color:#f59e0b}
  </style></head><body>
  <div class="row"><span class="pill" id="plat"></span><b class="t" id="acct"></b><span class="muted t" id="clip"></span>
    <span id="status" class="t"></span>
    <button data-a="fill">Fill again</button><button data-a="copy-caption">Copy caption</button>
    <button data-a="copy-title" id="ct" style="display:none">Copy title</button><button data-a="show-file">Show video file</button></div>
  <div class="row"><span class="muted">Post link</span><input id="link" placeholder="Spotted by itself when the page shows it, or paste it here"/>
    <button class="primary" data-a="posted">I posted it</button><button data-a="later">Later</button></div>
  <script>
    const $ = (id) => document.getElementById(id)
    let typed = false
    $('link').addEventListener('input', () => { typed = true })
    document.querySelectorAll('button[data-a]').forEach((b) => b.addEventListener('click', () => window.bar.act(b.dataset.a, $('link').value)))
    window.bar.on((s) => {
      $('plat').textContent = s.platform; $('acct').textContent = s.account; $('clip').textContent = s.clip
      $('status').textContent = s.status; $('status').className = 't ' + (s.tone || '')
      $('ct').style.display = s.hasTitle ? '' : 'none'
      if (s.link && !typed) $('link').value = s.link
    })
  </script></body></html>`
}

function sendState(p: Poster, status?: string, tone: '' | 'ok' | 'warn' = ''): void {
  if (status) p.status = status
  if (p.win.isDestroyed()) return
  p.win.webContents.send('poster:state', {
    platform: p.prep.platform_name, account: p.prep.account?.name ?? 'account removed',
    clip: `· ${p.prep.post.clip_title || 'clip'}${p.prep.post.campaign_name ? ` · ${p.prep.post.campaign_name}` : ''}`,
    status: p.status, tone, hasTitle: !!p.prep.title, link: p.link
  })
}

function layout(p: Poster): void {
  const [w, h] = p.win.getContentSize()
  p.site.setBounds({ x: 0, y: BAR_H, width: w, height: Math.max(0, h - BAR_H) })
}

async function evaluate<T>(p: Poster, expr: string): Promise<T | null> {
  try {
    await p.site.webContents.executeJavaScript(PAGE_HELPERS, true)
    return (await p.site.webContents.executeJavaScript(expr, true)) as T
  } catch {
    return null
  }
}

function dbg(p: Poster): Electron.Debugger {
  const d = p.site.webContents.debugger
  if (!d.isAttached()) d.attach('1.3')
  return d
}

/** Put the clip into the page's file input (like choosing it in the file dialog). */
async function attachFile(p: Poster): Promise<boolean> {
  const d = dbg(p)
  await d.sendCommand('Runtime.evaluate', { expression: PAGE_HELPERS })
  const r = await d.sendCommand('Runtime.evaluate', { expression: `__cs.find(${JSON.stringify(p.prep.post.platform)}, 'file')` })
  const objectId = r?.result?.objectId
  if (!objectId || r.result.subtype !== 'node') return false
  await d.sendCommand('DOM.setFileInputFiles', { files: [p.prep.file], objectId })
  return true
}

/** Replace the text of the caption / title box with ours, typed like a person would paste it. */
async function typeInto(p: Poster, kind: 'caption' | 'title', text: string): Promise<boolean> {
  const plat = JSON.stringify(p.prep.post.platform)
  if (!(await evaluate<boolean>(p, `__cs.focusAll(${plat}, '${kind}')`))) return false
  const d = dbg(p)
  const lines = text.split(/\r?\n/)
  for (let i = 0; i < lines.length; i++) {
    if (i > 0) {
      for (const type of ['keyDown', 'keyUp'] as const) {
        await d.sendCommand('Input.dispatchKeyEvent', { type, key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13, ...(type === 'keyDown' ? { text: '\r' } : {}) })
      }
    }
    if (lines[i]) await d.sendCommand('Input.insertText', { text: lines[i] })
  }
  return true
}

const norm = (s: string): string => s.replace(/\s+/g, ' ').trim().slice(0, 40)

async function step(p: Poster): Promise<void> {
  if (p.busy || p.win.isDestroyed()) return
  p.busy = true
  try {
    const plat = p.prep.post.platform
    const pj = JSON.stringify(plat)
    if (await evaluate<boolean>(p, '__cs.needsLogin()')) {
      sendState(p, 'Log in to this account on the page (only the first time). The video is attached right after.', 'warn')
      return
    }
    // spot the post link (ignore links that were already on the page before we uploaded)
    const links = (await evaluate<string[]>(p, `__cs.links(${JSON.stringify(p.prep.link_pattern)}, ${pj})`)) ?? []
    if (!p.attached) p.baseline = new Set(links)
    else {
      const fresh = links.find((l) => !p.baseline?.has(l))
      if (fresh && fresh !== p.link) { p.link = fresh; sendState(p, 'Post link spotted. Press "I posted it" once it is live.', 'ok') }
    }

    if (!p.attached) {
      if (plat === 'instagram') {
        const r = p.igStep < 8 ? await evaluate<string>(p, '__cs.igCreate()') : 'none'
        if (r !== 'open') {
          p.igStep++
          sendState(p, p.igStep < 8 ? 'Opening Create > Post…' : 'Click Create > Post on the page, the video is attached right after.', p.igStep < 8 ? '' : 'warn')
          return // attach only once the Create dialog is open
        }
      }
      try {
        if (await attachFile(p)) {
          p.attached = true
          sendState(p, 'Video attached. Filling the caption once the page is ready…')
        } else if (++p.attachTries > 20) {
          sendState(p, 'Could not find the upload button. Click "Select video" on the page and pick the file ("Show video file").', 'warn')
        } else sendState(p, 'Waiting for the upload page…')
      } catch {
        sendState(p, 'Waiting for the upload page…')
      }
      return
    }

    if (plat === 'youtube' && !p.kidsDone) p.kidsDone = !!(await evaluate<boolean>(p, '__cs.ytNotForKids()'))

    // a caption of only spaces counts as none (its empty normal form would match any page text)
    const want: ['caption' | 'title', string][] = [['title', p.prep.title] as ['title', string], ['caption', p.prep.caption] as ['caption', string]].filter(([, t]) => norm(t ?? ''))
    const now = Date.now()
    for (const [kind, text] of want) {
      const current = await evaluate<string | null>(p, `__cs.text(${pj}, '${kind}')`)
      if (current === null) { p.seenEditorAt[kind] = 0; continue }
      if (!p.seenEditorAt[kind]) p.seenEditorAt[kind] = now
      const ours = norm(current).startsWith(norm(text).slice(0, 20))
      if (ours) { if (!p.filled[kind]) p.filled[kind] = now; continue }
      // the page pre-fills the box with the file name a moment after upload starts: wait for that first,
      // and type again if the page wiped our text (at most 3 times)
      if (now - p.seenEditorAt[kind] < 2500 || p.fillTries[kind] >= 3) continue
      p.fillTries[kind]++
      p.filled[kind] = 0
      await typeInto(p, kind, text)
    }
    const done = want.every(([k]) => p.filled[k])
    const gaveUp = want.some(([k]) => !p.filled[k] && p.fillTries[k] >= 3)
    if (p.link) return
    if (done) sendState(p, plat === 'instagram' ? 'Caption filled. Check the crop/cover, then press Share on the page.'
      : plat === 'youtube' ? 'Title and description filled. Click Next to Visibility, pick Public, then Publish.'
        : plat === 'x' ? `Text filled. Wait until the video finishes uploading, then press Post.${p.prep.note ? ` ${p.prep.note}` : ''}`
        : 'Caption filled. Check it, then press Post on the page.', 'ok')
    else if (gaveUp) sendState(p, 'The page would not take the caption. It is copied: click the caption box and press Ctrl+V.', 'warn')
    else if (plat === 'instagram') sendState(p, 'Video attached. Click Next until the caption box shows, it fills by itself.')
    else sendState(p, 'Video attached. Waiting for the caption box…')
  } finally {
    p.busy = false
  }
}

async function onAction(p: Poster, action: string, link: string): Promise<void> {
  if (action === 'fill') {
    p.filled = { caption: 0, title: 0 }; p.fillTries = { caption: 0, title: 0 }; p.seenEditorAt = { caption: 0, title: 0 }
    if (!p.attached) { p.attachTries = 0; p.igStep = 0 }
    sendState(p, 'Filling again…')
  } else if (action === 'copy-caption') {
    clipboard.writeText(p.prep.caption); sendState(p, 'Caption copied.', 'ok')
  } else if (action === 'copy-title') {
    clipboard.writeText(p.prep.title); sendState(p, 'Title copied.', 'ok')
  } else if (action === 'show-file') {
    shell.showItemInFolder(p.prep.file)
  } else if (action === 'later') {
    p.win.close()
  } else if (action === 'posted') {
    try {
      await call(`/posts/${p.prep.post.id}`, { method: 'PATCH', body: JSON.stringify({ status: 'posted', url: link.trim() || p.link || '' }) })
      p.win.close()
    } catch (e) {
      sendState(p, `Could not save: ${e instanceof Error ? e.message : e}`, 'warn')
    }
  }
}

const opening = new Map<number, Promise<{ ok: boolean; error?: string }>>()

/** Open the posting window for a queued post (or bring it to the front if it's already open).
 * A second click while it is still opening waits for the first instead of opening a twin. */
export function openPoster(postId: number): Promise<{ ok: boolean; error?: string }> {
  const busy = opening.get(postId)
  if (busy) return busy
  const run = openPosterNow(postId).finally(() => opening.delete(postId))
  opening.set(postId, run)
  return run
}

async function openPosterNow(postId: number): Promise<{ ok: boolean; error?: string }> {
  const open = posters.get(postId)
  if (open && !open.win.isDestroyed()) { open.win.show(); open.win.focus(); return { ok: true } }
  let prep: Prepared
  try {
    prep = await call<Prepared>(`/posts/${postId}/prepare`, { method: 'POST' })
  } catch (e) {
    return { ok: false, error: e instanceof Error ? e.message : String(e) }
  }
  if (!prep.account) return { ok: false, error: 'This post\'s account was removed. Delete the post or queue it on another account.' }
  if (prep.post.platform === 'youtube') {
    return { ok: false, error: 'Connect this YouTube account in Settings → Social accounts (Google blocks sign-in inside apps). Then it posts by itself.' }
  }
  const win = new BrowserWindow({
    width: 1280, height: 900, minWidth: 900, minHeight: 600, icon: icon(), autoHideMenuBar: true, backgroundColor: '#12151c',
    title: `Post to ${prep.platform_name}: ${prep.account.name}`,
    webPreferences: { preload: join(__dirname, '../preload/poster.js'), sandbox: false, contextIsolation: true }
  })
  const site = siteView(prep.account.id)
  win.contentView.addChildView(site)
  const p: Poster = {
    win, site, prep, attached: false, attachTries: 0, filled: { caption: 0, title: 0 }, fillTries: { caption: 0, title: 0 },
    seenEditorAt: { caption: 0, title: 0 }, baseline: null, link: prep.post.url ?? '', igStep: 0, kidsDone: false, status: 'Opening…', busy: false
  }
  posters.set(postId, p)
  clipboard.writeText(prep.caption) // fallback: always ready to paste
  layout(p)
  win.on('resize', () => layout(p))
  win.webContents.on('did-finish-load', () => sendState(p, prep.note || undefined, prep.note ? 'warn' : ''))
  win.loadURL('data:text/html;charset=utf-8,' + encodeURIComponent(barHtml()))
  site.webContents.loadURL(prep.upload_url)
  p.timer = setInterval(() => { step(p).catch(() => {}) }, 1500)
  win.on('closed', () => {
    clearInterval(p.timer)
    try { if (site.webContents.debugger.isAttached()) site.webContents.debugger.detach() } catch { /* closed */ }
    site.webContents.close()
    if (posters.get(postId) === p) posters.delete(postId)
  })
  return { ok: true }
}

export function initPoster(getUrl: () => Promise<string>): void {
  backendUrl = getUrl
  ipcMain.handle('poster:open', (_e, postId: number) => openPoster(postId))
  ipcMain.handle('poster:login', (_e, acc: Account) => openLogin(acc))
  ipcMain.on('poster:action', (e, action: string, link: string) => {
    const p = [...posters.values()].find((x) => !x.win.isDestroyed() && x.win.webContents.id === e.sender.id)
    if (p) onAction(p, action, link ?? '').catch(() => {})
  })
}
