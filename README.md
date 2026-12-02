# Clip Studio

A free, personal desktop app that turns campaign video links into ready-to-post 9:16 clips
(TikTok, Reels, Shorts): paste links, walk away, come back to clips.

Plan: [Free clipping desktop app plan](https://claude.ai/artifact/RgK5CqTQieqGpifsCRVfQA)

![Queue](docs/queue.png)

## How it works

```
Electron app (React + TypeScript)
   │  HTTP + websocket on 127.0.0.1:8765
   ▼
Python backend (FastAPI, conda env "clip")
   job queue (SQLite) ─ download (yt-dlp) ─ transcribe (faster-whisper, GPU)
                      ─ AI picks (Claude Code → Gemini fallback) ─ render (OpenCV + ffmpeg)
```

- **Queue:** several videos run at once, but only one uses the GPU at a time (6 GB laptop GPU).
- **Resumable:** transcripts and picks are cached in each video's folder, so "Run again" skips
  finished steps. Jobs interrupted by closing the app resume on the next start.
- **AI picking:** tried in the order set in Settings.
  1. **Claude** through the Claude Code CLI (`claude -p --output-format json`), signed in with your Claude plan, so no extra cost. It shares your plan's usage limits.
  2. **Gemini Flash** with a free AI Studio key. If a model says "high demand", the next model is tried.
  The prompt is also saved as `transcript_for_claude.txt` in every video folder for manual copy-paste.
- **Posting (assisted):** add your accounts in Settings → Social accounts (each keeps its own login
  inside the app, like a browser profile). Post a clip now or add it to the queue: posts are spread over
  your posting times (one clip per account per time, the same clip never on two accounts at once).
  When one is due you get a Windows notification; it opens the platform's upload page with the clip
  attached and the caption typed in, and **you press Post**. The post link is spotted (or pasted) and
  kept, and the Posts tab copies all links of a campaign for submission. Closing the window keeps the
  app in the tray, and it starts with Windows (both can be changed in Settings / the tray menu).
- **Files:** each video gets `work\<id>_<title>\` with `source.mp4`, `transcript.json`, `picks.json`
  and `clips\NN_title.mp4`. Settings live in `%APPDATA%\ClipStudio\settings.json` (the Gemini key stays there, never in this repo).

## Setup (Windows, once)

Needs the conda env `clip` from the v1 clipping-workflow setup, ffmpeg, and Node 20+.

1. If Node is older than 20: `nvm install 22` then `nvm use 22` (your Node 18 stays installed).
2. Install [Claude Code](https://docs.claude.com/en/docs/claude-code) if missing, run `claude` once and sign in.
3. Run `setup.bat` in this folder.
4. Run `start.bat`. In **Settings**, paste your Gemini key and check both AI pickers show "ready".

## Development

```bash
# backend tests (ffmpeg needed)
cd backend && pip install -r requirements-dev.txt && python -m pytest -q
# run backend alone
cd backend && python -m clipstudio --port 8765
# app
cd app && npm install && npm run dev     # npm run build / npm run dist:win for an installer
```

## Roadmap

1. Backend + queue + app shell ← this version
2. Review screen: previews, approve/reject, timeline with draggable picks, nudges, "pick more"
3. Presets per campaign + more settings
4. Manual Claude/DeepSeek copy-paste flow in the UI, approve/reject stats
5. Later: local AI (Ollama), silence trimming, zooms, keyword colour captions

Only clip videos a campaign gives you permission to use.
